#!/usr/bin/env python3
"""One-command machine setup for _ai-hq (macOS, Linux, Windows).

1. Check the CLIs (git, python, node, claude, codex, agy, gh).
2. Sync shared skills + overlays into every repo checkout and worktree (local-only, git status stays clean).
3. Install the safety guards (Claude Code hooks, Codex/Antigravity house rules). Skip with --no-guards.
4. Check skills against the real repos (stale commands/paths).
5. Show each repo's branch and warn if one is left on a deployment branch.

Nothing here commits, pushes or changes a company branch.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hqlib as hq  # noqa: E402

HINTS = {
    "git": "macOS: xcode-select --install | Windows: winget install Git.Git",
    "node": "macOS: brew install node@22 | Windows: winget install OpenJS.NodeJS.LTS",
    "claude": "curl -fsSL https://claude.ai/install.sh | bash (Windows: see claude.ai/download), then `claude`",
    "codex": "npm install -g @openai/codex && codex login",
    "agy": "curl -fsSL https://antigravity.google/cli/install.sh | bash (Windows: irm .../install.ps1 | iex), then `agy`",
    "gh": "macOS: brew install gh | Windows: winget install GitHub.cli ; then gh auth login",
}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-guards", action="store_true", help="do not install hooks/house rules")
    a = ap.parse_args(argv)

    print(f"=== _ai-hq bootstrap ===\nHQ:        {hq.HQ_ROOT}\nWorkspace: {hq.workspace_root()}\n")
    print("1. CLIs")
    print(f"  [OK]      python   -> {sys.executable} ({sys.version.split()[0]})")
    for name, hint in HINTS.items():
        path = shutil.which(name)
        print(f"  {'[OK]     ' if path else '[MISSING]'} {name:<8} -> {path or 'install: ' + hint}")

    print("\n2. Skills")
    import sync_skills
    failed = {}
    if sync_skills.main([]):
        failed["skills sync"] = "warnings above"

    print("\n3. Guards")
    if a.no_guards:
        print("  skipped (--no-guards)")
    else:
        import install_guards
        if install_guards.main([]):
            failed["guards"] = "install failed"

    print("\n4. Skill freshness")
    import check_skills
    if check_skills.main([]):
        failed["skill check"] = "errors above"

    print("\n5. Repos")
    prefix = hq.load_config()["deployment_branch_prefix"]
    for name in hq.enabled_repos():
        rp = hq.repo_path(name)
        if not hq.is_git_repo(rp):
            print(f"  {name:<18} not cloned at {rp}")
            continue
        for wt in hq.worktrees(rp):
            branch = hq.current_branch(wt)
            dirty = len([l for l in hq.git(wt, "status", "--porcelain").splitlines() if l])
            warn = "  <-- ON A DEPLOYMENT BRANCH: check out the release branch before coding" if branch.startswith(prefix) else ""
            print(f"  {wt.name:<48} {branch:<45} changes={dirty}{warn}")
    if failed:
        print("\nFinished WITH PROBLEMS: " + ", ".join(f"{k} ({v})" for k, v in failed.items()))
        return 1
    print("\nDone. Try: scripts/council.sh status   (Windows: scripts\\council.ps1 status)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
