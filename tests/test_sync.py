"""Skill sync must keep company git status clean, reach worktrees and never overwrite tracked files."""
from __future__ import annotations

import io
import unittest
from unittest import mock
from contextlib import redirect_stdout

from helpers import TempWorkspace, make_repo, sh

import hqlib as hq  # noqa: E402
import sync_skills  # noqa: E402


class SyncSkills(unittest.TestCase):
    def setUp(self):
        self.ctx = TempWorkspace()
        self.ws = self.ctx.__enter__()
        self.repo = make_repo(self.ws, "hr-leave-module")
        # Company already tracks a skill with the same name as one of ours, and a tracked .claude/skills symlink.
        (self.repo / ".agents" / "skills" / "council").mkdir(parents=True)
        (self.repo / ".agents" / "skills" / "council" / "SKILL.md").write_text("company version\n")
        (self.repo / ".claude").mkdir()
        (self.repo / ".claude" / "skills").symlink_to("../.agents/skills")
        sh(self.repo, "git", "add", ".")
        sh(self.repo, "git", "commit", "-q", "-m", "company skills")
        self.wt = self.ws / "hr-leave-module-wt"
        sh(self.repo, "git", "worktree", "add", "-q", "-b", "feat/wt", str(self.wt))

    def tearDown(self):
        self.ctx.__exit__(None, None, None)

    def sync(self):
        with redirect_stdout(io.StringIO()) as out:
            sync_skills.main(["--repos", "hr-leave-module"])
        return out.getvalue()

    def test_sync_is_clean_safe_and_reaches_worktrees(self):
        out = self.sync()
        for checkout in (self.repo, self.wt):
            self.assertTrue((checkout / ".agents/skills/blast-radius/SKILL.md").exists(), checkout)
            self.assertTrue((checkout / ".agents/skills/bullmq-and-utc-safety/SKILL.md").exists())  # overlay
            self.assertEqual((checkout / ".agents/skills/council/SKILL.md").read_text(), "company version\n")
            self.assertEqual(hq.git(checkout, "status", "--porcelain"), "", f"dirty: {checkout}")
        self.assertIn("tracked by the company repo", out)

    def test_resync_is_idempotent_and_removes_retired_skills(self):
        self.sync()
        exclude = (self.repo / ".git" / "info" / "exclude").read_text()
        (self.repo / ".agents/skills/old-skill").mkdir()
        manifest = self.repo / ".agents/skills" / sync_skills.MANIFEST
        manifest.write_text(manifest.read_text().replace("{", '{\n  "old-skill": "",', 1))
        self.sync()
        self.assertEqual((self.repo / ".git" / "info" / "exclude").read_text(), exclude)
        self.assertFalse((self.repo / ".agents/skills/old-skill").exists())

    def test_unchanged_skills_are_not_rewritten_and_local_edits_are_reported(self):
        self.sync()
        skill = self.repo / ".agents/skills/blast-radius/SKILL.md"
        stamp = skill.stat().st_mtime_ns
        out = self.sync()
        self.assertEqual(skill.stat().st_mtime_ns, stamp)  # identical content: not copied again
        self.assertNotIn("edited in this checkout", out)
        skill.write_text("local tweak\n")
        out = self.sync()
        self.assertIn("edited in this checkout", out)
        self.assertNotEqual(skill.read_text(), "local tweak\n")
        self.assertEqual([p.name for p in skill.parent.parent.iterdir() if ".ai-hq-" in p.name and p.is_dir()], [])

    def test_failed_swap_rolls_back_and_an_interrupted_sync_recovers(self):
        self.sync()
        skill = self.repo / ".agents/skills/blast-radius"
        skill.joinpath("SKILL.md").write_text("old version\n")
        real = sync_skills.os.replace
        calls = []

        def flaky(a, b):
            calls.append((a, b))
            if len(calls) == 2:  # the new copy -> dest rename fails (e.g. a file locked on Windows)
                raise OSError("locked")
            return real(a, b)

        with mock.patch.object(sync_skills.os, "replace", flaky):
            with self.assertRaises(OSError):
                sync_skills.replace_dir(hq.HQ_ROOT / "shared-skills" / "blast-radius", skill)
        self.assertEqual(skill.joinpath("SKILL.md").read_text(), "old version\n")  # rolled back
        # A sync killed between the two renames leaves only the backup: the next run restores it first.
        backup = skill.with_name(".blast-radius.ai-hq-old")
        real(skill, backup)
        sync_skills.recover(skill)
        self.assertEqual(skill.joinpath("SKILL.md").read_text(), "old version\n")
        self.assertFalse(backup.exists())

    def test_check_reports_missing_and_outdated_without_writing(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = sync_skills.main(["--check", "--repos", "hr-leave-module"])
        self.assertEqual(rc, 1)
        self.assertIn("SYNC NEEDED", out.getvalue())
        self.assertFalse((self.repo / ".agents/skills/blast-radius").exists())  # nothing written
        self.sync()
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(sync_skills.main(["--check", "--repos", "hr-leave-module"]), 0)
        (self.repo / ".agents/skills/blast-radius/SKILL.md").write_text("edited\n")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(sync_skills.main(["--check", "--repos", "hr-leave-module"]), 1)
        self.assertIn("outdated 1", out.getvalue())

    def test_first_run_never_deletes_unknown_local_folder(self):
        mine = self.repo / ".agents/skills/blast-radius"
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text("my local experiment\n")
        out = self.sync()
        self.assertEqual((mine / "SKILL.md").read_text(), "my local experiment\n")
        self.assertIn("not installed by _ai-hq", out)

    def test_manifest_entries_are_validated(self):
        self.sync()
        victim = self.repo / "keep-me"
        victim.mkdir()
        manifest = self.repo / ".agents/skills" / sync_skills.MANIFEST
        manifest.write_text('["../../keep-me", "blast-radius"]')
        self.sync()
        self.assertTrue(victim.exists())

    def test_tracked_manifest_aborts_checkout(self):
        manifest = self.repo / ".agents/skills" / sync_skills.MANIFEST
        manifest.write_text('["council"]')
        sh(self.repo, "git", "add", "-f", str(manifest))
        sh(self.repo, "git", "commit", "-q", "-m", "oops")
        before = manifest.read_text()
        out = self.sync()
        self.assertIn("tracked by the company repo: refusing", out)
        self.assertEqual(manifest.read_text(), before)
        self.assertTrue((self.repo / ".agents/skills/council/SKILL.md").exists())

    def test_gitignore_negation_never_leaves_status_dirty(self):
        (self.repo / ".gitignore").write_text("!/.agents/skills/blast-radius/\n")
        sh(self.repo, "git", "add", ".gitignore")
        sh(self.repo, "git", "commit", "-q", "-m", "gitignore")
        self.sync()
        self.assertEqual(hq.git(self.repo, "status", "--porcelain", "--untracked-files=all"), "")

    def test_status_clean_with_all_untracked_files(self):
        self.sync()
        for checkout in (self.repo, self.wt):
            self.assertEqual(hq.git(checkout, "status", "--porcelain", "--untracked-files=all"), "")


if __name__ == "__main__":
    unittest.main()
