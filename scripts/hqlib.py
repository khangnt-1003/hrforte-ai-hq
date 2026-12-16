"""Shared helpers for the _ai-hq tooling (council, sync, verify, guard hooks).

Standard library only, so it runs the same on macOS and Windows.

Key ideas a reader needs:
- HQ_ROOT is this repo. The *workspace* is the folder that holds HQ_ROOT and the company repos.
- A *task* is a folder under tasks/<TASK_ID>/ (the "blackboard"). Its machine state is meta.json;
  the markdown files are for humans and models.
- A *snapshot* is the git tree of a checkout's working copy (tracked + untracked, minus ignored files), built
  with a throw-away index so the real index is never touched.
- A *fingerprint* identifies the change a branch introduces: sorted (path, mode, blob) of every file that differs
  between the fork point from the base branch and the snapshot (or a commit). It does not depend on patch text,
  line offsets, path quoting or what develop changed elsewhere, so it survives `git commit` and a clean merge of
  develop, and changes as soon as any changed file's content changes.
- A *gate approval* stores fingerprints/sha256 of what was approved. If anything changes later, the gate reports
  STALE and the guard hook refuses push/deploy.
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Iterable

HQ_ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = HQ_ROOT / "config" / "repos.json"
TEMPLATES_DIR = HQ_ROOT / "templates"
ROLES_DIR = HQ_ROOT / "roles"
SHARED_SKILLS_DIR = HQ_ROOT / "shared-skills"
OVERLAYS_DIR = HQ_ROOT / "repo-overlays"

# Files that must never be read by a model or copied into a review patch.
SECRET_GLOBS = [".env", ".env.*", "*.env", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", "*.keystore"]
SECRET_ALLOW = {".env.example", ".env.sample", ".env.template"}
EMPTY_FINGERPRINT = "empty"


EVIDENCE_PLACEHOLDER = re.compile(r"(?i)\b(todo|tbd|pending|not (?:yet )?(?:tested|run|done|checked)|n/?a|later|"
                                  r"fixme|xxx)\b|^[-?.\s]*$|\.\.\.")


class TaskBusy(RuntimeError):
    """Another council command is changing this task right now, or changed it since we read it."""


class GitError(RuntimeError):
    pass


# --------------------------------------------------------------------------- config & paths

def load_config() -> dict:
    with open(CONFIG_FILE, encoding="utf-8") as f:
        return json.load(f)


def workspace_root(cfg: dict | None = None) -> Path:
    """Folder holding the company repos. AI_HQ_WORKSPACE overrides config (used by tests)."""
    env = os.environ.get("AI_HQ_WORKSPACE")
    if env:
        return Path(env).resolve()
    cfg = cfg or load_config()
    return (HQ_ROOT / cfg.get("workspace", "..")).resolve()


def tasks_root() -> Path:
    env = os.environ.get("AI_HQ_TASKS")
    return Path(env).resolve() if env else HQ_ROOT / "tasks"


def enabled_repos(cfg: dict | None = None) -> list[str]:
    cfg = cfg or load_config()
    return [name for name, r in cfg["repos"].items() if r.get("enabled", True)]


def repo_path(name: str, cfg: dict | None = None) -> Path:
    """Main checkout of a repo. For the checkout a task works in, use Task.repo_dir()."""
    return workspace_root(cfg) / name


def now() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def stamp() -> str:
    return _dt.datetime.now().strftime("%Y%m%d-%H%M%S")


def is_secret_path(path: str) -> bool:
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    if name in SECRET_ALLOW:
        return False
    return any(fnmatch.fnmatch(name, g) for g in SECRET_GLOBS)


# --------------------------------------------------------------------------- process helpers

def run(cmd: list[str] | str, cwd: Path | None = None, timeout: int | None = None,
        input_text: str | None = None, shell: bool = False, env: dict | None = None) -> subprocess.CompletedProcess:
    """Run a command, capture text output, never raise on non-zero exit."""
    return subprocess.run(
        cmd, cwd=str(cwd) if cwd else None, input=input_text, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=timeout, shell=shell,
        env={**os.environ, **env} if env else None,
    )


def has_cli(name: str) -> bool:
    return shutil.which(name) is not None


# --------------------------------------------------------------------------- git helpers

def git(repo: Path, *args: str) -> str:
    """Return stdout of a git command (stripped). Empty string on failure."""
    p = run(["git", "-C", str(repo), *args])
    return p.stdout.strip() if p.returncode == 0 else ""


def git_strict(repo: Path, *args: str, env: dict | None = None) -> str:
    """Like git() but raises GitError on failure (for decisions that must not silently default)."""
    p = run(["git", "-C", str(repo), *args], env=env)
    if p.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed in {repo}: {p.stderr.strip()}")
    return p.stdout


def is_git_repo(path: Path) -> bool:
    return bool(git(path, "rev-parse", "--is-inside-work-tree"))


def canonical_repo_name(path: Path) -> str | None:
    """Name of the main repo even when `path` is a linked worktree.

    hr-leave-module-personal-relief (a worktree) -> "hr-leave-module".
    """
    common = git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common:
        return None
    common_path = Path(common)
    return common_path.parent.name if common_path.name == ".git" else common_path.name


def current_branch(repo: Path) -> str:
    return git(repo, "branch", "--show-current")


def resolve_base(repo: Path, base: str) -> str | None:
    """First existing ref among origin/<base>, <base>, then main/master fallbacks."""
    for cand in (f"origin/{base}", base, "origin/main", "main", "origin/master", "master"):
        if git(repo, "rev-parse", "--verify", "--quiet", cand):
            return cand
    return None


def merge_base(repo: Path, base: str, rev: str = "HEAD") -> str | None:
    ref = resolve_base(repo, base)
    if not ref:
        return None
    return git(repo, "merge-base", rev, ref) or None


def snapshot_tree(repo: Path) -> str:
    """Git tree id of the working copy (tracked + untracked, minus ignored). Real index untouched."""
    index = git_strict(repo, "rev-parse", "--path-format=absolute", "--git-path", "index").strip()
    fd, tmp = tempfile.mkstemp(prefix="ai-hq-index-")
    os.close(fd)
    try:
        if os.path.exists(index):
            # copy2 keeps the index mtime: git's racy-clean detection then works exactly as on the real
            # index (a plain copy makes same-second, same-size edits look unchanged).
            shutil.copy2(index, tmp)
        else:
            os.unlink(tmp)
        env = {"GIT_INDEX_FILE": tmp}
        git_strict(repo, "add", "-A", "--", ".", env=env)
        return git_strict(repo, "write-tree", env=env).strip()
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _raw_changes(repo: Path, mb: str, target: str) -> list[tuple[str, str, str, str]]:
    """[(path, status, new_mode, new_blob)] between fork point and a tree/commit, NUL-safe."""
    out = git_strict(repo, "diff", "--raw", "-z", "--no-renames", "--full-index", "--no-ext-diff", mb, target)
    parts = out.split("\0")
    changes = []
    i = 0
    while i + 1 < len(parts):
        meta, path = parts[i], parts[i + 1]
        i += 2
        if not meta.startswith(":"):
            continue
        _old_mode, new_mode, _old, new_blob, status = meta[1:].split(" ")
        changes.append((path, status, new_mode, new_blob))
    return sorted(changes)


class Snapshot:
    """One consistent view of a checkout: everything (files, diff, fingerprint) comes from the same tree."""

    def __init__(self, repo: Path, base: str, rev: str | None = None):
        self.repo = repo
        self.rev = rev
        self.tree = git_strict(repo, "rev-parse", f"{rev}^{{tree}}").strip() if rev else snapshot_tree(repo)
        self.mb = merge_base(repo, base, rev or "HEAD")
        if self.mb is None and git(repo, "rev-parse", "--verify", "--quiet", "HEAD"):
            # Never fall back to HEAD silently: that would hide every commit already made on the branch.
            raise GitError(f"{repo}: cannot find where {rev or 'HEAD'} forked from '{base}' (no origin/{base}, {base}, "
                           "main or master in common history). Fetch the base branch or pass the right --base.")
        self.base_label = f"merge-base({resolve_base(repo, base)})={self.mb[:10]}" if self.mb else "no base found"
        self.changes = _raw_changes(repo, self.mb or "HEAD", self.tree)

    @property
    def files(self) -> list[str]:
        """Changed files that still exist (deleted ones cannot be linted/tested)."""
        return [p for p, status, _, _ in self.changes if status != "D"]

    @property
    def secret_files(self) -> list[str]:
        return [p for p, _, _, _ in self.changes if is_secret_path(p)]

    @property
    def fingerprint(self) -> str:
        if not self.changes:
            return EMPTY_FINGERPRINT
        h = hashlib.sha256()
        for path, status, mode, blob in self.changes:
            h.update(f"{path}\0{status}\0{mode}\0{blob}\n".encode("utf-8", "surrogateescape"))
        return h.hexdigest()

    def diff(self) -> str:
        """Unified diff fork point -> snapshot, secret files left out (never shown to a model)."""
        paths = [p for p, _, _, _ in self.changes if not is_secret_path(p)]
        if not paths:
            return ""
        out = []
        for chunk in chunks(paths, 200):
            out.append(git_strict(self.repo, "diff", "--no-color", "--no-ext-diff", "--full-index",
                                  self.mb or "HEAD", self.tree, "--", *[f":(literal){p}" for p in chunk]))
        return "".join(out)

    def stat(self) -> str:
        return git(self.repo, "diff", "--stat", self.mb or "HEAD", self.tree)


def changed_files(repo: Path, base: str) -> list[str]:
    return Snapshot(repo, base).files


def code_fingerprint(repo: Path, base: str, rev: str | None = None) -> str:
    """Fingerprint of the working copy (rev=None) or of a commit (what a push would actually send)."""
    return Snapshot(repo, base, rev).fingerprint


# --------------------------------------------------------------------------- change risk (autonomy policy)

DEFAULT_AUTONOMY = {
    "auto_commit": True,         # commit on a feature/release branch without asking
    "auto_push": True,           # push a feature/release branch without asking
    "auto_pr_create": True,      # open a PR (merging one always asks)
    "auto_deploy_envs": ["dev", "mia", "map-stag"],  # deployment/<env> merges+pushes that are routine
    "risk": {
        "paths": [
            r"(^|/)[Mm]igrations?/", r"\.migration\.ts$", r"\.entity\.ts$", r"(^|/)(schema|seeds?)/",
            r"(?i)(^|/)(iam|auth|authentication|authorization|permissions?|rbac)(/|\.)",
            r"(?i)payroll|statutory|payslip|cpf|epf|socso",
            r"(^|/)(package\.json|yarn\.lock|package-lock\.json|pnpm-lock\.yaml)$", r"\.csproj$",
            r"(^|/)Directory\.(Packages|Build)\.props$", r"(^|/)\.github/", r"(^|/)Dockerfile", r"docker-compose",
            r"(^|/)appsettings[^/]*\.json$", r"(^|/)build-utils/",
        ],
        "max_removed_lines": 40,  # lines deleted or rewritten in code that already existed (tests/docs excluded)
        "max_files": 40,
    },
}
NOT_LOGIC = re.compile(r"(\.(spec|test)\.[cm]?[jt]sx?$|(^|/)(__tests__|tests?|e2e)/|\.Tests/|\.md$|(^|/)docs/|"
                       r"(^|/)specs/|(^|/)assets/translations/)", re.I)


def autonomy(cfg: dict | None = None) -> dict:
    """The autonomy policy (config/repos.json "autonomy", defaults above)."""
    cfg = cfg if cfg is not None else load_config()
    pol = {**DEFAULT_AUTONOMY, **{k: v for k, v in cfg.get("autonomy", {}).items() if not k.startswith("$")}}
    pol["risk"] = {**DEFAULT_AUTONOMY["risk"], **pol.get("risk", {})}
    return pol


def change_risk(repo: Path, rev: str, base: str, repo_name: str | None = None) -> list[str]:
    """Why shipping `rev` (its changes since it forked from `base`) should be confirmed by a human.

    [] means routine: small and mostly additive. Reasons: sensitive paths (migrations, entities, auth, payroll,
    dependencies, CI/deploy config), deleted files, many existing lines rewritten (= changes old flow/logic),
    or a very large change. Raises GitError when git cannot answer (the caller then asks).
    """
    cfg = load_config()
    pol = autonomy(cfg)["risk"]
    mb = merge_base(repo, base, rev)
    if not mb:
        raise GitError(f"cannot find where {rev} forked from {base}")
    patterns = list(pol["paths"]) + list(cfg.get("repos", {}).get(repo_name or "", {}).get("risk_paths", []))
    risky, deleted, files, removed = [], [], 0, 0
    raw = git_strict(repo, "diff", "--numstat", "-z", "-M", "--no-color", mb, rev).split("\0")
    i = 0
    while i < len(raw) - 1:
        added, gone, path = raw[i].split("\t", 2)
        if path == "":  # rename: "a\tb\t\0old\0new\0"
            path = raw[i + 2]
            i += 3
        else:
            i += 1
        files += 1
        if any(re.search(p, path) for p in patterns):
            risky.append(path)
        if gone != "-" and not NOT_LOGIC.search(path):
            removed += int(gone)
    for line in git_strict(repo, "diff", "--name-status", "--no-renames", mb, rev).splitlines():
        st, _, path = line.partition("\t")
        if st.startswith("D") and not NOT_LOGIC.search(path):
            deleted.append(path)
    reasons = []
    if risky:
        reasons.append(f"touches sensitive areas: {', '.join(risky[:6])}{' ...' if len(risky) > 6 else ''}")
    if deleted:
        reasons.append(f"deletes {len(deleted)} existing file(s): {', '.join(deleted[:4])}")
    if removed > pol["max_removed_lines"]:
        reasons.append(f"rewrites/removes {removed} lines of existing code (routine limit {pol['max_removed_lines']}): "
                       "may change existing behaviour")
    if files > pol["max_files"]:
        reasons.append(f"{files} files changed (routine limit {pol['max_files']})")
    return reasons


def tracked(repo: Path, rel: str) -> bool:
    """Is any file at/under rel tracked? Raises GitError if git cannot answer (never guess)."""
    return bool(git_strict(repo, "ls-files", "--", rel).strip())


def worktrees(repo: Path) -> list[Path]:
    """All existing checkouts of a repo (main checkout first)."""
    out = git(repo, "worktree", "list", "--porcelain")
    paths = [Path(line[len("worktree "):]) for line in out.splitlines() if line.startswith("worktree ")]
    return [p for p in paths if p.exists()] or [repo]


# --------------------------------------------------------------------------- hashing & files

def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def sha256_file(path: Path) -> str | None:
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def write(path: Path, text: str) -> None:
    """Atomic write: a crash never leaves a truncated meta.json/findings.json behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


