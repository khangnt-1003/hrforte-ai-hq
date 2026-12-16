"""Test helpers: build throw-away git repos in a temp workspace (never touches real repos)."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "hooks"))


def sh(cwd: Path, *args: str) -> str:
    p = subprocess.run(list(args), cwd=cwd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"{args} failed: {p.stderr}")
    return p.stdout


def make_repo(ws: Path, name: str, branch: str = "feat/x") -> Path:
    """Repo with a `develop` branch and a feature branch checked out."""
    repo = ws / name
    repo.mkdir(parents=True)
    sh(repo, "git", "init", "-q", "-b", "develop")
    sh(repo, "git", "config", "user.email", "t@example.com")
    sh(repo, "git", "config", "user.name", "t")
    sh(repo, "git", "config", "commit.gpgsign", "false")
    (repo / "src").mkdir()
    (repo / "src" / "a.ts").write_text("export const a = 1;\n")
    sh(repo, "git", "add", ".")
    sh(repo, "git", "commit", "-q", "-m", "init")
    sh(repo, "git", "checkout", "-q", "-b", branch)
    return repo


class TempWorkspace:
    """Context manager: AI_HQ_WORKSPACE / AI_HQ_TASKS point into a temp dir."""

    def __enter__(self) -> Path:
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name).resolve()
        self._old = {k: os.environ.get(k) for k in ("AI_HQ_WORKSPACE", "AI_HQ_TASKS")}
        os.environ["AI_HQ_WORKSPACE"] = str(self.ws)
        os.environ["AI_HQ_TASKS"] = str(self.ws / "_tasks")
        return self.ws

    def __exit__(self, *exc) -> None:
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()
