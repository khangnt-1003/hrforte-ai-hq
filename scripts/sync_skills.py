#!/usr/bin/env python3
"""Copy _ai-hq shared skills + repo overlays into every checkout (main + worktrees) of each repo.

Guarantees:
- Company git status stays clean: everything installed is listed in .git/info/exclude (local to this machine,
  shared by all worktrees) and verified with `git check-ignore` afterwards; anything still visible is removed.
- Never overwrites or deletes something it does not own: a destination is replaced only if it is missing or was
  installed by us before (listed in .ai-hq-manifest.json). Tracked files, symlinks and unknown local folders
  are skipped with a warning.
- Removes skills it installed earlier that no longer exist in _ai-hq.

Usage: sync_skills.py [--repos a,b] [--dry-run]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hqlib as hq  # noqa: E402

MANIFEST = ".ai-hq-manifest.json"
EXCLUDE_HEADER = "# _ai-hq local-only skills & overlays (never commit to the company repo)"
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
DRY = False


class SyncError(Exception):
    pass


def exclude_file(checkout: Path) -> Path:
    common = hq.git_strict(checkout, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    return Path(common) / "info" / "exclude"


def add_excludes(checkout: Path, entries: list[str]) -> None:
    if DRY:
        return
    ef = exclude_file(checkout)
    lines = hq.read(ef).splitlines()
    missing = [e for e in dict.fromkeys(entries) if e not in lines]
    if not missing:
        return
    if EXCLUDE_HEADER not in lines:
        missing = ["", EXCLUDE_HEADER, *missing]
    ef.parent.mkdir(parents=True, exist_ok=True)
    with open(ef, "a", encoding="utf-8") as f:
        f.write("\n".join(missing) + "\n")


def is_ignored(checkout: Path, rel: str) -> bool:
    return hq.run(["git", "-C", str(checkout), "check-ignore", "-q", "--", rel]).returncode == 0


def has_symlink_ancestor(checkout: Path, rel: str) -> bool:
    p = checkout
    for part in Path(rel).parts:
        p = p / part
        if p.is_symlink():
            return True
    return False


def skill_sources(repo_name: str) -> dict[str, Path]:
    """name -> source dir. Repo overlays win over shared skills with the same name."""
    cfg = hq.load_config()["repos"].get(repo_name, {})
    skip = set(cfg.get("skip_shared_skills", []))
    src = {d.name: d for d in sorted(hq.SHARED_SKILLS_DIR.iterdir()) if d.is_dir() and d.name not in skip}
    ov = hq.OVERLAYS_DIR / repo_name / ".agents" / "skills"
    if ov.is_dir():
        src.update({d.name: d for d in sorted(ov.iterdir()) if d.is_dir()})
    return src


def read_manifest(path: Path) -> dict[str, str]:
    """name -> content hash of what we installed ("" = unknown, from the old list-only manifest)."""
    try:
        data = json.loads(hq.read(path) or "{}")
    except json.JSONDecodeError:
        return {}
    items = data.items() if isinstance(data, dict) else ((n, "") for n in data)
    return {n: (h if isinstance(h, str) else "") for n, h in items if isinstance(n, str) and SAFE_NAME.match(n)}


def tree_hash(path: Path) -> str:
    """Content hash of a skill folder (relative paths + bytes), independent of timestamps."""
    h = hashlib.sha256()
    for f in sorted(x for x in path.rglob("*") if x.is_file() and not x.is_symlink()):
        h.update(f.relative_to(path).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def replace_dir(src: Path, dest: Path) -> None:
    """Copy src over dest without ever leaving a half-written or missing skill: copy beside it, then swap."""
    tmp, old = backup_paths(dest)
    recover(dest)
    if tmp.exists():
        shutil.rmtree(tmp)
    shutil.copytree(src, tmp, symlinks=True)
    if not (tmp / "SKILL.md").is_file():
        shutil.rmtree(tmp, ignore_errors=True)
        raise SyncError(f"copy of {src.name} is incomplete: kept the installed version")
    if dest.exists():
        os.replace(dest, old)
    try:
        os.replace(tmp, dest)
    except OSError:
        if old.exists() and not dest.exists():
            os.replace(old, dest)  # roll back: the previous version stays installed
        raise
    shutil.rmtree(old, ignore_errors=True)


def backup_paths(dest: Path) -> tuple[Path, Path]:
    return dest.with_name(f".{dest.name}.ai-hq-new"), dest.with_name(f".{dest.name}.ai-hq-old")


def recover(dest: Path) -> None:
    """An earlier sync died between the two renames: put the previous version back before anything else."""
    _, old = backup_paths(dest)
    if old.exists():
        if dest.exists():
            shutil.rmtree(old, ignore_errors=True)
        else:
            os.replace(old, dest)


def install_skills(checkout: Path, rel_dir: str, sources: dict[str, Path], warn) -> list[str]:
    """Install skills into checkout/rel_dir. Returns the paths (relative) we own there."""
    if has_symlink_ancestor(checkout, rel_dir):
        warn(f"{rel_dir} goes through a symlink: skipped.")
        return []
    target = checkout / rel_dir
    manifest_rel = f"{rel_dir}/{MANIFEST}"
    if hq.tracked(checkout, manifest_rel):
        raise SyncError(f"{manifest_rel} is tracked by the company repo: refusing to touch it.")
    owned_before = read_manifest(target / MANIFEST)
    if not DRY:
        target.mkdir(parents=True, exist_ok=True)
    installed: dict[str, str] = {}
    for name, src in sources.items():
        rel = f"{rel_dir}/{name}"
        dest = target / name
        if hq.tracked(checkout, rel):
            warn(f"{rel} is tracked by the company repo: kept theirs, skipped ours (rename one of them).")
            continue
        if dest.is_symlink():
            warn(f"{rel} is a symlink: skipped.")
            continue
        if dest.exists() and name not in owned_before:
            warn(f"{rel} already exists and was not installed by _ai-hq: left untouched.")
            continue
        want = tree_hash(src)
        if not DRY:
            recover(dest)
        if dest.exists():
            have = tree_hash(dest)
            if have == want:
                installed[name] = want  # unchanged: nothing to write
                continue
            if owned_before.get(name) and have != owned_before[name]:
                warn(f"{rel} was edited in this checkout since the last sync: replaced by the _ai-hq version "
                     f"(the old copy is gone; make lasting changes in _ai-hq/shared-skills or repo-overlays).")
        if not DRY:
            replace_dir(src, dest)
        installed[name] = want
    for gone in sorted(set(owned_before) - set(sources)):
        stale = target / gone
        if stale.is_dir() and not stale.is_symlink() and not hq.tracked(checkout, f"{rel_dir}/{gone}") and not DRY:
            shutil.rmtree(stale)
    if not DRY:
        hq.write(target / MANIFEST, json.dumps(dict(sorted(installed.items())), indent=2) + "\n")
    return [f"{rel_dir}/{n}" for n in sorted(installed)] + [manifest_rel]


def link_or_mirror(checkout: Path, mirror: str, sources: dict[str, Path], warn) -> list[str]:
    """Make a tool-specific skills dir (e.g. .claude/skills) see the same skills."""
    path = checkout / mirror
    if path.is_symlink():
        return []  # already points somewhere (normally ../.agents/skills)
    if path.is_dir():  # a real dir (company-tracked or local): copy our skills in, one by one
        return install_skills(checkout, mirror, sources, warn)
    if hq.tracked(checkout, mirror):
        return []
    if has_symlink_ancestor(checkout, str(Path(mirror).parent)):
        warn(f"{mirror}: parent is a symlink, skipped.")
        return []
    if not DRY:
        path.parent.mkdir(parents=True, exist_ok=True)
        rel_target = os.path.relpath(checkout / ".agents" / "skills", path.parent)
        try:
            os.symlink(rel_target, path, target_is_directory=True)
        except OSError:  # Windows without symlink rights: fall back to a copy
            return install_skills(checkout, mirror, sources, warn)
    return [mirror]


def sync_checkout(repo_name: str, checkout: Path, quiet: bool = True) -> list[str]:
    """Sync one checkout. Returns warnings (empty list = clean)."""
    warnings: list[str] = []

    def warn(msg: str) -> None:
        warnings.append(msg)
        print(f"    [WARN] {msg}")

    try:
        sources = skill_sources(repo_name)
        owned = install_skills(checkout, ".agents/skills", sources, warn)

        overlay_root = hq.OVERLAYS_DIR / repo_name
        if overlay_root.is_dir():
            for f in sorted(overlay_root.iterdir()):
                if not f.is_file():
                    continue
                dest = checkout / f.name
                if hq.tracked(checkout, f.name):
                    warn(f"{f.name} is tracked by the company repo: not overwritten.")
                    continue
                if dest.is_symlink():
                    warn(f"{f.name} is a symlink: not overwritten.")
                    continue
                if not DRY:
                    shutil.copyfile(f, dest)
                owned.append(f.name)

        for mirror in hq.load_config().get("skill_mirrors", [".claude/skills"]):
            owned += link_or_mirror(checkout, mirror, sources, warn)

        add_excludes(checkout, [f"/{p}" + ("/" if (checkout / p).is_dir() and not (checkout / p).is_symlink() else "")
                                for p in owned])
        if not DRY:
            for p in owned:  # a .gitignore negation (!AGENTS.md) beats info/exclude: never leave status dirty
                if not is_ignored(checkout, p) and not hq.tracked(checkout, p):
                    warn(f"{p} is still visible to git (a .gitignore rule un-ignores it): removed our copy.")
                    target = checkout / p
                    if target.is_symlink() or target.is_file():
                        target.unlink()
                    elif target.is_dir():
                        shutil.rmtree(target)
    except (hq.GitError, SyncError, OSError) as e:
        warn(f"sync aborted for this checkout: {e}")
    if not quiet:
        print(f"    [{'OK' if not warnings else 'WARN'}] {checkout}")
    return warnings


def checkout_status(repo_name: str, checkout: Path) -> dict[str, list[str]]:
    """What a checkout has of what _ai-hq would install: ok / missing / outdated / native (the company's own
    skill of the same name wins). Read-only."""
    out: dict[str, list[str]] = {"ok": [], "missing": [], "outdated": [], "native": []}
    for name, src in skill_sources(repo_name).items():
        dest = checkout / ".agents" / "skills" / name
        if hq.tracked(checkout, f".agents/skills/{name}"):
            out["native"].append(name)
        elif not dest.is_dir():
            out["missing"].append(name)
        else:
            out["ok" if tree_hash(dest) == tree_hash(src) else "outdated"].append(name)
    overlay_root = hq.OVERLAYS_DIR / repo_name
    for f in sorted(overlay_root.iterdir()) if overlay_root.is_dir() else []:
        if f.is_file() and not hq.tracked(checkout, f.name):
            dest = checkout / f.name
            key = "missing" if not dest.is_file() else ("ok" if dest.read_bytes() == f.read_bytes() else "outdated")
            out[key].append(f.name)
    return out


def main(argv: list[str] | None = None) -> int:
    global DRY
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repos", "-r", help="comma list (default: enabled repos in config/repos.json)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--check", action="store_true",
                    help="only report missing/outdated skills per checkout (exit 1 if any, 2 on error); changes nothing")
    a = ap.parse_args(argv)
    DRY = a.dry_run or a.check
    repos = [r.strip() for r in a.repos.split(",")] if a.repos else hq.enabled_repos()
    print(f"Workspace: {hq.workspace_root()}")
    total_warn = stale = errors = 0
    for repo_name in repos:
        rp = hq.repo_path(repo_name)
        if not hq.is_git_repo(rp):
            print(f"  [SKIP] {repo_name}: not found at {rp}")
            continue
        print(f"  {repo_name}:")
        for wt in hq.worktrees(rp):
            if DRY:
                try:
                    st = checkout_status(repo_name, wt)
                except (hq.GitError, OSError) as e:
                    print(f"    [ERROR] {wt}: {e}")
                    errors += 1
                    continue
                need = len(st["missing"]) + len(st["outdated"])
                stale += need
                print(f"    [{'SYNC NEEDED' if need else 'OK'}] {wt}: installed {len(st['ok'])}, missing "
                      f"{len(st['missing'])}, outdated {len(st['outdated'])}, company's own {len(st['native'])}"
                      + (f" ({', '.join((st['missing'] + st['outdated'])[:6])})" if need else ""))
                if a.check:
                    continue
            total_warn += len(sync_checkout(repo_name, wt, quiet=False))
    if a.check:
        print(f"Check done. {stale} skill(s)/file(s) to sync{'; run sync_skills.py' if stale else ''}.")
        return 2 if errors else (1 if stale else 0)
    print(f"Done{' (dry run)' if DRY else ''}. Warnings: {total_warn}"
          + (f". {stale} skill(s)/file(s) would be synced." if DRY else ""))
    return 1 if total_warn else 0


if __name__ == "__main__":
    sys.exit(main())
