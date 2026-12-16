"""The guard hook must ask before commit/push/deploy and refuse the forbidden moves."""
from __future__ import annotations

import json
import unittest

from helpers import TempWorkspace, make_repo, sh

import guard  # noqa: E402
import hqlib as hq  # noqa: E402


class GuardRules(unittest.TestCase):
    def setUp(self):
        self.ctx = TempWorkspace()
        self.ws = self.ctx.__enter__()
        self.repo = make_repo(self.ws, "hr-leave-module", "feat/x")

    def tearDown(self):
        self.ctx.__exit__(None, None, None)

    def d(self, cmd: str):
        r = guard.decide(cmd, self.repo)
        return r[0] if r else None

    def test_commit_and_push_always_ask(self):
        self.assertEqual(self.d('git commit -m "fix: x"'), "ask")
        self.assertEqual(self.d("git push"), "ask")
        self.assertEqual(self.d("git push -u origin feat/x"), "ask")
        self.assertEqual(self.d("git -C . push origin HEAD"), "ask")

    def test_protected_push_denied(self):
        self.assertEqual(self.d("git push origin develop"), "deny")
        self.assertEqual(self.d("git push origin feat/x:main"), "deny")
        self.assertEqual(self.d("cd src && git push origin master"), "deny")

    def test_one_way_deploy(self):
        self.assertEqual(self.d("git merge deployment/dev"), "deny")
        self.assertEqual(self.d("git merge origin/deployment/mia"), "deny")
        self.assertEqual(self.d("git pull origin deployment/map-stag"), "deny")
        self.assertEqual(self.d("git rebase deployment/dev"), "deny")
        # Deploy itself: checkout deployment branch then merge the release branch -> ask, not deny.
        self.assertEqual(self.d("git checkout deployment/dev && git merge feat/x --no-edit"), "ask")
        self.assertEqual(self.d("git push origin deployment/dev"), "ask")

    def test_on_deployment_branch(self):
        sh(self.repo, "git", "checkout", "-q", "-b", "deployment/dev")
        self.assertEqual(self.d("git merge feat/x"), "ask")
        self.assertEqual(self.d("git pull origin deployment/dev"), "ask")

    def test_secrets(self):
        self.assertEqual(self.d("cat .env"), "deny")
        self.assertEqual(self.d("grep DB_PASS .env.mia"), "deny")
        self.assertEqual(self.d("head -5 HRForte.Api2/.env"), "deny")
        self.assertEqual(self.d("cat key.pem"), "deny")
        self.assertIsNone(self.d("cat .env.example"))
        self.assertIsNone(self.d("cp .env.example .env"))

    def test_gate_approval_is_human(self):
        self.assertEqual(self.d("../_ai-hq/scripts/council.sh approve --task-id CU-1 --gate plan"), "ask")
        self.assertEqual(self.d("python3 scripts/council.py approve -t CU-1 --gate release --yes"), "ask")
        self.assertIsNone(self.d("../_ai-hq/scripts/council.sh status"))

    def test_misc(self):
        self.assertEqual(self.d("gh pr create --base develop"), "ask")
        self.assertEqual(self.d("git reset --hard HEAD~1"), "ask")
        self.assertEqual(self.d("yarn typeorm migration:run"), "ask")
        self.assertIsNone(self.d("git status && git diff --stat"))
        self.assertIsNone(self.d("ls -la"))

    def approve_release(self, t, fp):
        t.path("03-plan.md").parent.mkdir(parents=True, exist_ok=True)
        t.path("03-plan.md").write_text("plan")
        t.meta["gates"] = {"plan": {"files": {"03-plan.md": hq.sha256_file(t.path("03-plan.md"))}},
                           "release": {"files": {}, "code": {"hr-leave-module": fp}}}
        t.save()

    def test_council_release_gate_blocks_push(self):
        t = hq.Task("CU-1")
        t.meta = {"taskId": "CU-1", "repos": ["hr-leave-module"], "baseBranch": "develop",
                  "branches": {"hr-leave-module": "feat/x"}, "gates": {}}
        t.save()
        r = guard.decide("git push origin feat/x", self.repo)
        self.assertEqual(r[0], "deny")
        self.assertIn("CU-1", r[1])
        self.assertEqual(self.d("git push"), "deny")  # no refspec: still the tracked branch
        self.assertEqual(self.d("git checkout deployment/dev"), "deny")
        # Approve release for the committed code -> push asks again.
        (self.repo / "src" / "a.ts").write_text("export const a = 2;\n")
        sh(self.repo, "git", "commit", "-qam", "fix")
        self.approve_release(hq.Task("CU-1"), hq.code_fingerprint(self.repo, "develop"))
        self.assertEqual(self.d("git push origin feat/x"), "ask")
        self.assertEqual(self.d("git push origin +feat/x"), "ask")
        # A new commit after approval -> the pushed commit no longer matches -> deny.
        (self.repo / "src" / "a.ts").write_text("export const a = 3;\n")
        sh(self.repo, "git", "commit", "-qam", "more")
        self.assertEqual(self.d("git push origin feat/x"), "deny")
        self.assertEqual(self.d("git push origin HEAD:feat/x"), "deny")

    def test_push_checks_the_commit_not_the_working_copy(self):
        t = hq.Task("CU-1")
        t.meta = {"taskId": "CU-1", "repos": ["hr-leave-module"], "baseBranch": "develop",
                  "branches": {"hr-leave-module": "feat/x"}, "gates": {}}
        # Reviewed + approved working copy: a = 2 ...
        (self.repo / "src" / "a.ts").write_text("export const a = 2;\n")
        self.approve_release(t, hq.code_fingerprint(self.repo, "develop"))
        self.assertEqual(hq.Task("CU-1").gate_state("release"), "APPROVED")
        # ... but the commit contains something else (index edited, then working copy restored).
        (self.repo / "src" / "a.ts").write_text("export const a = 666;\n")
        sh(self.repo, "git", "commit", "-qam", "sneaky")
        (self.repo / "src" / "a.ts").write_text("export const a = 2;\n")
        self.assertEqual(hq.Task("CU-1").gate_state("release"), "APPROVED")  # working copy still matches
        self.assertEqual(self.d("git push origin feat/x"), "deny")  # but the pushed commit does not

    def test_corrupt_task_makes_push_ask_not_allow(self):
        t = hq.Task("BAD")
        t.dir.mkdir(parents=True)
        t.meta_file.write_text("{oops")
        r = guard.decide("git push origin feat/x", self.repo)
        self.assertEqual(r[0], "ask")

    def test_bypass_attempts_still_ask(self):
        cases = [
            'bash -c "git commit -m x"',
            "sh -c 'git push origin feat/x'",
            "(git commit -m x)",
            "echo hi # comment\ngit commit -m x",
            '"#"; git push',
            "env FOO=1 git commit -m x",
            "xargs git push < /dev/null",
            "timeout 5 git push",
            "echo $(git push)",
            "echo `git push`",
            "eval git push",
            'git commit -m "unclosed',
            "git -c core.x=1 commit -m x",
            "true; git push",
            "git status || git commit -m x",
        ]
        for cmd in cases:
            self.assertIn(self.d(cmd), ("ask", "deny"), cmd)
        self.assertEqual(self.d('bash -c "git push origin develop"'), "deny")
        self.assertEqual(self.d("(cd src && git merge deployment/dev)"), "deny")

    def test_git_alias_is_resolved(self):
        sh(self.repo, "git", "config", "alias.ci", "commit")
        sh(self.repo, "git", "config", "alias.ship", "!git push origin develop")
        sh(self.repo, "git", "config", "alias.pd", "push origin develop")
        self.assertEqual(self.d("git ci -m x"), "ask")
        self.assertEqual(self.d("git ship"), "ask")
        self.assertEqual(self.d("git pd"), "deny")

    def test_option_values_are_not_branches(self):
        self.assertIsNone(self.d("git checkout -- src/a.ts"))
        self.assertIsNone(self.d("git checkout deployment/dev -- src/a.ts"))  # restore files only
        self.assertEqual(self.d('git merge -m "from deployment/dev" feat/y'), None)
        self.assertEqual(self.d("git merge -m msg deployment/dev"), "deny")
        self.assertIsNone(self.d("git diff $(git merge-base HEAD develop)"))
        self.assertIsNone(self.d("git branch --show-current"))

    def test_hook_output_format(self):
        out = guard.pretooluse({"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}, "cwd": str(self.repo)})
        hso = out["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "PreToolUse")
        self.assertEqual(hso["permissionDecision"], "ask")
        self.assertIsNone(guard.pretooluse({"tool_name": "Read", "tool_input": {}, "cwd": str(self.repo)}))
        json.dumps(out)

    def test_sessionstart_warns_on_deployment_branch(self):
        sh(self.repo, "git", "checkout", "-q", "-b", "deployment/mia")
        out = guard.sessionstart({"cwd": str(self.repo)})
        self.assertIn("deployment/mia", out["hookSpecificOutput"]["additionalContext"])


if __name__ == "__main__":
    unittest.main()
