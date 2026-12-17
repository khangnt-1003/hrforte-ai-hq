#!/usr/bin/env python3
"""Which model does which job, and what happens when one runs out of quota.

Vocabulary
- profile: one way to run a model = a CLI + its arguments, e.g. "agy-claude" = `agy --model claude-opus-...`
  (Claude through Antigravity's own quota). Each profile has a `family` (anthropic / openai / google).
- role: a job in the council (architect, critic, lead). Each role has an ordered fallback chain of profiles.

Rules
1. A role uses the first profile in its chain that is installed, not cooling down, and answers.
2. If a CLI fails with a quota / rate-limit message, that profile is put on cooldown (default 60 min, shared
   by all tasks: tasks/_state/models.json) and the next profile in the chain takes over. Other failures also
   fall through to the next profile, but without cooldown.
3. Independence: the critic must not be the architect's profile and should be another family; reviewers must
   never be the author's CLI and should be another family. When only same-family models are left, the run
   goes on and the output is marked "(same family: weaker independence)".
4. Every call is appended to tasks/_metrics/model-runs.jsonl (no prompt text) for `council metrics`.

Configure in config/repos.json -> "models" (see docs/ARCHITECTURE.md). Check with `council models`.
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as _dt
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hqlib as hq  # noqa: E402

DRY_RUN = False  # set by council.main
CLAUDE_READ_ONLY_TOOLS = [
    "Read", "Grep", "Glob",
    "Bash(git diff:*)", "Bash(git log:*)", "Bash(git show:*)", "Bash(git status:*)",
    "Bash(git grep:*)", "Bash(git blame:*)", "Bash(rg:*)", "Bash(ls:*)",
]
# agy in headless mode cannot ask for permission, so un-listed shell commands are silently denied and the run
# returns nothing. Give it read-only commands for this run only (--settings is never saved); keep the deny list.
AGY_READ_ONLY_SETTINGS = {"permissions": {
    "allow": [f"command({c})" for c in ("git diff", "git log", "git show", "git status", "git grep", "git blame",
                                        "git ls-files", "git branch", "git rev-parse", "git merge-base", "rg", "grep",
                                        "ls", "find", "wc", "pwd", "head", "tail", "sort", "uniq", "cut", "sed -n",
                                        "tr", "nl", "basename", "dirname", "cat", "file", "stat", "which")],
    "deny": [f"command({c})" for c in ("git commit", "git push", "git merge", "git rebase", "git cherry-pick",
                                       "git reset --hard", "git branch -D", "git checkout", "git switch",
                                       "gh pr create", "gh pr merge")],
}}
# Read-only git subcommands agy may also run as `git -C <repo> <sub>` (models like to name the repo explicitly).
AGY_GIT_C_READ = ("diff", "log", "show", "status", "grep", "blame", "ls-files", "rev-parse", "merge-base",
                  "branch --show-current")  # not plain `branch`: `git branch -D` deletes


def agy_settings(dirs: list[str]) -> dict:
    """Headless agy denies every command that is not allowed: add `git -C <dir> <read-only sub>` per task dir."""
    s = json.loads(json.dumps(AGY_READ_ONLY_SETTINGS))
    s["permissions"]["allow"] += [f"command(git -C {d} {sub})" for d in dirs for sub in AGY_GIT_C_READ]
    return s


DEFAULTS = {
    "profiles": {
        "claude": {"cli": "claude", "family": "anthropic", "args": []},
        "codex": {"cli": "codex", "family": "openai", "args": []},
        "agy": {"cli": "agy", "family": "google", "args": []},
        "agy-claude": {"cli": "agy", "family": "anthropic", "args": ["--model", "claude-opus-5-5-high"]},
    },
    "roles": {
        "architect": ["claude", "agy-claude", "codex", "agy"],
        "critic": ["codex", "agy", "claude", "agy-claude"],
        "lead": ["agy", "claude", "codex", "agy-claude"],
    },
    "reviewers": ["codex", "agy", "claude", "agy-claude"],
    "cooldown_minutes": 60,           # real quota exhaustion
    "transient_cooldown_minutes": 5,  # overloaded / 429 / rate limit: usually gone in minutes
    "quota_patterns": [
        r"usage limit", r"quota", r"resource[_ ]exhausted", r"hit your [\w -]{0,20}limit", r"limit (has been )?reached",
        r"\b(5-hour|hourly|daily|weekly|monthly) limit\b",
        r"insufficient_quota", r"credit balance", r"exceeded your",
    ],
    "transient_patterns": [r"rate.?limit", r"\b429\b", r"too many requests", r"overloaded", r"temporarily unavailable",
                           r"\b503\b", r"try again (in|later)"],
}
_lock = threading.Lock()


class ModelError(Exception):
    """One profile failed for one call."""


class QuotaError(ModelError):
    """The profile is out of quota / rate limited: cool it down and use the next one."""

    def __init__(self, msg: str, minutes: int | None = None):
        super().__init__(msg)
        self.minutes = minutes


class NoModelAvailable(Exception):
    """Every profile of the chain is missing, cooling down or failing."""


# --------------------------------------------------------------------------- configuration

def settings() -> dict:
    """DEFAULTS overlaid with config/repos.json "models". Accepts the old {"architect": "claude"} form."""
    user = dict(hq.load_config().get("models", {}))
    out = json.loads(json.dumps(DEFAULTS))
    out["profiles"].update(user.get("profiles", {}))
    roles = user.get("roles")
    if roles is None:  # legacy flat form: {"architect": "claude", "critic": "codex", "lead": "agy"}
        roles = {k: v for k, v in user.items() if k in DEFAULTS["roles"]}
    for role, chain in roles.items():
        chain = [chain] if isinstance(chain, str) else list(chain)
        rest = [p for p in DEFAULTS["roles"].get(role, []) if p not in chain]
        out["roles"][role] = chain + (rest if isinstance(roles.get(role), str) else [])
    for key in ("reviewers", "cooldown_minutes", "transient_cooldown_minutes", "quota_patterns", "transient_patterns"):
        if key in user:
            out[key] = user[key]
    return out


def profile(name: str) -> dict:
    p = settings()["profiles"].get(name)
    if not p:
        raise ModelError(f"Unknown model profile '{name}'. Known: {', '.join(settings()['profiles'])}")
    return p


def family(name: str) -> str:
    p = settings()["profiles"].get(name)
    return p["family"] if p else name  # "human" or a raw CLI name


def cli_of(name: str) -> str:
    p = settings()["profiles"].get(name)
    return p["cli"] if p else name


# --------------------------------------------------------------------------- cooldown state

def state_file() -> Path:
    return hq.tasks_root() / "_state" / "models.json"


def cooldowns() -> dict:
    """{profile: {"until": iso, "reason": str}} for profiles still cooling down."""
    try:
        data = json.loads(hq.read(state_file()) or "{}")
    except json.JSONDecodeError:
        return {}
    now = _dt.datetime.now().isoformat(timespec="seconds")
    return {k: v for k, v in data.items() if isinstance(v, dict) and v.get("until", "") > now}


def set_cooldown(name: str, reason: str, minutes: int | None = None) -> None:
    with _lock:
        data = cooldowns()
        until = _dt.datetime.now() + _dt.timedelta(minutes=int(minutes or settings()["cooldown_minutes"]))
        data[name] = {"until": until.isoformat(timespec="seconds"), "reason": reason[:200]}
        hq.write(state_file(), json.dumps(data, indent=2) + "\n")


def clear_cooldowns() -> None:
    hq.write(state_file(), "{}\n")


def available(name: str) -> tuple[bool, str]:
    if DRY_RUN:
        return True, ""
    try:
        p = profile(name)
    except ModelError as e:
        return False, str(e)
    if not hq.has_cli(p["cli"]) and call_model is _REAL_CALL_MODEL:
        return False, f"CLI '{p['cli']}' not installed"
    cd = cooldowns().get(name)
    if cd:
        return False, f"cooling down until {cd['until']} ({cd['reason']})"
    return True, ""


# --------------------------------------------------------------------------- one call

def model_cmd(name: str, prompt_file: Path, out_file: Path, task_dir: Path, repo_paths: list[Path]):
    """(argv, stdin_text, cwd) for a READ-ONLY, non-interactive run of a profile."""
    p = profile(name)
    extra = list(p.get("args", []))
    prompt = prompt_file.read_text(encoding="utf-8")
    cwd = repo_paths[0] if repo_paths else task_dir
    dirs = [str(x) for x in repo_paths] + [str(task_dir)]
    if p["cli"] == "claude":
        return (["claude", "-p", "--output-format", "text", *extra, "--add-dir", *dirs,
                 "--allowedTools", *CLAUDE_READ_ONLY_TOOLS, "--disallowedTools", "Edit", "Write", "NotebookEdit"],
                prompt, cwd)
    if p["cli"] == "codex":
        return (["codex", "exec", "-s", "read-only", *extra, "-C", str(cwd), "--skip-git-repo-check",
                 "--ephemeral", "--color", "never", "-o", str(out_file), "-"], prompt, cwd)
    if p["cli"] == "agy":
        short = (f"Read the file {prompt_file} and follow its instructions exactly. "
                 "Answer with the requested document only.")
        argv = ["agy", "-p", short, "--mode", "plan", "--output-format", "text",
                "--settings", json.dumps(agy_settings(dirs)), *extra]
        for d in dirs:
            argv += ["--add-dir", d]
        return argv, None, cwd
    raise ModelError(f"Profile '{name}' uses unsupported CLI '{p['cli']}'")


def call_model(name: str, argv: list[str], stdin_text: str | None, cwd: Path, timeout_s: int,
               out_file: Path) -> tuple[int, str, str]:
    """Run the CLI. Returns (exit code, answer text, raw stdout+stderr). Tests replace this function."""
    p = hq.run(argv, cwd=cwd, timeout=timeout_s, input_text=stdin_text)
    text = hq.read(out_file) if cli_of(name) == "codex" else p.stdout
    return p.returncode, text, f"--- stdout ---\n{p.stdout}\n--- stderr ---\n{p.stderr}\n"


_REAL_CALL_MODEL = call_model


def quota_kind(error_text: str) -> str | None:
    """'quota' (long cooldown), 'transient' (short cooldown) or None. Only the error tail is scanned, so an
    answer that merely talks about quotas (e.g. reviewing rate-limit code) is never mistaken for one."""
    tail = error_text[-4000:]
    st = settings()
    if any(re.search(pat, tail, re.I) for pat in st["quota_patterns"]):
        return "quota"
    if any(re.search(pat, tail, re.I) for pat in st.get("transient_patterns", DEFAULTS["transient_patterns"])):
        return "transient"
    return None


def reset_minutes(text: str, now: _dt.datetime | None = None) -> int | None:
    """Minutes until a limit resets, from messages like "resets 8pm", "resets 8:30 PM", "resets at 20:00"."""
    m = re.search(r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", text[-4000:], re.I)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if h > 23 or mi > 59:
        return None
    now = now or _dt.datetime.now()
    at = now.replace(hour=h, minute=mi, second=0, microsecond=0)
    if at <= now:
        at += _dt.timedelta(days=1)
    return max(5, min(24 * 60, int((at - now).total_seconds() // 60) + 1))


def looks_like_quota(text: str) -> bool:
    return quota_kind(text) is not None


AGY_DEFAULT = "agy default (not reported; pin it with --model)"


def model_label(name: str) -> str:
    """The real model a profile runs: its own --model, else the CLI's configured default. Only the model setting
    is read from the CLI config files (never tokens)."""
    try:
        p = profile(name)
    except ModelError:
        return "?"
    args = list(p.get("args", []))
    for flag in ("--model", "-m"):
        if flag in args and args.index(flag) + 1 < len(args):
            return args[args.index(flag) + 1]
    home = Path.home()
    if p["cli"] == "claude":
        m = os.environ.get("ANTHROPIC_MODEL")
        if not m:
            try:
                m = json.loads(hq.read(home / ".claude" / "settings.json") or "{}").get("model")
            except (json.JSONDecodeError, AttributeError):
                m = None
        return f"{m} (Claude Code default)" if m else "Claude Code default"
    if p["cli"] == "codex":
        cfg = hq.read(Path(os.environ.get("CODEX_HOME", home / ".codex")) / "config.toml")
        m = re.search(r'^\s*model\s*=\s*"([^"]+)"', cfg, re.M)
        e = re.search(r'^\s*model_reasoning_effort\s*=\s*"([^"]+)"', cfg, re.M)
        return (m.group(1) + (f" ({e.group(1)})" if e else "")) if m else "Codex default"
    if p["cli"] == "agy":
        return AGY_DEFAULT
    return "?"


def record(task_id: str, tag: str, name: str, outcome: str, secs: int, note: str = "") -> None:
    line = json.dumps({"at": hq.now(), "task": task_id, "tag": tag, "profile": name, "model": model_label(name),
                       "family": family(name), "outcome": outcome, "secs": secs, "note": note[:200],
                       "dry_run": DRY_RUN})
    with _lock:
        f = hq.tasks_root() / "_metrics" / "model-runs.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def invoke(name: str, prompt: str, task: hq.Task, tag: str, timeout_s: int) -> str:
    """Run one profile on one prompt. Raises QuotaError / ModelError; never returns junk."""
    prompt_file = task.path(f"prompts/{tag}-{name}.md")
    out_file = task.path(f"raw/{tag}-{name}.md")
    log_file = task.path(f"logs/{tag}-{name}.log")
    hq.write(prompt_file, prompt)
    out_file.parent.mkdir(parents=True, exist_ok=True)  # codex -o does not create folders
    out_file.unlink(missing_ok=True)  # never mistake a previous run's answer for this one

    if DRY_RUN:
        text = (f"[DRY-RUN answer from {name} for {tag}: not evidence]\n\n"
                '```json\n{"verdict": "DRY_RUN", "findings": []}\n```\n')
        hq.write(out_file, text)
        return text

    argv, stdin_text, cwd = model_cmd(name, prompt_file, out_file, task.dir, task.repo_paths())
    print(f">>> {name} ({tag}, up to {timeout_s // 60} min) ... ", end="", flush=True, file=sys.stderr)
    started = time.time()
    done = threading.Event()

    def heartbeat() -> None:  # long reads of several repos look like a hang without it
        while not done.wait(60):
            print(f"{int(time.time() - started) // 60}m ", end="", flush=True, file=sys.stderr)
    if call_model is _REAL_CALL_MODEL:
        threading.Thread(target=heartbeat, daemon=True).start()
    try:
        rc, text, raw = call_model(name, argv, stdin_text, cwd, timeout_s, out_file)
    except subprocess.TimeoutExpired:
        record(task.id, tag, name, "timeout", int(time.time() - started))
        raise ModelError(f"{name} timed out after {timeout_s}s ({tag}).")
    except OSError as e:
        record(task.id, tag, name, "error", int(time.time() - started), f"cannot start: {e}")
        raise ModelError(f"{name} could not start: {e}")
    finally:
        done.set()
    secs = int(time.time() - started)
    hq.write(log_file, f"model: {name} = {model_label(name)}\n$ {' '.join(shlex.quote(a) for a in argv)}\n"
                       f"exit={rc} elapsed={secs}s\n\n{raw}")
    hq.write(out_file, text)
    print(f"exit={rc} {secs}s", file=sys.stderr)
    if rc != 0 or len(text.strip()) < 20:
        kind = quota_kind(raw)
        if kind:
            st = settings()
            minutes = st["cooldown_minutes"] if kind == "quota" else st.get("transient_cooldown_minutes", 5)
            minutes = reset_minutes(raw) or minutes  # the CLI says when it resets: wait exactly that long
            record(task.id, tag, name, "quota" if kind == "quota" else "rate-limited", secs)
            raise QuotaError(f"{name} is {'out of quota' if kind == 'quota' else 'rate limited / overloaded'} "
                             f"({tag}); cooling down {minutes} min. See {log_file}", minutes)
        why = f"exit {rc}"
        if "auto-denied" in raw or "cannot prompt" in raw:
            why = "it tried a shell command outside its read-only allow list (headless runs cannot ask)"
        elif rc == 0:
            why = "empty answer"
        record(task.id, tag, name, "error", secs, why)
        raise ModelError(f"{name} failed for {tag}: {why}. See {log_file}")
    record(task.id, tag, name, "ok", secs)
    return text


# --------------------------------------------------------------------------- choosing who works

def _ordered(candidates: list[str], avoid: set[str], avoid_families: set[str], avoid_clis: set[str]) -> list[tuple[str, bool]]:
    """[(profile, same_family)] best first: other families first, then same family as a last resort."""
    ok = [c for c in candidates if c not in avoid and cli_of(c) not in avoid_clis]
    first = [(c, False) for c in ok if family(c) not in avoid_families]
    last = [(c, True) for c in ok if family(c) in avoid_families]
    return first + last


def run_role(role: str, prompt: str, task: hq.Task, tag: str, timeout_s: int, *, prefer: str | None = None,
             avoid: set[str] = frozenset(), avoid_families: set[str] = frozenset()) -> tuple[str, str, list[str]]:
    """Run `role` with fallback. Returns (profile used, answer, notes about skipped/failed profiles)."""
    chain = list(settings()["roles"].get(role, []))
    if prefer and prefer in settings()["profiles"]:
        chain = [prefer] + [c for c in chain if c != prefer]
    notes: list[str] = []
    for name, same in _ordered(chain, set(avoid), set(avoid_families), set()):
        ok, why = available(name)
        if not ok:
            notes.append(f"{name}: {why}")
            continue
        try:
            text = invoke(name, prompt, task, tag, timeout_s)
        except QuotaError as e:
            set_cooldown(name, str(e), e.minutes)
            notes.append(f"{name}: out of quota -> cooled down")
            print(f"    {name} is out of quota (cooling down {e.minutes} min); trying the next model for {role}.",
                  file=sys.stderr)
            continue
        except ModelError as e:
            notes.append(f"{name}: {e}")
            print(f"    {name} failed ({str(e).split(': ', 1)[-1].split('. See ')[0]}); trying the next model for "
                  f"{role}.", file=sys.stderr)
            continue
        if same:
            notes.append(f"{name}: same family as the work it checks (weaker independence)")
        if notes:
            print(f"    {role} done by {name} (fallback: {'; '.join(notes)})", file=sys.stderr)
        return name, text, notes
    raise NoModelAvailable(f"No model could do '{role}' for {tag}. Tried: " + ("; ".join(notes) or "nothing configured") +
                           f". Prompts are saved in {task.path('prompts')}. Wait for quota (`council models`, "
                           "`agy usage`) or run a prompt by hand and save the answer under raw/.")


def run_reviewers(author: str, n: int, override: list[str] | None, make_prompt, task: hq.Task, tag: str,
                  timeout_s: int) -> tuple[dict[str, str], dict[str, str], list[str]]:
    """Get n independent reviews in parallel, replacing reviewers that are out of quota.

    Returns (answers by profile, errors by profile, notes). Never uses the author's CLI.
    """
    pool = override or settings()["reviewers"]
    queue = _ordered(pool, {author}, {family(author)}, {cli_of(author)})
    answers: dict[str, str] = {}
    errors: dict[str, str] = {}
    notes: list[str] = []
    while len(answers) < n and queue:
        batch = []
        while queue and len(batch) < n - len(answers):
            name, same = queue.pop(0)
            ok, why = available(name)
            if not ok:
                notes.append(f"{name}: {why}")
                continue
            if same:
                notes.append(f"{name}: same family as the author (weaker independence)")
            batch.append(name)
        if not batch:
            break
        with cf.ThreadPoolExecutor(max_workers=len(batch)) as pool_ex:
            futs = {pool_ex.submit(invoke, r, make_prompt(r), task, tag, timeout_s): r for r in batch}
            for fut in cf.as_completed(futs):
                r = futs[fut]
                try:
                    answers[r] = fut.result()
                except QuotaError as e:
                    set_cooldown(r, str(e), e.minutes)
                    errors[r] = str(e)
                except ModelError as e:
                    errors[r] = str(e)
    return answers, errors, notes


# --------------------------------------------------------------------------- doctor

def agy_usage() -> str:
    if not hq.has_cli("agy"):
        return ""
    try:
        return hq.run(["agy", "usage"], timeout=60).stdout.strip()
    except subprocess.TimeoutExpired:
        return "(agy usage timed out)"


def ping(name: str, timeout_s: int = 180) -> tuple[str, str]:
    """Tiny live call: ('ok'|'quota'|'error'|'missing', detail). Costs one short request."""
    ok, why = available(name)
    if not ok:
        return ("missing" if "not installed" in why else "cooldown"), why
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        pf, of = d / "prompt.md", d / "out.md"
        pf.write_text("Reply with exactly one word: PONG", encoding="utf-8")
        argv, stdin_text, cwd = model_cmd(name, pf, of, d, [])
        started = time.time()
        try:
            rc, text, raw = call_model(name, argv, stdin_text, cwd, timeout_s, of)
        except subprocess.TimeoutExpired:
            return "error", f"timeout after {timeout_s}s"
        secs = int(time.time() - started)
    if rc == 0 and "PONG" in text.upper():
        return "ok", f"{secs}s"
    kind = quota_kind(raw)
    if kind:
        st = settings()
        set_cooldown(name, f"{kind} at doctor ping",
                     st["cooldown_minutes"] if kind == "quota" else st.get("transient_cooldown_minutes", 5))
        return kind, raw.strip().splitlines()[-1][:160] if raw.strip() else kind
    return "error", f"exit {rc}: {(raw.strip().splitlines() or [''])[-1][:160]}"
