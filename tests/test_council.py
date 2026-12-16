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
        self.assertIn("1 older verification run(s) omitted", prompt)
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
