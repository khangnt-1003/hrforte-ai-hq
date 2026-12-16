#!/usr/bin/env python3
"""Install (or remove) the _ai-hq safety guards for all three AI tools on this machine.

Policy: ONLY Claude Code runs git commit / push / merge / rebase / PR, because only Claude Code has the guard
hook that asks the user before each one. Codex and Antigravity (agy) write and review code, then hand off.

Claude Code  ~/.claude/settings.json            PreToolUse(Bash) + SessionStart hooks -> hooks/guard.py,
                                                 permissions.deny for reading .env / *.pem files
Codex CLI    ~/.codex/rules/ai-hq.rules          execpolicy: git commit/push/merge/rebase/... and gh pr are
                                                 "forbidden" (the CLI refuses them, whatever the model wants)
             ~/.codex/AGENTS.md                  house rules block (why + what to do instead)
Antigravity  ~/.gemini/antigravity-cli/settings.json  permissions.deny for the same commands
             ~/.gemini/GEMINI.md                 house rules block
             ~/.gemini/config/config.json        cleanup: legacy "unsandboxed(...)" grants -> "command(...)"

Idempotent. Before changing a file it keeps a backup (only when the content really changes); per file only
the oldest backup (the original) and the newest one are kept.
Usage: install_guards.py [--uninstall] [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hqlib as hq  # noqa: E402

GUARD = hq.HQ_ROOT / "hooks" / "guard.py"
MARK = "_ai-hq/hooks/guard.py"
BEGIN, END = "<!-- ai-hq:begin -->", "<!-- ai-hq:end -->"
DENY_READ = ["Read(**/.env)", "Read(**/.env.local)", "Read(**/.env.dev)", "Read(**/.env.mia)",
             "Read(**/.env.map)", "Read(**/.env.eva)", "Read(**/.env.new-mia)", "Read(**/.env.docker)",
             "Read(**/.env.production)", "Read(**/.env.staging)", "Read(**/*.pem)"]
# Commands only Claude Code may run (it asks the user first). Shared by the Codex and agy guards.
HANDOFF_ONLY = [
    ["git", "commit"], ["git", "push"], ["git", "merge"], ["git", "rebase"], ["git", "cherry-pick"],
    ["git", "reset", "--hard"], ["git", "branch", "-D"], ["gh", "pr", "create"], ["gh", "pr", "merge"],
]
AGY_DENY = [f"command({' '.join(c)})" for c in HANDOFF_ONLY]

RULES = f"""{BEGIN}
## HRForte house rules (managed by _ai-hq; edit scripts/install_guards.py, not this block)
- You do NOT run `git commit`, `git push`, `git merge`, `git rebase`, `git cherry-pick`, `gh pr create/merge`,
  or any deploy (merge into `deployment/dev|mia|map-stag`). Only Claude Code does those, because it asks the
  user before each one. When your work is ready: list the changed files, the verify results, and the exact
  commit message you suggest, then say "Ready for Claude Code to commit/push/deploy". Stop there.
  (These commands are also blocked by the tool's own permission rules.)
- Deploy is one-way: release branch -> `deployment/*`. NEVER merge, pull or rebase a `deployment/*` branch into
  another branch. Never push directly to develop, main, master or production.
- Never open or print `.env`, `.env.*`, `*.pem` or decrypted connection strings.
- Never run migrations, seeds or destructive SQL against shared, staging or production databases.
- Evidence before claims: run the real check and report the exit code; cite file:line.
- For HRForte tasks, `council next --task-id <ID>` (in _ai-hq/scripts) tells you the current stage and gate.
{END}
"""
CODEX_RULES_HEADER = "# Managed by _ai-hq (scripts/install_guards.py). Only Claude Code commits/pushes/deploys.\n"


# --------------------------------------------------------------------------- file helpers

def prune_backups(path: Path, keep_newest: int = 1) -> None:
    """Keep the oldest backup (the original before _ai-hq) and the newest `keep_newest` ones."""
    baks = sorted(path.parent.glob(path.name + ".bak-*"))
    for old in baks[1:len(baks) - keep_newest] if len(baks) > keep_newest + 1 else []:
        old.unlink()


def save(path: Path, text: str, dry: bool) -> bool:
    """Write text if it differs; back up first. Returns True if something changed."""
    if hq.read(path) == text and path.exists():
        return False
    if not dry:
        if path.exists():
            shutil.copy2(path, path.with_name(path.name + f".bak-{hq.stamp()}"))
        hq.write(path, text)
        prune_backups(path)
    return True


def status(changed: bool, uninstall: bool, path: Path) -> str:
    if not changed:
        return f"already up to date: {path}"
    return f"{'removed from' if uninstall else 'installed in'} {path}"


def stable_python() -> str:
    """Prefer the PATH launcher (/usr/local/bin/python3) over a versioned path that `brew upgrade` would break."""
    for name in (("python",) if os.name == "nt" else ("python3",)):
        found = shutil.which(name)
        if found:
            p = run_ok([found, "-c", "import sys; print(sys.version_info >= (3, 9))"])
            if p == "True":
                return Path(found).as_posix()
    return Path(sys.executable).as_posix()


def run_ok(cmd: list) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:
        return ""


def hook_cmd(mode: str) -> str:
    return f'"{stable_python()}" "{GUARD.as_posix()}" {mode}'


def strip_ours(entries: list) -> list:
    """Remove hook groups that point at our guard (so reinstall replaces, never duplicates)."""
    out = []
    for group in entries:
        hooks = [h for h in group.get("hooks", []) if MARK not in h.get("command", "")]
        if hooks:
            out.append({**group, "hooks": hooks})
    return out


def load_json(path: Path) -> dict:
    text = hq.read(path)
    if not text.strip():
        return {}
    data = json.loads(text)  # a broken settings file must stop us, not be overwritten
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object")
    return data


# --------------------------------------------------------------------------- per tool

def claude(uninstall: bool, dry: bool) -> str:
    path = Path.home() / ".claude" / "settings.json"
    data = load_json(path)
    hooks = data.setdefault("hooks", {})
    for event in ("PreToolUse", "SessionStart"):
        hooks[event] = strip_ours(hooks.get(event, []))
    perms = data.setdefault("permissions", {})
    perms["deny"] = [d for d in perms.get("deny", []) if d not in DENY_READ]
    if not uninstall:
        hooks["PreToolUse"].append({"matcher": "Bash", "hooks": [{"type": "command", "command": hook_cmd("pretooluse"), "timeout": 20}]})
        hooks["SessionStart"].append({"hooks": [{"type": "command", "command": hook_cmd("sessionstart"), "timeout": 20}]})
        perms["deny"] += DENY_READ
    for event in list(hooks):
        if not hooks[event]:
            del hooks[event]
    if not hooks:
        data.pop("hooks")
    if not perms.get("deny"):
        perms.pop("deny", None)
    if not perms:
        data.pop("permissions")
    return status(save(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n", dry), uninstall, path)


def rules_block(path: Path, uninstall: bool, dry: bool) -> str:
    text = hq.read(path)
    if BEGIN in text and END in text:
        pre, rest = text.split(BEGIN, 1)
        text = pre.rstrip("\n") + ("\n" if pre.strip() else "") + rest.split(END, 1)[1].lstrip("\n")
    if not uninstall:
        text = (text.rstrip("\n") + "\n\n" if text.strip() else "") + RULES
    if uninstall and not path.exists():
        return f"nothing to remove: {path}"
    return status(save(path, text, dry), uninstall, path)


def codex_rules_text() -> str:
    lines = [CODEX_RULES_HEADER]
    for cmd in HANDOFF_ONLY:
        lines.append(f"prefix_rule(pattern={json.dumps(cmd)}, decision=\"forbidden\", "
                     f"justification=\"_ai-hq: only Claude Code runs `{' '.join(cmd)}` (it asks the user first). "
                     "Hand off instead.\")")
    return "\n".join(lines) + "\n"


def codex_policy(uninstall: bool, dry: bool) -> str:
    path = Path.home() / ".codex" / "rules" / "ai-hq.rules"
    if uninstall:
        if path.exists() and not dry:
            path.unlink()
        return f"removed {path}" if path.exists() or dry else f"nothing to remove: {path}"
    if not (Path.home() / ".codex").is_dir():
        return "skipped (Codex not set up on this machine)"
    return status(save(path, codex_rules_text(), dry), uninstall, path)


def agy_policy(uninstall: bool, dry: bool) -> str:
    path = Path.home() / ".gemini" / "antigravity-cli" / "settings.json"
    if not path.parent.is_dir():
        return "skipped (Antigravity CLI not set up on this machine)"
    data = load_json(path)
    perms = data.setdefault("permissions", {})
    deny = [d for d in perms.get("deny", []) if d not in AGY_DENY]
    perms["deny"] = deny if uninstall else deny + AGY_DENY
    if not perms["deny"]:
        perms.pop("deny")
    if not perms:
        data.pop("permissions")
    return status(save(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n", dry), uninstall, path)


def agy_legacy_cleanup(dry: bool) -> str:
    """agy warns on every run about grants written as unsandboxed(...); the current syntax is command(...)."""
    path = Path.home() / ".gemini" / "config" / "config.json"
    if not path.exists():
        return "nothing to clean"
    data = load_json(path)
    grants = (data.get("userSettings") or {}).get("globalPermissionGrants") or {}
    changed = False
    for key, values in grants.items():
        if isinstance(values, list):
            new = [re.sub(r"^unsandboxed\(", "command(", v) if isinstance(v, str) else v for v in values]
            if new != values:
                grants[key], changed = list(dict.fromkeys(new)), True
    if not changed:
        return f"already clean: {path}"
    save(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n", dry)
    return f"converted legacy unsandboxed(...) grants in {path}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    rc = 0
    steps = [
        ("Claude Code   hooks", lambda: claude(a.uninstall, a.dry_run)),
        ("Codex         policy", lambda: codex_policy(a.uninstall, a.dry_run)),
        ("Codex         rules", lambda: rules_block(Path.home() / ".codex" / "AGENTS.md", a.uninstall, a.dry_run)),
        ("Antigravity   policy", lambda: agy_policy(a.uninstall, a.dry_run)),
        ("Antigravity   rules", lambda: rules_block(Path.home() / ".gemini" / "GEMINI.md", a.uninstall, a.dry_run)),
    ]
    if not a.uninstall:
        steps.append(("Antigravity   cleanup", lambda: agy_legacy_cleanup(a.dry_run)))
    for label, fn in steps:
        try:
            print(f"{label}: {fn()}")
        except (OSError, ValueError) as e:
            print(f"{label}: FAILED ({e})")
            rc = 1
    if not a.uninstall:
        print("Restart running Claude Code / Codex / agy sessions so they load the new rules.")
    return rc


if __name__ == "__main__":
    sys.exit(main())
