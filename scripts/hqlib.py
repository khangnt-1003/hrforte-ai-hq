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

import datetime as _dt
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Iterable

HQ_ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = HQ_ROOT / "config" / "repos.json"
TEMPLATES_DIR = HQ_ROOT / "templates"
ROLES_DIR = HQ_ROOT / "roles"
SHARED_SKILLS_DIR = HQ_ROOT / "shared-skills"
OVERLAYS_DIR = HQ_ROOT / "repo-overlays"

# Files that must never be read by a model or copied into a review patch.
SECRET_GLOBS = [".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", "*.keystore"]
SECRET_ALLOW = {".env.example", ".env.sample", ".env.template"}
EMPTY_FINGERPRINT = "empty"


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
        write(self.meta_file, json.dumps(self.meta, indent=2, ensure_ascii=False) + "\n")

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
