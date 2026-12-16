"""End-to-end council flow with fake models and fake checks (no model is called, no real repo is touched)."""
from __future__ import annotations

import io
import json
import sys
import unittest
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout

from helpers import TempWorkspace, make_repo, sh

import council  # noqa: E402
import models  # noqa: E402
import hqlib as hq  # noqa: E402


def run(*argv: str, dry: bool = False) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = council.main((["--dry-run"] if dry else []) + list(argv))
    return rc, out.getvalue() + err.getvalue()


def review_answer(verdict: str, findings: list[dict]) -> str:
    return "Review text\n```json\n" + json.dumps({"verdict": verdict, "findings": findings}) + "\n```\n"


class FakeWorld(unittest.TestCase):
    """Replaces model CLIs and check commands. `self.answers[(tag_prefix, model)]` = text to return."""

    def setUp(self):
        self.ctx = TempWorkspace()
        self.ws = self.ctx.__enter__()
        self.repo = make_repo(self.ws, "hr-leave-module", "feat/CU-1")
        self.answers: dict[tuple[str, str], str] = {}
        self.calls: list[tuple[str, str]] = []
        self.check_rc = 0
        self.check_hook = None
        self.quota: set[str] = set()     # profiles that answer "usage limit reached"
        self.broken: set[str] = set()    # profiles that crash
        self._saved = (models.call_model, council.run_check)

        def fake_call_model(model, argv, stdin_text, cwd, timeout_s, out_file):
            tag = out_file.name[: -len(f"-{model}.md")]
            self.calls.append((tag, model))
            if model in self.quota:
                return 1, "", "Error: You've hit your usage limit. Try again later."
            if model in self.broken:
                return 1, "", "segmentation fault"
            for (prefix, m), text in self.answers.items():
                if m == model and tag.startswith(prefix):
                    return 0, text, ""
            return 0, f"Answer from {model} for {tag}: a real looking document.", ""

        def fake_run_check(argv, cwd, timeout_s):
            if self.check_hook:
                self.check_hook()
            return self.check_rc, "checked"

        models.call_model = fake_call_model
        council.run_check = fake_run_check
        # Never wait for typed input, even when the suite runs in a real terminal.
        self._stdin = mock.patch.object(sys, "stdin", io.StringIO())
        self._stdin.start()

    def tearDown(self):
        self._stdin.stop()
        models.call_model, council.run_check = self._saved
        self.ctx.__exit__(None, None, None)

    def start(self, task="CU-1", lane="M", repos="hr-leave-module", branch="feat/CU-1"):
        rc, out = run("init", "-t", task, "--title", "Fix OT", "--repos", repos, "--branch", branch, "--lane", lane)
        self.assertEqual(rc, 0, out)
        t = hq.Task(task)
        brief = t.path("00-brief.md")
        brief.write_text(brief.read_text() + "\nProblem: OT rounding is wrong.\n")
        return t

    def to_implemented(self, task="CU-1"):
        """init -> research -> debate -> plan approved -> code changed."""
        self.start(task)
        self.assertEqual(run("research", "-t", task)[0], 0)
        self.assertEqual(run("debate", "-t", task)[0], 0)
        self.assertEqual(run("approve", "-t", task, "--gate", "plan", "--yes")[0], 0)
        (self.repo / "src" / "a.ts").write_text("export const a = 2;\n")


