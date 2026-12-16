#!/usr/bin/env python3
"""Freshness check: do the skills still match the real repos?

For every SKILL.md / AGENTS.md / CLAUDE.md in shared-skills/ and repo-overlays/ it checks:
- frontmatter: `name` equals the folder name, `description` present, says when to use it, <= 1024 chars
- `yarn <x>` / `npm run <x>` / `npx --no <bin>` mentioned -> script or bin exists in the repo(s)
- backtick paths/file names (`src/...`, `Foo.cs`, `X.Tests`) -> exist in the repo(s)
- no hard-coded machine paths (e:\\Zigvy, /Users/...)

Overlay files are checked against their own repo; shared skills against all enabled repos.
Exit 1 if there are errors (warnings alone exit 0). Usage: check_skills.py [--strict]
"""
from __future__ import annotations

import argparse
import functools
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hqlib as hq  # noqa: E402

YARN_BUILTINS = {"install", "add", "remove", "run", "why", "info", "upgrade", "workspace", "dlx", "exec"}
PATHLIKE = re.compile(r"`([A-Za-z0-9_.@/\\-]+)`")
FILE_EXT = re.compile(r"\.(ts|tsx|js|jsx|mjs|cs|csproj|sln|json|md|yml|yaml|MD)$")
MACHINE_PATH = re.compile(r"([A-Za-z]:\\\\?Zigvy|/Users/[A-Za-z]+/|~/Projects/Zigvy)")


@functools.lru_cache(maxsize=None)
def tracked_files(repo: str) -> tuple[frozenset, frozenset, frozenset]:
    """(paths, basenames, dirs) tracked in a repo."""
    out = hq.git(hq.repo_path(repo), "ls-files")
    paths = frozenset(out.splitlines())
    names = frozenset(p.rsplit("/", 1)[-1] for p in paths)
    dirs = set()
    for p in paths:
        parts = p.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            dirs.add("/".join(parts[:i]))
    return paths, names, frozenset(dirs)


@functools.lru_cache(maxsize=None)
def package_json(repo: str) -> dict:
    p = hq.repo_path(repo) / "package.json"
    return json.loads(hq.read(p)) if p.exists() else {}


def node_has(repo: str, kind: str, name: str) -> bool:
    pkg = package_json(repo)
    if not pkg:
        return False
    if name in pkg.get("scripts", {}):
        return True
    if kind == "yarn" and name in YARN_BUILTINS:
        return True
    if kind in ("yarn", "npx"):
        return (hq.repo_path(repo) / "node_modules" / ".bin" / name).exists() or \
            name in pkg.get("dependencies", {}) or name in pkg.get("devDependencies", {})
    return False


def path_exists(repo: str, token: str) -> bool:
    token = token.replace("\\", "/").strip("/")
    if token.startswith(".agents/skills/"):  # our own synced skills
        return True
    paths, names, dirs = tracked_files(repo)
    if token in paths or token in dirs or token in names:
        return True
    if (hq.repo_path(repo) / token).exists():
        return True
    suffix = "/" + token  # partial paths like `utils/x.util.ts` inside a module folder
    return any(p.endswith(suffix) for p in paths) or any(d.endswith(suffix) for d in dirs)


IGNORED = re.compile(r"^(\d\d-[\w-]+(\.new)?\.md|meta\.json|findings\.json|AGENTS\.md|CLAUDE\.md|SKILL\.md|"
                     r"\.agents/.*|\.claude/.*|\.[a-z]+|/[a-z-]+|tasks/.*|review/.*|(\.\./)?_ai-hq/.*)$")


def looks_like_path(tok: str) -> bool:
    if IGNORED.match(tok):
        return False
    if any(ch in tok for ch in "*<>{}$ ") or tok.startswith(("http", "-", "@")) or tok.count(".") > 4:
        return False
    if "/" in tok and not tok.startswith(("origin/", "deployment/", "feat/", "refs/")):
        return not re.match(r"^[A-Za-z]+/[A-Za-z]+$", tok) or "." in tok  # skip things like dev/mia
    return bool(FILE_EXT.search(tok)) or tok.endswith(".Tests")


def check_file(path: Path, repos: list[str], errors: list, warns: list) -> None:
    text = hq.read(path)
    rel = path.relative_to(hq.HQ_ROOT)
    if path.name == "SKILL.md":
        m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
        if not m:
            errors.append(f"{rel}: missing frontmatter")
        else:
            fm = m.group(1)
            name = re.search(r"^name:\s*(.+)$", fm, re.M)
            desc = re.search(r"^description:\s*(.+)$", fm, re.M)
            if not name or name.group(1).strip() != path.parent.name:
                errors.append(f"{rel}: frontmatter name must be '{path.parent.name}'")
            if not desc:
                errors.append(f"{rel}: missing description")
            else:
                d = desc.group(1)
                if len(d) > 1024:
                    errors.append(f"{rel}: description longer than 1024 chars")
                if not re.search(r"\b(Use|use) (when|before|for|after|whenever)\b", d):
                    warns.append(f"{rel}: description should say when to use it ('Use when ...')")
                if re.search(r"inspired by|combines .* \+", d, re.I):
                    warns.append(f"{rel}: description spends trigger space on credits; move them to the body")
    if MACHINE_PATH.search(text):
        errors.append(f"{rel}: hard-coded machine path {MACHINE_PATH.search(text).group(0)!r}")

    node_repos = [r for r in repos if package_json(r)]
    for kind, name in re.findall(r"\b(yarn|npm run|npx --no)\s+([a-z][\w:.-]*\w)(?![:<\w])", text):
        kind = {"npm run": "npm", "npx --no": "npx"}.get(kind, kind)
        if node_repos and not any(node_has(r, kind, name) for r in node_repos):
            errors.append(f"{rel}: `{kind} {name}` not found in {', '.join(node_repos)}")
    for proj in re.findall(r"dotnet test\s+([\w./-]+\.csproj)", text):
        if not any(path_exists(r, proj) for r in repos):
            errors.append(f"{rel}: test project {proj} does not exist")
    for tok in set(PATHLIKE.findall(text)):
        if not looks_like_path(tok):
            continue
        if not any(path_exists(r, tok) for r in repos) and not (hq.HQ_ROOT / tok).exists():
            warns.append(f"{rel}: `{tok}` not found in {', '.join(repos)}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--strict", action="store_true", help="treat warnings as errors")
    a = ap.parse_args(argv)
    enabled = [r for r in hq.enabled_repos() if hq.is_git_repo(hq.repo_path(r))]
    if not enabled:
        print("No repos found in the workspace; nothing to check against.")
        return 0
    errors: list[str] = []
    warns: list[str] = []
    for f in sorted(hq.SHARED_SKILLS_DIR.glob("*/SKILL.md")):
        check_file(f, enabled, errors, warns)
    for repo_dir in sorted(p for p in hq.OVERLAYS_DIR.iterdir() if p.is_dir()):
        if repo_dir.name not in enabled:
            continue
        for f in sorted(list(repo_dir.glob("*.md")) + list(repo_dir.glob(".agents/skills/*/SKILL.md"))):
            check_file(f, [repo_dir.name], errors, warns)
    for w in warns:
        print(f"WARN  {w}")
    for e in errors:
        print(f"ERROR {e}")
    print(f"\n{len(errors)} error(s), {len(warns)} warning(s) across shared-skills/ and repo-overlays/.")
    return 1 if errors or (a.strict and warns) else 0


if __name__ == "__main__":
    sys.exit(main())