# --------------------------------------------------------------------------- task state

SEVERITIES = ("CRITICAL", "WARNING", "INFO")


def _pid_alive(pid: int) -> bool:
    """POSIX only (on Windows os.kill(pid, 0) would terminate the process)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class Task:
    """A council task folder: tasks/<id>/ with meta.json as the only machine state."""

    def __init__(self, task_id: str):
        self.id = task_id
        self.dir = tasks_root() / task_id
        self.meta_file = self.dir / "meta.json"
        self.corrupt = False
        self.meta: dict = {}
        if self.meta_file.exists():
            try:
                self.meta = json.loads(read(self.meta_file))
            except (json.JSONDecodeError, UnicodeDecodeError):
                self.corrupt = True
        if self.meta:
            self._normalize_legacy()
        self._rev = int(self.meta.get("rev", 0) or 0)
        self._dirs: dict[str, Path] = {}

    def _normalize_legacy(self) -> None:
        """Tasks created by the old .sh/.ps1 scripts had no lane/templates/gates."""
        m = self.meta
        m.setdefault("lane", "H" if m.get("mode") == "hotfix" else "M")
        for key in ("templates", "gates", "branches", "generated"):
            m.setdefault(key, {})
        m.setdefault("baseBranch", "develop")

    @property
    def exists(self) -> bool:
        return self.meta_file.exists()

    def save(self) -> None:
        """Write meta.json, refusing to overwrite a newer version another process saved since we read it."""
        try:
            on_disk = int(json.loads(read(self.meta_file) or "{}").get("rev", 0) or 0) if self.meta_file.exists() else 0
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError, AttributeError):
            on_disk = self._rev
        if on_disk != self._rev:
            raise TaskBusy(f"{self.meta_file} was changed by another command while this one ran (revision "
                           f"{on_disk}, expected {self._rev}): nothing saved. Run the command again.")
        self._rev += 1
        self.meta["rev"] = self._rev
        write(self.meta_file, json.dumps(self.meta, indent=2, ensure_ascii=False) + "\n")

    def plan_hash(self) -> str:
        """What reviews and Gate #2 were given for: the brief + the plan."""
        return sha256_text(read(self.path("00-brief.md")) + "\0" + read(self.path("03-plan.md")))

    def manual_evidence(self) -> list[tuple[str, str]]:
        """(label, line) of each valid line under "## Manual Evidence" of 04-impl-log.md:
        `- <what> (<repo>): PASS | <how> | <result>`. Placeholders (TODO, pending, not tested, n/a, ...) in any
        field, FAIL, a bare PASS or a missing field do not count."""
        text = read(self.path("04-impl-log.md"))
        body = "\n".join(m.group(1) for m in re.finditer(r"^## Manual Evidence[^\n]*\n(.*?)(?=^## |\Z)", text, re.S | re.M))
        return [(label, line) for label, (status, line) in self.evidence_status().items() if status == "PASS"]

    def evidence_status(self) -> dict[str, tuple[str, str]]:
        """label -> (status, line) of the NEWEST line for each check (lines are appended over time, so a later
        "- Browser QA (web): FAIL | ..." replaces an earlier PASS of the same label). Status is PASS (all fields
        real), FAIL, or OPEN (pending / TODO / incomplete)."""
        text = read(self.path("04-impl-log.md"))
        body = "\n".join(m.group(1) for m in re.finditer(r"^## Manual Evidence[^\n]*\n(.*?)(?=^## |\Z)", text, re.S | re.M))
        out: dict[str, tuple[str, str]] = {}
        for line in body.splitlines():
            line = line.strip()
            if not line.startswith("-") or ":" not in line or "_(" in line:
                continue
            label, value = line[1:].split(":", 1)
            key = re.sub(r"[\s`*]+", " ", label).strip().lower()
            fields = [x.strip() for x in value.split("|")]
            head = fields[0].upper()
            if head.startswith("FAIL"):
                status = "FAIL"
            elif head == "PASS" and len(fields) >= 3 and not any(len(x) < 2 or EVIDENCE_PLACEHOLDER.search(x)
                                                                 for x in fields[1:]):
                status = "PASS"
            else:
                status = "OPEN"
            out.pop(key, None)  # keep insertion order = newest last
            out[key] = (status, line)
        return out

    def evidence_problems(self) -> list[str]:
        """What the last real verify says still needs proof (shared by `council` and gate_state, i.e. the guard).
        Evidence names its repo in the label when the task has several repos."""
        vf = self.meta.get("verify") or {}
        if not vf or vf.get("simulated"):
            return []
        problems = []
        if set(vf.get("code", {})) != set(self.repos):  # a partial re-verify does not keep a full approval alive
            problems.append(f"last verify did not cover all repos: {sorted(set(self.repos) - set(vf.get('code', {})))}")
        for status, line in self.evidence_status().values():
            if status == "FAIL":
                problems.append(f"manual check failed (newest result): {line[:140]}")
        if vf.get("no_checks"):
            problems.append(f"no automated check ran for changed code in: {', '.join(vf['no_checks'])}")
        ev = self.manual_evidence()

        def has(repo: str, browser: bool) -> bool:
            return any(("browser" in lb.lower()) == browser and (len(self.repos) == 1 or repo in lb) for lb, _ in ev)
        untested = {n.split(":", 1)[0] for n in vf.get("no_tests", [])}
        for repo in sorted(untested & {x.split("/", 1)[0] for x in vf.get("sensitive", [])}):
            if not has(repo, False):
                files = [x.split("/", 1)[1] for x in vf["sensitive"] if x.startswith(repo + "/")]
                problems.append(f"{repo}: sensitive change ({', '.join(files[:3])}) but no test ran for it: add a "
                                f"test, or record '- <what> ({repo}): PASS | <how> | <result>' under Manual Evidence")
        for repo in vf.get("ui", []):
            if not has(repo, True):
                problems.append(f"{repo}: UI changed but no '- Browser QA ({repo}): PASS | <how> | <result>' "
                                f"line under Manual Evidence")
        return problems

    @contextlib.contextmanager
    def lock(self, command: str, stale_after_s: int = 4 * 3600):
        """One mutating council command per task at a time (macOS + Windows: an O_EXCL lock file)."""
        path = self.dir / ".lock"
        self.dir.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                break
            except FileExistsError:
                try:
                    info = json.loads(read(path) or "{}")
                except json.JSONDecodeError:
                    info = {}
                age = time.time() - path.stat().st_mtime if path.exists() else stale_after_s
                pid = int(info.get("pid", 0) or 0)
                dead = os.name != "nt" and pid > 0 and not _pid_alive(pid)
                if age < stale_after_s and not dead:
                    raise TaskBusy(f"`council {info.get('command', '?')}` (pid {pid}) is already running on task "
                                   f"{self.id} since {info.get('at', '?')}. Wait for it, or delete {path} if it died.")
                path.unlink(missing_ok=True)  # stale: the process died without cleaning up
        else:
            raise TaskBusy(f"could not lock task {self.id}")
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps({"pid": os.getpid(), "command": command, "at": now()}))
        try:
            yield
        finally:
            path.unlink(missing_ok=True)

    def log(self, event: str, **data) -> None:
        self.meta.setdefault("history", []).append({"at": now(), "event": event, **data})

    def path(self, name: str) -> Path:
        return self.dir / name

    @property
    def repos(self) -> list[str]:
        return list(self.meta.get("repos", []))

    @property
    def base(self) -> str:
        return self.meta.get("baseBranch", "develop")

    def repo_dir(self, name: str) -> Path:
        """The checkout this task works in: the worktree on the task's branch, else the main checkout."""
        if name not in self._dirs:
            main = repo_path(name)
            branch = self.meta.get("branches", {}).get(name)
            chosen = main
            if branch and main.is_dir():
                for wt in worktrees(main):
                    if current_branch(wt) == branch:
                        chosen = wt
                        break
            self._dirs[name] = chosen
        return self._dirs[name]

    def repo_paths(self) -> list[Path]:
        return [p for p in (self.repo_dir(r) for r in self.repos) if p.is_dir()]

    # -- "is this file still what the tool wrote / the template?" -------------------------------
    def is_untouched(self, name: str) -> bool:
        """True if the file is missing, still the pristine template, or exactly what we last generated."""
        p = self.path(name)
        if not p.exists():
            return True
        return sha256_file(p) in self.meta.get("generated", {}).get(name, [])

    def is_template(self, name: str) -> bool:
        return self.meta.get("templates", {}).get(name) == sha256_file(self.path(name))

    def remember_generated(self, name: str) -> None:
        self.meta.setdefault("generated", {}).setdefault(name, [])
        h = sha256_file(self.path(name))
        if h and h not in self.meta["generated"][name]:
            self.meta["generated"][name].append(h)

    def safe_write(self, name: str, text: str, force: bool = False) -> Path:
        """Write a generated file without destroying human edits or approved content.

        If the file was edited by a human, or it is the approved plan, write <name>.new.md instead.
        """
        target = self.path(name)
        approved_plan = name == "03-plan.md" and "plan" in self.meta.get("gates", {})
        if not force and (approved_plan or not self.is_untouched(name)):
            target = self.path(name.replace(".md", ".new.md"))
        write(target, text)
        if target.name == name:
            self.remember_generated(name)
        return target

    # -- findings ------------------------------------------------------------------------------------
    def findings(self) -> list[dict]:
        try:
            return json.loads(read(self.path("findings.json")) or '{"findings": []}')["findings"]
        except (json.JSONDecodeError, KeyError):
            return [{"id": "findings.json", "severity": "CRITICAL", "status": "open", "title": "findings.json is corrupt"}]

    def open_criticals(self) -> list[dict]:
        return [f for f in self.findings() if f.get("severity") == "CRITICAL" and f.get("status") in ("open", "confirmed")]

    # -- gates -------------------------------------------------------------------------------------
    def gate_state(self, gate: str, code_override: dict[str, str] | None = None) -> str:
        """PENDING | APPROVED | STALE.

        STALE when an approved file or the code changed, a repo is gone, or (release) a prerequisite was
        withdrawn: plan gate no longer valid, or a CRITICAL finding is open that was not accepted at approval.
        code_override lets the guard compare the commit being pushed instead of the working copy.
        """
        g = self.meta.get("gates", {}).get(gate)
        if not g:
            return "PENDING"
        for name, h in g.get("files", {}).items():
            if not h or sha256_file(self.path(name)) != h:
                return "STALE"
        for repo, h in g.get("code", {}).items():
            if code_override is not None and repo in code_override:
                if code_override[repo] != h:
                    return "STALE"
                continue
            rp = self.repo_dir(repo)
            if not rp.is_dir():
                return "STALE"
            try:
                if code_fingerprint(rp, self.base) != h:
                    return "STALE"
            except GitError:
                return "STALE"
        if gate == "release":
            if self.gate_state("plan") != "APPROVED":
                return "STALE"
            # A real verify run after the approval that failed withdraws it (a failure accepted at approval,
            # i.e. the same run, stays accepted).
            vf = self.meta.get("verify") or {}
            if vf and not vf.get("simulated") and not vf.get("ok") and vf.get("at") != g.get("verify_at"):
                return "STALE"
            if g.get("plan") and g["plan"] != self.plan_hash():  # brief/plan changed (even if Gate #1 re-approved)
                return "STALE"
            if set(self.evidence_problems()) - set(g.get("problems", [])):  # evidence missing now (not accepted)
                return "STALE"
            accepted = set(g.get("accepted_criticals", []))
            if any(str(f.get("id")) not in accepted for f in self.open_criticals()):
                return "STALE"
        return "APPROVED"


def all_tasks() -> list[Task]:
    root = tasks_root()
    if not root.is_dir():
        return []
    return [Task(d.name) for d in sorted(root.iterdir()) if (d / "meta.json").exists()]


def tasks_tracking(repo_name: str, branch: str) -> list[Task]:
    """Open tasks whose release branch for repo_name is `branch` (used by the guard hook).

    A corrupt task is returned too (the caller must treat it as "cannot decide" and ask).
    """
    out = []
    for t in all_tasks():
        if t.corrupt:
            out.append(t)
            continue
        if t.meta.get("closed"):
            continue
        if repo_name in t.repos and t.meta.get("branches", {}).get(repo_name) == branch:
            out.append(t)
    return out


# --------------------------------------------------------------------------- misc

FENCED_JSON = re.compile(r"```json\s*(\{.*?\})\s*```", re.S)


def last_json_block(text: str) -> dict | None:
    """Parse the last ```json {...}``` block in a model answer."""
    for m in reversed(FENCED_JSON.findall(text)):
        try:
            data = json.loads(m)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return None


def chunks(items: Iterable[str], size: int) -> list[list[str]]:
    items = list(items)
    return [items[i:i + size] for i in range(0, len(items), size)]