class CouncilFlow(FakeWorld):
    def test_full_flow_with_gates(self):
        rc, _ = run("init", "-t", "CU-1", "--title", "Fix OT", "--repos", "hr-leave-module", "--branch", "feat/CU-1")
        self.assertEqual(rc, 0)
        t = hq.Task("CU-1")
        self.assertEqual(council.next_step(t)[0], "1-intake")
        rc, out = run("research", "-t", "CU-1")
        self.assertEqual(rc, 2)
        self.assertIn("00-brief.md", out)

        brief = t.path("00-brief.md")
        brief.write_text(brief.read_text() + "\nProblem: OT rounding is wrong.\n")
        self.assertEqual(run("research", "-t", "CU-1")[0], 0)
        self.assertEqual(council.next_step(hq.Task("CU-1"))[0], "3-plan")
        self.assertEqual(run("debate", "-t", "CU-1")[0], 0)
        self.assertEqual([c[0] for c in self.calls],
                         ["research", "round1-proposal", "round1-critique", "plan-synthesis"])
        t = hq.Task("CU-1")
        self.assertEqual(council.next_step(t)[0], "3-plan-gate")

        self.assertEqual(run("approve", "-t", "CU-1", "--gate", "plan", "--yes")[0], 0)
        t = hq.Task("CU-1")
        self.assertEqual(t.gate_state("plan"), "APPROVED")
        self.assertEqual(council.next_step(t)[0], "4-implement")

        # A new debate must not overwrite the approved plan.
        self.assertEqual(run("debate", "-t", "CU-1")[0], 0)
        self.assertTrue(t.path("03-plan.new.md").exists())
        self.assertEqual(hq.Task("CU-1").gate_state("plan"), "APPROVED")

        # Implement + verify.
        (self.repo / "src" / "a.ts").write_text("export const a = 2;\n")
        self.assertEqual(run("verify", "-t", "CU-1")[0], 0)
        self.assertIn("Verification run", t.path("04-impl-log.md").read_text())
        self.assertEqual(council.next_step(hq.Task("CU-1"))[0], "5-review")

        # Two reviewers report the same CRITICAL finding: merged into one.
        finding = {"severity": "CRITICAL", "repo": "hr-leave-module", "file": "src/a.ts", "line": 1,
                   "title": "Missing companyId filter", "scenario": "tenant B reads A", "fix": "add filter"}
        for model in ("codex", "agy"):
            self.answers[("review-r1", model)] = review_answer("CHANGES_REQUESTED", [finding])
        rc, out = run("review", "-t", "CU-1", "--author", "claude")
        self.assertEqual(rc, 0, out)
        store = json.loads(t.path("findings.json").read_text())
        self.assertEqual(len(store["findings"]), 1)
        self.assertEqual(store["findings"][0]["reporters"], ["agy", "codex"])
        self.assertEqual(council.next_step(hq.Task("CU-1"))[0], "5-fix")

        rc, out = run("approve", "-t", "CU-1", "--gate", "release", "--yes")
        self.assertEqual(rc, 2)
        self.assertIn("CRITICAL", out)

        # Marking it fixed without changing the code must not open Gate #2.
        self.assertEqual(run("triage", "-t", "CU-1", "--id", "R1-1", "--status", "fixed")[0], 0)
        self.assertEqual(council.next_step(hq.Task("CU-1"))[0], "5-fix")
        rc, out = run("approve", "-t", "CU-1", "--gate", "release", "--yes")
        self.assertEqual(rc, 2)
        self.assertIn("has not changed since it was reported", out)
        # Real fix: change, verify, review again (reviewers now approve).
        (self.repo / "src" / "a.ts").write_text("export const a = 2; // tenant filter\n")
        self.assertEqual(run("verify", "-t", "CU-1")[0], 0)
        for model in ("codex", "agy"):
            self.answers[("review-r2", model)] = review_answer("APPROVED", [])
        self.assertEqual(run("review", "-t", "CU-1", "--author", "claude")[0], 0)
        self.assertEqual(council.next_step(hq.Task("CU-1"))[0], "6-release-gate")
        rc, out = run("approve", "-t", "CU-1", "--gate", "release", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertEqual(hq.Task("CU-1").gate_state("release"), "APPROVED")

        # Committing exactly the approved code keeps the approval (fingerprint is vs the fork point)...
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "fix")
        self.assertEqual(hq.Task("CU-1").gate_state("release"), "APPROVED")
        # ...but any later code change does not.
        (self.repo / "src" / "a.ts").write_text("export const a = 3;\n")
        self.assertEqual(hq.Task("CU-1").gate_state("release"), "STALE")

        # Reopening the CRITICAL invalidates the release approval too.
        (self.repo / "src" / "a.ts").write_text("export const a = 2; // tenant filter\n")
        self.assertEqual(hq.Task("CU-1").gate_state("release"), "APPROVED")
        run("triage", "-t", "CU-1", "--id", "R1-1", "--status", "confirmed")
        self.assertEqual(hq.Task("CU-1").gate_state("release"), "STALE")
        # Revoking the plan revokes the release.
        run("triage", "-t", "CU-1", "--id", "R1-1", "--status", "fixed")
        run("revoke", "-t", "CU-1", "--gate", "plan")
        self.assertEqual(hq.Task("CU-1").gate_state("release"), "PENDING")

        rc, out = run("stats")
        self.assertIn("codex", out)

    def test_dry_run_is_never_evidence(self):
        self.to_implemented()
        self.assertEqual(run("verify", "-t", "CU-1", dry=True)[0], 0)
        self.assertEqual(run("review", "-t", "CU-1", "--author", "claude", dry=True)[0], 0)
        rc, out = run("approve", "-t", "CU-1", "--gate", "release", "--yes")
        self.assertEqual(rc, 2)
        self.assertIn("dry run", out)
        self.assertEqual(council.next_step(hq.Task("CU-1"))[0], "4-implement")

    def test_incomplete_review_blocks_release(self):
        self.to_implemented()
        self.assertEqual(run("verify", "-t", "CU-1")[0], 0)
        self.answers[("review-r1", "codex")] = review_answer("APPROVED", [])
        self.answers[("review-r1", "agy")] = "I looked at it and it seems fine overall, no JSON though."
        rc, out = run("review", "-t", "CU-1", "--author", "claude")
        self.assertEqual(rc, 0, out)
        self.assertIn("1/2", out)
        rc, out = run("approve", "-t", "CU-1", "--gate", "release", "--yes")
        self.assertEqual(rc, 2)
        self.assertIn("review incomplete", out)
        self.assertEqual(council.next_step(hq.Task("CU-1"))[0], "5-review")

    def test_code_change_during_verify_invalidates_it(self):
        self.to_implemented()
        self.check_hook = lambda: (self.repo / "src" / "a.ts").write_text("export const a = 9;\n")
        rc, out = run("verify", "-t", "CU-1")
        self.assertEqual(rc, 1)
        self.assertIn("code changed while", out)

    def test_review_refuses_secret_files(self):
        self.to_implemented()
        (self.repo / ".env.mia").write_text("DB_PASS=hunter2\n")
        rc, out = run("review", "-t", "CU-1", "--author", "claude")
        self.assertEqual(rc, 2)
        self.assertIn("secret", out)
        self.assertFalse(any(c[0].startswith("review") for c in self.calls))

    def test_review_patch_matches_fingerprint_and_withholds_nothing_else(self):
        self.to_implemented()
        (self.repo / "src" / "new file & weird.ts").write_text("export const w = 1;\n")
        self.answers[("review-r1", "codex")] = review_answer("APPROVED", [])
        self.answers[("review-r1", "agy")] = review_answer("APPROVED", [])
        self.assertEqual(run("review", "-t", "CU-1", "--author", "claude")[0], 0)
        t = hq.Task("CU-1")
        patch = t.path("review/round-1/hr-leave-module.patch").read_text()
        self.assertIn("new file & weird.ts", patch)
        self.assertIn("export const a = 2;", patch)
        self.assertEqual(t.meta["review"]["code"]["hr-leave-module"], hq.code_fingerprint(self.repo, "develop"))

    def test_release_requires_every_task_repo(self):
        other = make_repo(self.ws, "time-tracker-api", "feat/CU-1")
        self.start(repos="hr-leave-module,time-tracker-api")
        run("research", "-t", "CU-1")
        run("debate", "-t", "CU-1")
        self.assertEqual(run("approve", "-t", "CU-1", "--gate", "plan", "--yes")[0], 0)
        (self.repo / "src" / "a.ts").write_text("export const a = 2;\n")
        self.assertEqual(run("verify", "-t", "CU-1")[0], 0)
        self.answers[("review-r1", "codex")] = review_answer("APPROVED", [])
        self.answers[("review-r1", "agy")] = review_answer("APPROVED", [])
        self.assertEqual(run("review", "-t", "CU-1", "--author", "claude")[0], 0)
        rc, out = run("approve", "-t", "CU-1", "--gate", "release", "--yes")
        self.assertEqual(rc, 0, out)  # the unchanged repo counts as "empty", not as missing
        t = hq.Task("CU-1")
        self.assertEqual(t.meta["gates"]["release"]["code"]["time-tracker-api"], hq.EMPTY_FINGERPRINT)
        (other / "src" / "a.ts").write_text("export const a = 7;\n")  # later change in the other repo
        self.assertEqual(hq.Task("CU-1").gate_state("release"), "STALE")

    def test_plan_gate_needs_a_real_plan_and_a_human(self):
        self.start()
        rc, out = run("approve", "-t", "CU-1", "--gate", "plan", "--yes")
        self.assertEqual(rc, 2)
        self.assertIn("template", out)
        run("research", "-t", "CU-1")
        run("debate", "-t", "CU-1")
        rc, out = run("approve", "-t", "CU-1", "--gate", "plan")  # no TTY, no --yes
        self.assertEqual(rc, 2)
        self.assertIn("needs a human", out)

    def test_wrong_branch_and_deployment_branch_refused(self):
        self.to_implemented()
        sh(self.repo, "git", "stash", "-q")
        sh(self.repo, "git", "checkout", "-q", "-b", "deployment/dev")
        rc, out = run("verify", "-t", "CU-1")
        self.assertEqual(rc, 2)
        self.assertIn("deployment/dev", out)

    def test_legacy_and_corrupt_meta(self):
        t = hq.Task("OLD-1")
        t.dir.mkdir(parents=True)
        hq.write(t.meta_file, json.dumps({"taskId": "OLD-1", "mode": "hotfix", "repos": ["hr-leave-module"]}))
        self.assertEqual(hq.Task("OLD-1").meta["lane"], "H")
        self.assertEqual(run("status")[0], 0)
        hq.write(t.meta_file, "{not json")
        rc, out = run("next", "-t", "OLD-1")
        self.assertEqual(rc, 2)
        self.assertIn("not valid JSON", out)
        self.assertIn("corrupt", run("status")[1])

    def test_author_cannot_review_self(self):
        self.start("CU-2")
        (self.repo / "src" / "a.ts").write_text("export const a = 5;\n")
        rc, out = run("review", "-t", "CU-2", "--author", "codex", "--reviewers", "codex")
        self.assertEqual(rc, 2)
        self.assertIn("own code", out)

    def test_research_keeps_human_edits(self):
        t = self.start("CU-3")
        run("research", "-t", "CU-3")
        t.path("01-research.md").write_text("my manual notes")
        run("research", "-t", "CU-3")
        self.assertEqual(t.path("01-research.md").read_text(), "my manual notes")
        self.assertTrue(t.path("01-research.new.md").exists())

    def test_lane_s_has_no_synthesis_and_one_reviewer(self):
        t = self.start("CU-4", lane="S")
        self.assertEqual(run("debate", "-t", "CU-4")[0], 0)
        self.assertIn("Critique to address", t.path("03-plan.md").read_text())
        self.assertNotIn("plan-synthesis", [c[0] for c in self.calls])
        (self.repo / "src" / "a.ts").write_text("export const a = 4;\n")
        self.answers[("review-r1", "codex")] = review_answer("APPROVED", [])
        self.assertEqual(run("review", "-t", "CU-4", "--author", "claude")[0], 0)
        self.assertEqual(hq.Task("CU-4").meta["review"]["reviewers"], ["codex"])

    def test_redesign_verdict_triggers_rebuttal(self):
        self.start("CU-5", lane="S")
        self.answers[("round1-critique", "codex")] = "Tenant leak at x.ts:1.\nVERDICT: REDESIGN"
        self.assertEqual(run("debate", "-t", "CU-5")[0], 0)
        self.assertIn("round2-rebuttal", [c[0] for c in self.calls])


class VerifyPlanning(FakeWorld):
    def test_verify_plans_only_relevant_checks(self):
        (self.repo / "README.md").write_text("docs only\n")
        checks = council.plan_checks("hr-leave-module", self.repo, "develop", full=False, slow=False)
        ids = [c[0] for c in checks]
        self.assertIn("typecheck", ids)
        self.assertNotIn("unit-tests", ids)  # no src/*.ts changed
        self.assertNotIn("no-cycle", ids)
        (self.repo / "src" / "b.ts").write_text("export const b = 1;\n")
        checks = dict(council.plan_checks("hr-leave-module", self.repo, "develop", full=False, slow=False))
        self.assertIn("src/b.ts", checks["unit-tests"])
        self.assertNotIn("--write", " ".join(checks.values()))
        self.assertNotIn("--fix", " ".join(checks.values()))

    def test_files_are_separate_argv_items(self):
        name = "src/a & b.ts"
        (self.repo / name).write_text("x\n")
        planned = council.plan_checks_ex("hr-leave-module", self.repo, [name], full=False, slow=False)
        lint = [argv for cid, argv, _ in planned if cid == "lint"][0]
        self.assertIn(name, lint)  # one argument, never shell-interpreted

    def test_no_config_check_mutates_files(self):
        for name, rcfg in hq.load_config()["repos"].items():
            for c in rcfg.get("checks", []):
                for cmd in (c.get("cmd", ""), c.get("full_cmd", "")):
                    self.assertNotRegex(cmd, r"--write|--fix\b|\byarn build\b", f"{name}:{c['id']}")

    def test_baseline_judging(self):
        tsc = "src/old.tsx(3,5): error TS2322: x\nsrc/other.ts(1,1): error TS1: y\n"
        nest = "src/new.ts:10:5 - error TS2304: Cannot find name\n"
        dotnet = f"{self.repo}/HRForte.Api2/A.cs(12,3): error CS1002: ; expected\n"
        windows = "C:\\work\\my repo\\src\\new.ts(4,2): error TS1005: x\n"
        changed = {"src/new.ts", "HRForte.Api2/A.cs"}
        self.assertEqual(council.judge(0, "", self.repo, changed, True)[0], "PASS")
        self.assertEqual(council.judge(2, tsc, self.repo, changed, True)[0], "PRE-EXISTING")
        self.assertEqual(council.judge(2, tsc, self.repo, changed, False)[0], "FAIL")
        self.assertEqual(council.judge(1, nest, self.repo, changed, True)[0], "FAIL")
        self.assertEqual(council.judge(1, dotnet, self.repo, changed, True)[0], "FAIL")
        self.assertEqual(council.judge(1, windows, self.repo, changed, True)[0], "FAIL")
        self.assertEqual(council.judge(1, "boom", self.repo, changed, True)[0], "FAIL")  # unparseable = fail

    def test_dotnet_test_mapping(self):
        repo = make_repo(self.ws, "hrf-back-dnc")
        for d in ("HRForte.Service.Philippines.Tests", "HRForte.Service2.Tests", "HRForte.Tests"):
            (repo / d).mkdir()
            (repo / d / f"{d}.csproj").write_text("<Project/>")
        rcfg = hq.load_config()["repos"]["hrf-back-dnc"]
        cmds = council.dotnet_test_projects(repo, ["HRForte.Service.Philippines/Payroll/X.cs"], rcfg)
        self.assertEqual(cmds, ["dotnet test HRForte.Service.Philippines.Tests/HRForte.Service.Philippines.Tests.csproj"])
        cmds = council.dotnet_test_projects(repo, ["HRForte.Model2/Entities/E.cs"], rcfg)
        self.assertEqual(len(cmds), 2)

    def test_merge_findings_dedup(self):
        a = {"severity": "WARNING", "repo": "r", "file": "f.ts", "line": 10, "title": "N+1 query in loop", "reporters": ["codex"]}
        b = {"severity": "CRITICAL", "repo": "r", "file": "f.ts", "line": 12, "title": "N+1 queries inside loop", "reporters": ["claude"]}
        c = {"severity": "INFO", "repo": "r", "file": "g.ts", "line": 1, "title": "naming", "reporters": ["claude"]}
        merged = council.merge_findings([], [a, b, c], 1)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["severity"], "CRITICAL")
        self.assertEqual(merged[0]["reporters"], ["claude", "codex"])

    def test_merge_findings_across_rounds(self):
        f = lambda title, line=10: {"severity": "CRITICAL", "repo": "r", "file": "f.ts", "line": line,
                                    "title": title, "reporters": ["codex"]}
        r1 = council.merge_findings([], [f("Missing tenant filter"), f("Race on save", 40)], 1, {"r": "fp1"})
        self.assertEqual(r1[0]["code"], "fp1")
        r1[0]["status"], r1[1]["status"] = "false_positive", "fixed"
        r2 = council.merge_findings(r1, [f("Missing tenant filter"), f("Race on save", 41), f("New bug", 90)], 2,
                                    {"r": "fp2"})
        self.assertEqual(len(r2), 3)  # nothing duplicated
        self.assertEqual(r2[0]["status"], "false_positive")  # triaged: stays closed
        self.assertEqual(r2[1]["status"], "open")  # "fixed" but reported again: fix not effective
        self.assertIn("round 2", r2[1]["note"])
        self.assertEqual(r2[2]["id"], "R2-1")

    def test_critical_dismissal_needs_a_reason(self):
        self.to_implemented()
        run("verify", "-t", "CU-1")
        finding = {"severity": "CRITICAL", "repo": "hr-leave-module", "file": "src/a.ts", "line": 1, "title": "x"}
        self.answers[("review-r1", "codex")] = review_answer("CHANGES_REQUESTED", [finding])
        run("review", "-t", "CU-1", "--author", "claude")
        rc, out = run("triage", "-t", "CU-1", "--id", "R1-1", "--status", "wontfix")
        self.assertEqual(rc, 2)
        self.assertIn("--note", out)
        self.assertEqual(run("triage", "-t", "CU-1", "--id", "R1-1", "--status", "false_positive",
                             "--note", "guarded by CompanyGuard at a.ts:3")[0], 0)

    def test_review_prompt_has_brief_previous_findings_and_latest_verify_only(self):
        self.to_implemented()
        run("verify", "-t", "CU-1")
        run("verify", "-t", "CU-1")
        t = hq.Task("CU-1")
        hq.write(t.path("findings.json"), json.dumps({"findings": [
            {"id": "R1-1", "severity": "WARNING", "status": "wontfix", "repo": "hr-leave-module", "file": "src/a.ts",
             "line": 1, "title": "Old naming", "note": "legacy"}]}))
        prompt = council.review_prompt(t, "claude", "codex", {}, {"hr-leave-module": "criteria: api-compat"})
        self.assertIn("Problem: OT rounding is wrong.", prompt)
        self.assertIn("R1-1 [WARNING/wontfix]", prompt)
        self.assertIn("criteria: api-compat", prompt)
        self.assertEqual(prompt.count("### Verification run"), 1)
        self.assertIn("1 other verification run(s) omitted", prompt)
        self.assertIn("AGENTS.md", prompt)

    def test_update_task_and_per_repo_branches(self):
        other = make_repo(self.ws, "hrforte-web-app", "feat/web")
        rc, out = run("init", "-t", "CU-7", "--title", "x", "--repos", "hr-leave-module,hrforte-web-app",
                      "--branch", "hr-leave-module=feat/CU-1,hrforte-web-app=feat/web")
        self.assertEqual(rc, 0, out)
        self.assertEqual(hq.Task("CU-7").meta["branches"], {"hr-leave-module": "feat/CU-1", "hrforte-web-app": "feat/web"})
        self.assertEqual(run("init", "-t", "CU-8", "--repos", "hr-leave-module", "--branch", "nope=feat/x")[0], 2)
        t = hq.Task("CU-7")
        t.meta["gates"] = {"plan": {"files": {}}}
        t.save()
        rc, out = run("update", "-t", "CU-7", "--add-repo", "time-tracker-api", "--lane", "L",
                      "--branch", "time-tracker-api=feat/tt")
        self.assertEqual(rc, 0, out)
        t = hq.Task("CU-7")
        self.assertIn("time-tracker-api", t.repos)
        self.assertEqual(t.meta["lane"], "L")
        self.assertEqual(t.meta["branches"]["time-tracker-api"], "feat/tt")
        self.assertEqual(t.meta["gates"], {})  # the plan did not cover the new repo

    def reviewed(self, task, lane, reviewers):
        """Task at lane `lane`, verified and reviewed APPROVED by `reviewers`."""
        self.start(task, lane=lane)
        if lane != "S":
            self.assertEqual(run("research", "-t", task)[0], 0)
        self.assertEqual(run("debate", "-t", task)[0], 0)
        self.assertEqual(run("approve", "-t", task, "--gate", "plan", "--yes")[0], 0)
        (self.repo / "src" / "a.ts").write_text("export const a = 7;\n")
        self.assertEqual(run("verify", "-t", task)[0], 0)
        for r in reviewers:
            self.answers[("review-r1", r)] = review_answer("APPROVED", [])
        self.assertEqual(run("review", "-t", task, "--author", "claude")[0], 0)

    def test_lane_upgrade_cannot_reuse_a_smaller_review(self):
        self.reviewed("CU-20", "S", ["codex"])
        self.assertEqual(council.next_step(hq.Task("CU-20"))[0], "6-release-gate")
        rc, out = run("update", "-t", "CU-20", "--lane", "L")
        self.assertEqual(rc, 0, out)
        t = hq.Task("CU-20")
        self.assertEqual(t.meta["gates"], {})          # plan gate revoked
        self.assertEqual(council.next_step(t)[0], "2-research")  # lane L needs the research lane S skipped
        self.assertEqual(run("research", "-t", "CU-20")[0], 0)
        self.assertEqual(council.next_step(hq.Task("CU-20"))[0], "3-plan")  # then a new debate at lane L
        self.assertEqual(run("debate", "-t", "CU-20")[0], 0)
        self.assertEqual(run("approve", "-t", "CU-20", "--gate", "plan", "--yes")[0], 0)
        self.assertEqual(council.next_step(hq.Task("CU-20"))[0], "5-review")  # the lane-S review was superseded
        self.assertEqual(run("approve", "-t", "CU-20", "--gate", "release", "--yes")[0], 2)

    def test_next_and_release_gate_always_agree(self):
        self.reviewed("CU-21", "M", ["codex", "agy"])
        t = hq.Task("CU-21")
        t.meta["review"]["verdicts"]["agy"] = "CHANGES_REQUESTED"  # asked for changes without any finding
        t.save()
        stage, msg = council.next_step(hq.Task("CU-21"))
        self.assertNotEqual(stage, "6-release-gate")
        self.assertIn("without", msg)
        self.assertEqual(run("approve", "-t", "CU-21", "--gate", "release", "--yes")[0], 2)

    def test_re_reported_finding_counts_for_this_round(self):
        old = [{"id": "F1", "severity": "WARNING", "status": "open", "repo": "r", "file": "a.ts", "line": 3,
                "title": "OT rounding drops cents", "round": 1, "reporters": ["agy"]}]
        again = [{"severity": "WARNING", "repo": "r", "file": "a.ts", "line": 4, "title": "OT rounding drops cents",
                  "reporters": ["agy"]}]
        merged = council.merge_findings(old, again, 2)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["last_round"], 2)

    def test_sensitive_change_without_tests_needs_evidence(self):
        self.start("CU-22")
        self.assertEqual(run("research", "-t", "CU-22")[0], 0)
        self.assertEqual(run("debate", "-t", "CU-22")[0], 0)
        self.assertEqual(run("approve", "-t", "CU-22", "--gate", "plan", "--yes")[0], 0)
        (self.repo / "src" / "migrations").mkdir(parents=True, exist_ok=True)
        (self.repo / "src" / "migrations" / "1-ot.ts").write_text("export class M {}\n")
        saved = council.run_check
        council.run_check = lambda argv, cwd, timeout_s: (0, "No tests found, exiting with code 0")
        try:
            rc, out = run("verify", "-t", "CU-22")
        finally:
            council.run_check = saved
        self.assertEqual(rc, 0, out)
        self.assertIn("NO-TESTS", out)
        for r in ("codex", "agy"):
            self.answers[("review-r1", r)] = review_answer("APPROVED", [])
        self.assertEqual(run("review", "-t", "CU-22", "--author", "claude")[0], 0)
        stage, msg = council.next_step(hq.Task("CU-22"))
        self.assertEqual(stage, "5-fix")
        self.assertIn("sensitive change", msg)
        log = hq.Task("CU-22").path("04-impl-log.md")
        template = "- Migration up/down on local PG + MSSQL: _(PASS | commands | exit codes)_"
        for weak in ("TODO", "pending", "not tested", "FAIL | revert broke", "PASS"):
            log.write_text(hq.read(log).replace(template, f"- Migration up/down on local PG + MSSQL: {weak}"))
            self.assertEqual(council.next_step(hq.Task("CU-22"))[0], "5-fix", weak)
            log.write_text(hq.read(log).replace(f"- Migration up/down on local PG + MSSQL: {weak}", template))
        log.write_text(hq.read(log).replace(template,
            "- Migration up/down on local PG + MSSQL: PASS | yarn migration:run then revert | both exit 0"))
        self.assertEqual(council.next_step(hq.Task("CU-22"))[0], "6-release-gate")

    def test_missing_acceptance_criterion_blocks_release(self):
        self.start("CU-23")
        self.assertEqual(run("research", "-t", "CU-23")[0], 0)
        self.assertEqual(run("debate", "-t", "CU-23")[0], 0)
        self.assertEqual(run("approve", "-t", "CU-23", "--gate", "plan", "--yes")[0], 0)
        (self.repo / "src" / "a.ts").write_text("export const a = 9;\n")
        self.assertEqual(run("verify", "-t", "CU-23")[0], 0)
        ans = "```json\n" + json.dumps({"verdict": "APPROVED", "findings": [], "ac_coverage": [
            {"ac": "AC1", "status": "covered", "evidence": "a.spec.ts"},
            {"ac": "AC2", "status": "missing", "evidence": "overnight shift not handled"}]}) + "\n```"
        self.answers[("review-r1", "codex")] = ans
        self.answers[("review-r1", "agy")] = review_answer("APPROVED", [])
        self.assertEqual(run("review", "-t", "CU-23", "--author", "claude")[0], 0)
        self.assertIn("AC2", hq.Task("CU-23").path("05-review.md").read_text())
        stage, msg = council.next_step(hq.Task("CU-23"))
        self.assertEqual(stage, "5-fix")
        self.assertIn("AC2", msg)

    def test_every_lane_upgrade_needs_a_new_review(self):
        for i, (old, new) in enumerate([("M", "L"), ("S", "M"), ("H", "L")]):
            tid = f"CU-3{i}"
            self.reviewed(tid, old, ["codex"] if old == "S" else ["codex", "agy"])
            self.assertEqual(council.next_step(hq.Task(tid))[0], "6-release-gate")
            self.assertEqual(run("update", "-t", tid, "--lane", new)[0], 0)
            t = hq.Task(tid)
            self.assertNotIn("review", t.meta)
            self.assertIn("review_superseded", t.meta)
            if t.is_template("01-research.md"):
                self.assertEqual(run("research", "-t", tid)[0], 0)
            self.assertEqual(run("debate", "-t", tid)[0], 0)
            self.assertEqual(run("approve", "-t", tid, "--gate", "plan", "--yes")[0], 0)
            self.assertEqual(council.next_step(hq.Task(tid))[0], "5-review", f"{old}->{new}")
            self.assertEqual(run("approve", "-t", tid, "--gate", "release", "--yes")[0], 2)

    def test_brief_change_after_review_needs_a_new_review(self):
        self.reviewed("CU-35", "M", ["codex", "agy"])
        t = hq.Task("CU-35")
        t.path("00-brief.md").write_text(hq.read(t.path("00-brief.md")) + "\nAlso weekends.\n")
        self.assertEqual(run("approve", "-t", "CU-35", "--gate", "plan", "--yes")[0], 0)  # plan re-approved
        self.assertEqual(council.next_step(hq.Task("CU-35"))[0], "5-review")

    def test_failed_verify_after_release_approval_withdraws_it(self):
        self.reviewed("CU-36", "M", ["codex", "agy"])
        self.assertEqual(run("approve", "-t", "CU-36", "--gate", "release", "--yes")[0], 0)
        self.assertEqual(hq.Task("CU-36").gate_state("release"), "APPROVED")
        self.assertEqual(run("verify", "-t", "CU-36", dry=True)[0], 0)  # a dry run never replaces evidence
        self.assertEqual(hq.Task("CU-36").gate_state("release"), "APPROVED")
        self.check_rc = 1
        self.assertEqual(run("verify", "-t", "CU-36")[0], 1)  # same code, now failing
        self.assertEqual(hq.Task("CU-36").gate_state("release"), "STALE")  # the guard refuses to ship
        self.assertEqual(council.next_step(hq.Task("CU-36"))[0], "4-verify-failed")
        self.check_rc = 0
        self.assertEqual(run("verify", "-t", "CU-36")[0], 0)
        self.assertEqual(hq.Task("CU-36").gate_state("release"), "APPROVED")

    def test_reviews_must_cover_every_acceptance_criterion(self):
        self.start("CU-37")
        brief = hq.Task("CU-37").path("00-brief.md")
        brief.write_text(hq.read(brief).replace("- [ ] AC1:", "- [ ] AC1: weekday OT is 1.5x")
                         .replace("- [ ] AC2:", "- [ ] AC2: overnight shift splits at midnight"))
        self.assertEqual(council.acceptance_criteria(hq.Task("CU-37")), ["AC1", "AC2"])
        self.assertEqual(run("research", "-t", "CU-37")[0], 0)
        self.assertEqual(run("debate", "-t", "CU-37")[0], 0)
        self.assertEqual(run("approve", "-t", "CU-37", "--gate", "plan", "--yes")[0], 0)
        (self.repo / "src" / "a.ts").write_text("export const a = 11;\n")
        self.assertEqual(run("verify", "-t", "CU-37")[0], 0)
        full = "```json\n" + json.dumps({"verdict": "APPROVED", "findings": [], "ac_coverage": [
            {"ac": "AC-1", "status": "covered", "evidence": "ot.spec.ts"},
            {"ac": "ac2", "status": "covered", "evidence": "shift.spec.ts"}]}) + "\n```"
        self.answers[("review-r1", "codex")] = full
        self.answers[("review-r1", "agy")] = "```json\n" + json.dumps({"verdict": "APPROVED", "findings": [],
            "ac_coverage": [{"ac": "AC1", "status": "covered"}, {"ac": "AC2", "status": "probably"}]}) + "\n```"
        rc, out = run("review", "-t", "CU-37", "--author", "claude")
        self.assertIn("1/2", out)
        rv = hq.Task("CU-37").meta["review"]
        self.assertIn("INCOMPLETE", rv["verdicts"]["agy"])
        self.assertIn("AC1, AC2", council.review_prompt(hq.Task("CU-37"), "claude", "codex", {}))
        self.assertEqual(council.next_step(hq.Task("CU-37"))[0], "5-review")

    def test_evidence_and_missing_tests_are_judged_per_repo(self):
        t = hq.Task("CU-38")
        t.meta = {"taskId": "CU-38", "repos": ["hr-leave-module", "hrforte-web-app"], "lane": "M"}
        vf = {"no_tests": ["hrforte-web-app:unit-tests"], "sensitive": ["hr-leave-module/src/migrations/1.ts"],
              "ui": [], "simulated": False}
        t.meta["verify"] = vf
        self.assertFalse([p for p in council.release_problems(t, {}) if "sensitive" in p])  # its tests ran
        vf["no_tests"].append("hr-leave-module:unit-tests")
        self.assertTrue([p for p in council.release_problems(t, {}) if "hr-leave-module: sensitive" in p])
        t.path("04-impl-log.md").parent.mkdir(parents=True, exist_ok=True)
        t.path("04-impl-log.md").write_text("## Manual Evidence\n- Migration (hrforte-web-app): PASS | ran it | exit 0\n")
        self.assertTrue([p for p in council.release_problems(t, {}) if "hr-leave-module: sensitive" in p])
        t.path("04-impl-log.md").write_text("## Manual Evidence\n- Migration (hr-leave-module): PASS | ran it | exit 0\n")
        self.assertFalse([p for p in council.release_problems(t, {}) if "sensitive" in p])

    def test_no_tests_detection_needs_a_real_zero(self):
        for out, hit in [("No tests found, exiting with code 0", True), ("0 tests ran", True), ("Total tests: 0", True),
                         ("No test is available in x.dll", True), ("10 tests passed", False), ("100 tests ran", False),
                         ("Tests: 10 passed, 10 total", False), ("Total tests: 10", False), ("1.0 tests ran", False)]:
            self.assertEqual(bool(council.NO_TESTS_RAN.search(out)), hit, out)

    def test_skill_router_understands_acronyms_and_vietnamese(self):
        skills = {"time-tracking-utc-gps": "UTC storage and GPS check-in rules for attendance.",
                  "payroll-statutory-math": "Payroll, OT and statutory rounding rules.",
                  "est-rbac-ownership": "RBAC and ownership checks.", "pdf-reporting": "PDF reports for attendance."}
        self.assertEqual(council.route_skills(skills, "GPS")[0], "time-tracking-utc-gps")
        self.assertEqual(council.route_skills(skills, "UTC")[0], "time-tracking-utc-gps")
        self.assertEqual(council.route_skills(skills, "Sửa lỗi GPS khi chấm công")[0], "time-tracking-utc-gps")
        self.assertEqual(council.route_skills(skills, "Sửa làm tròn tăng ca trong bảng lương"), ["payroll-statutory-math"])
        self.assertEqual(council.route_skills(skills, "Phân quyền")[0], "est-rbac-ownership")
        self.assertEqual(council.route_skills(skills, "fix the bug"), [])

    def test_reapproving_the_plan_does_not_revive_an_old_release_approval(self):
        self.reviewed("CU-40", "M", ["codex", "agy"])
        self.assertEqual(run("approve", "-t", "CU-40", "--gate", "release", "--yes")[0], 0)
        t = hq.Task("CU-40")
        t.path("00-brief.md").write_text(hq.read(t.path("00-brief.md")) + "\nNew business rule.\n")
        self.assertEqual(run("approve", "-t", "CU-40", "--gate", "plan", "--yes")[0], 0)
        t = hq.Task("CU-40")
        self.assertEqual(t.gate_state("plan"), "APPROVED")
        self.assertEqual(t.gate_state("release"), "STALE")  # the guard agrees with `council next`
        self.assertEqual(council.next_step(t)[0], "5-review")

    def test_missing_evidence_after_release_approval_withdraws_it(self):
        self.reviewed("CU-41", "M", ["codex", "agy"])
        self.assertEqual(run("approve", "-t", "CU-41", "--gate", "release", "--yes")[0], 0)
        t = hq.Task("CU-41")
        t.meta["verify"].update({"no_tests": ["hr-leave-module:unit-tests"],
                                 "sensitive": ["hr-leave-module/src/migrations/1.ts"], "at": "later"})
        t.save()
        self.assertEqual(hq.Task("CU-41").gate_state("release"), "STALE")
        log = t.path("04-impl-log.md")
        log.write_text(hq.read(log) + "\n## Manual Evidence\n- Migration: PASS | migration:run + revert | exit 0\n")
        self.assertEqual(hq.Task("CU-41").gate_state("release"), "APPROVED")

    def test_manual_evidence_needs_three_real_fields(self):
        t = hq.Task("CU-42")
        t.meta = {"taskId": "CU-42", "repos": ["hr-leave-module", "hrforte-web-app"], "lane": "M"}
        t.path("04-impl-log.md").parent.mkdir(parents=True, exist_ok=True)
        lines = ["- Browser QA (hrforte-web-app): PASS | TODO | not tested",
                 "- Browser QA (hrforte-web-app): PASS | /attendance as employee",
                 "- Browser QA (hrforte-web-app): PASS | ... | n/a",
                 "- Migration (hr-leave-module): FAIL | ran it | exit 1",
                 "- Browser QA (hrforte-web-app): PASS | /attendance as employee | 0 console errors",
                 "- Migration (hr-leave-module): PASS | migration:run then revert | both exit 0"]
        t.path("04-impl-log.md").write_text("## Manual Evidence\n" + "\n".join(lines) + "\n")
        self.assertEqual([x for _, x in t.manual_evidence()], lines[4:])
        t.meta["verify"] = {"ui": ["hrforte-web-app"], "no_tests": ["hrforte-web-app:unit-tests"],
                            "sensitive": ["hrforte-web-app/src/auth/x.ts"],
                            "code": {"hr-leave-module": "a", "hrforte-web-app": "b"}}
        self.assertEqual(len(t.evidence_problems()), 1)  # web-app UI ok, but its sensitive change has no evidence

    def test_review_rounds_and_finding_ids_are_never_reused(self):
        self.reviewed("CU-43", "M", ["codex", "agy"])
        t = hq.Task("CU-43")
        t.meta["review"]["round"] = 2
        t.save()
        hq.write(t.path("findings.json"), json.dumps({"findings": [
            {"id": "R2-1", "severity": "WARNING", "status": "open", "repo": "hr-leave-module", "file": "src/a.ts",
             "line": 1, "title": "old one", "round": 2, "reporters": ["codex"]}]}))
        self.assertEqual(run("update", "-t", "CU-43", "--lane", "L")[0], 0)
        self.assertEqual(run("debate", "-t", "CU-43")[0], 0)
        self.assertEqual(run("approve", "-t", "CU-43", "--gate", "plan", "--yes")[0], 0)
        f = {"severity": "WARNING", "repo": "hr-leave-module", "file": "src/b.ts", "line": 9, "title": "new one"}
        self.answers[("review-r3", "codex")] = review_answer("CHANGES_REQUESTED", [f])
        self.answers[("review-r3", "agy")] = review_answer("APPROVED", [])
        rc, out = run("review", "-t", "CU-43", "--author", "claude")
        self.assertIn("Round 3", out)
        ids = [x["id"] for x in hq.Task("CU-43").findings()]
        self.assertEqual(sorted(ids), ["R2-1", "R3-1"])
        self.assertEqual(run("triage", "-t", "CU-43", "--id", "R3-1", "--status", "fixed")[0], 0)
        self.assertEqual({x["id"]: x["status"] for x in hq.Task("CU-43").findings()}, {"R2-1": "open", "R3-1": "fixed"})

    def test_dry_run_review_keeps_the_real_review(self):
        self.reviewed("CU-44", "M", ["codex", "agy"])
        before = hq.Task("CU-44").meta["review"]
        report = hq.read(hq.Task("CU-44").path("05-review.md"))
        self.assertEqual(run("review", "-t", "CU-44", "--author", "claude", dry=True)[0], 0)
        t = hq.Task("CU-44")
        self.assertEqual(t.meta["review"], before)
        self.assertEqual(hq.read(t.path("05-review.md")), report)

    def test_a_later_round_raises_the_severity(self):
        base = {"repo": "r", "file": "a.ts", "line": 3, "title": "OT rounding drops cents"}
        for status, reopened in (("open", "open"), ("wontfix", "open"), ("fixed", "open")):
            old = [dict(base, id="R1-1", severity="INFO", status=status, round=1, reporters=["agy"])]
            m = council.merge_findings(old, [dict(base, severity="CRITICAL", reporters=["codex"])], 2)
            self.assertEqual((m[0]["severity"], m[0]["status"]), ("CRITICAL", reopened), status)
        old = [dict(base, id="R1-1", severity="CRITICAL", status="open", round=1, reporters=["agy"])]
        self.assertEqual(council.merge_findings(old, [dict(base, severity="INFO", reporters=["c"])], 2)[0]["severity"],
                         "CRITICAL")

    def test_reviewers_see_the_latest_real_verify(self):
        log = ("# 04\n\n### Verification run A (`council verify`) - FAILED\n|real|\n"
               "\n### Verification run B (`council verify --dry-run`) - PASSED\n|dry|\n")
        out = council.latest_impl_log(log)
        self.assertIn("|real|", out)
        self.assertNotIn("|dry|", out)

    def test_newest_manual_result_wins(self):
        self.reviewed("CU-50", "M", ["codex", "agy"])
        t = hq.Task("CU-50")
        t.meta["verify"]["ui"] = ["hr-leave-module"]
        t.save()
        log = t.path("04-impl-log.md")
        ok = "- Browser QA (hr-leave-module): PASS | open attendance | zero console errors\n"
        log.write_text(hq.read(log) + "\n## Manual Evidence\n" + ok)
        self.assertEqual(run("approve", "-t", "CU-50", "--gate", "release", "--yes")[0], 0)
        log.write_text(hq.read(log) + "\n## Manual Evidence\n- Browser QA (hr-leave-module): FAIL | open attendance | page crashed\n")
        t = hq.Task("CU-50")
        self.assertEqual(t.gate_state("release"), "STALE")
        self.assertIn("failed", council.next_step(t)[1])
        log.write_text(hq.read(log) + "\n## Manual Evidence\n" + ok)  # fixed and re-tested
        self.assertEqual(hq.Task("CU-50").gate_state("release"), "APPROVED")
        log.write_text(hq.read(log) + "\n## Manual Evidence\n- Browser QA (hr-leave-module): pending | re-test |\n")
        self.assertEqual(hq.Task("CU-50").gate_state("release"), "STALE")  # newest is not a PASS any more

    def test_partial_reverify_after_release_approval_withdraws_it(self):
        other = make_repo(self.ws, "hrforte-web-app", "feat/CU-1")
        rc, out = run("init", "-t", "CU-51", "--title", "x", "--repos", "hr-leave-module,hrforte-web-app",
                      "--branch", "feat/CU-1")
        self.assertEqual(rc, 0, out)
        brief = hq.Task("CU-51").path("00-brief.md")
        brief.write_text(hq.read(brief) + "\nProblem: x\n")
        for cmd in (["research"], ["debate"], ["approve", "--gate", "plan", "--yes"]):
            self.assertEqual(run(cmd[0], "-t", "CU-51", *cmd[1:])[0], 0)
        (self.repo / "src" / "a.ts").write_text("export const a = 12;\n")
        (other / "src" / "a.ts").write_text("export const a = 12;\n")
        self.assertEqual(run("verify", "-t", "CU-51")[0], 0)
        for r in ("codex", "agy"):
            self.answers[("review-r1", r)] = review_answer("APPROVED", [])
        self.assertEqual(run("review", "-t", "CU-51", "--author", "claude")[0], 0)
        self.assertEqual(run("approve", "-t", "CU-51", "--gate", "release", "--yes")[0], 0)
        self.assertEqual(run("verify", "-t", "CU-51", "--repos", "hr-leave-module")[0], 0)
        t = hq.Task("CU-51")
        self.assertEqual(t.gate_state("release"), "STALE")
        self.assertNotEqual(council.next_step(t)[0], "7-release")

    def test_raised_critical_is_judged_on_the_code_where_it_was_raised(self):
        base = {"repo": "r", "file": "a.ts", "line": 3, "title": "OT rounding drops cents"}
        old = [dict(base, id="R1-1", severity="INFO", status="wontfix", round=1, code="v1", reporters=["agy"])]
        m = council.merge_findings(old, [dict(base, severity="CRITICAL", reporters=["codex"])], 2, {"r": "v2"})
        self.assertEqual((m[0]["code"], m[0]["raised_round"], m[0]["id"]), ("v2", 2, "R1-1"))

    def test_ctrl_c_is_a_clean_stop(self):
        self.start("CU-91")
        saved = models.call_model

        def interrupted(*a, **k):
            raise KeyboardInterrupt
        models.call_model = interrupted
        try:
            rc, out = run("research", "-t", "CU-91")
        finally:
            models.call_model = saved
        self.assertEqual(rc, 130)
        self.assertIn("run the same command again", out)
        self.assertFalse((hq.Task("CU-91").dir / ".lock").exists())

    def test_editing_the_brief_after_plan_approval_makes_it_stale(self):
        self.to_implemented("CU-24")
        t = hq.Task("CU-24")
        self.assertEqual(t.gate_state("plan"), "APPROVED")
        t.path("00-brief.md").write_text(t.path("00-brief.md").read_text() + "\nAC3: also weekends.\n")
        self.assertEqual(hq.Task("CU-24").gate_state("plan"), "STALE")

    def test_skill_router_sees_all_installed_skills(self):
        skills = {f"skill-{i:02d}": "generic helper" for i in range(40)}
        skills["verify"] = "Run the repo's verification before claiming a change is done. Use when finishing work."
        skills["payroll-statutory-math"] = "Payroll, OT and statutory rounding rules. Use when touching payroll or OT."
        picked = council.route_skills(skills, "Fix OT rounding in payroll export, then verify")
        self.assertEqual(picked[:2], ["payroll-statutory-math", "verify"])
        sk = self.repo / ".agents" / "skills" / "zz-late" / "SKILL.md"
        sk.parent.mkdir(parents=True)
        sk.write_text("---\nname: zz-late\ndescription: OT rounding helper. Use when OT is wrong.\n---\n")
        t = self.start("CU-25")
        block = council.access_block(t)
        self.assertIn("most relevant skill `zz-late`", block)

    def test_concurrent_commands_cannot_lose_updates(self):
        t = self.start("CU-26")
        a, b = hq.Task("CU-26"), hq.Task("CU-26")
        a.meta["lane"] = "L"
        a.save()
        b.meta["title"] = "other"
        with self.assertRaises(hq.TaskBusy):
            b.save()  # would silently drop a's lane change
        self.assertEqual(hq.Task("CU-26").meta["lane"], "L")
        with hq.Task("CU-26").lock("review"):
            rc, out = run("update", "-t", "CU-26", "--lane", "M")
            self.assertEqual(rc, 2)
            self.assertIn("already running", out)
            self.assertEqual(run("next", "-t", "CU-26")[0], 0)  # read-only commands are never blocked
        self.assertEqual(run("update", "-t", "CU-26", "--lane", "M")[0], 0)
        self.assertFalse((t.dir / ".lock").exists())

    def test_risk_command(self):
        (self.repo / "src" / "b.ts").write_text("export const b = 1;\n")
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-qm", "b")
        self.assertEqual(run("risk", "--repo", "hr-leave-module")[0], 0)
        (self.repo / "package.json").write_text("{}\n")
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-qm", "dep")
        rc, out = run("risk", "--repo", "hr-leave-module")
        self.assertEqual(rc, 3)
        self.assertIn("package.json", out)

    def test_verify_compares_errors_with_the_fork_point(self):
        """A changed signature that breaks an untouched caller must FAIL, old errors must not."""
        cfg = hq.load_config()
        cfg["repos"]["hr-leave-module"]["checks"] = [{"id": "typecheck", "cmd": "tsc", "baseline": True}]
        old = "src/legacy.ts(1,1): error TS2322: old problem\n"
        outputs = {"base": old, "work": old}

        def fake(argv, cwd, timeout_s):
            text = outputs["base" if "baselines" in str(cwd) else "work"]
            return (2 if text else 0), text

        self.to_implemented()
        with mock.patch.object(hq, "load_config", return_value=cfg), mock.patch.object(council, "run_check", fake):
            rc, out = run("verify", "-t", "CU-1")
            self.assertEqual(rc, 0, out)
            self.assertIn("PRE-EXISTING", out)
            outputs["work"] = old + "src/caller.ts(9,3): error TS2554: Expected 2 arguments, but got 1.\n"
            rc, out = run("verify", "-t", "CU-1")
            self.assertEqual(rc, 1, out)
            self.assertIn("src/caller.ts", out)
        self.assertEqual(len(list((hq.tasks_root() / "_state" / "baselines").glob("*.json"))), 1)  # cached

    def test_baseline_judging_with_fork_point_errors(self):
        base = {"src/old.ts|TS2322: x"}
        same = "src/old.ts(9,1): error TS2322: x\n"  # moved line: still the same error
        new = same + "src/caller.ts(2,2): error TS2554: Expected 2 arguments\n"
        self.assertEqual(council.judge(2, same, self.repo, {"src/a.ts"}, True, base)[0], "PRE-EXISTING")
        self.assertEqual(council.judge(2, new, self.repo, {"src/a.ts"}, True, base)[0], "FAIL")


if __name__ == "__main__":
    unittest.main()
