"""Model routing (quota fallback, independence), request intake, metrics and guard installation."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import TempWorkspace, make_repo
from test_council import FakeWorld, review_answer, run

import council  # noqa: E402
import guard  # noqa: E402
import hqlib as hq  # noqa: E402
import install_guards  # noqa: E402
import metrics  # noqa: E402
import models  # noqa: E402


class QuotaFallback(FakeWorld):
    def test_architect_out_of_quota_falls_back_and_cools_down(self):
        self.start(lane="S")
        self.quota.add("claude")
        rc, out = run("debate", "-t", "CU-1")
        self.assertEqual(rc, 0, out)
        t = hq.Task("CU-1")
        debate = t.path("02-debate.md").read_text()
        self.assertIn("Architect proposal (agy-claude)", debate)
        self.assertIn("claude: out of quota", debate)
        self.assertIn("claude", models.cooldowns())
        # Next call skips claude without even trying it.
        self.calls.clear()
        run("debate", "-t", "CU-1")
        self.assertNotIn(("round1-proposal", "claude"), self.calls)
        # `council models --reset` puts it back.
        run("models", "--reset")
        self.assertEqual(models.cooldowns(), {})

    def test_critic_is_never_the_architect(self):
        self.start(lane="S")
        self.quota.update({"claude", "agy-claude"})  # architect falls to codex
        self.assertEqual(run("debate", "-t", "CU-1")[0], 0)
        debate = hq.Task("CU-1").path("02-debate.md").read_text()
        self.assertIn("Architect proposal (codex)", debate)
        self.assertIn("Adversarial critique (agy)", debate)

    def test_all_models_out_gives_clear_error(self):
        self.start(lane="S")
        self.quota.update({"claude", "agy-claude", "codex", "agy"})
        rc, out = run("debate", "-t", "CU-1")
        self.assertEqual(rc, 2)
        self.assertIn("No model could do 'architect'", out)
        self.assertIn("prompts", out)

    def test_other_errors_fall_through_without_cooldown(self):
        self.start(lane="S")
        self.broken.add("claude")
        self.assertEqual(run("debate", "-t", "CU-1")[0], 0)
        self.assertNotIn("claude", models.cooldowns())

    def test_reviewers_replace_quota_and_prefer_other_family(self):
        self.to_implemented()
        self.quota.add("codex")
        self.answers[("review-r1", "agy")] = review_answer("APPROVED", [])
        self.answers[("review-r1", "agy-claude")] = review_answer("APPROVED", [])
        rc, out = run("review", "-t", "CU-1", "--author", "claude")
        self.assertEqual(rc, 0, out)
        rv = hq.Task("CU-1").meta["review"]
        self.assertEqual(rv["parsed"], 2)
        self.assertNotIn("claude", rv["verdicts"])  # never the author's CLI
        self.assertTrue(any("same family" in n for n in rv["notes"]))

    def test_agy_runs_read_only_with_handoff_denies(self):
        t = self.start(lane="S")
        pf = t.path("prompts/x.md")
        hq.write(pf, "hi")
        argv, _, _ = models.model_cmd("agy-claude", pf, t.path("raw/x.md"), t.dir, [self.repo])
        self.assertEqual(argv[argv.index("--mode") + 1], "plan")
        st = json.loads(argv[argv.index("--settings") + 1])
        self.assertIn("command(git push)", st["permissions"]["deny"])
        self.assertIn("command(rg)", st["permissions"]["allow"])
        self.assertFalse(any(a.startswith("command(git commit") for a in st["permissions"]["allow"]))
        self.assertEqual(argv[argv.index("--model") + 1], "claude-opus-5-5-high")
        argv, _, _ = models.model_cmd("codex", pf, t.path("raw/x.md"), t.dir, [self.repo])
        self.assertEqual(argv[argv.index("-s") + 1], "read-only")

    def test_rate_limit_cools_down_briefly_and_answers_about_quota_are_not_errors(self):
        self.assertEqual(models.quota_kind("Error: 529 overloaded_error"), "transient")
        self.assertEqual(models.quota_kind("You've hit your usage limit"), "quota")
        self.assertIsNone(models.quota_kind("exit 1: segmentation fault"))

    def test_plan_limits_are_quota_and_cool_down_until_the_reset(self):
        import datetime as dt
        msg = "You've hit your 5-hour limit · resets 8pm (Asia/Saigon)"
        self.assertEqual(models.quota_kind(msg), "quota")
        self.assertEqual(models.quota_kind("Weekly limit reached"), "quota")
        at = dt.datetime(2026, 12, 16, 19, 50)
        self.assertEqual(models.reset_minutes(msg, at), 11)
        self.assertEqual(models.reset_minutes("resets 8:30 AM", at), 761)
        self.assertEqual(models.reset_minutes("resets at 20:00", at), 11)
        self.assertIsNone(models.reset_minutes("no reset info", at))
        self.quota.discard("claude")
        saved = models.call_model

        def limited(model, argv, stdin_text, cwd, timeout_s, out_file):
            if model == "claude":
                return 1, msg, f"--- stdout ---\n{msg}\n--- stderr ---\n"
            return saved(model, argv, stdin_text, cwd, timeout_s, out_file)
        models.call_model = limited
        try:
            self.start("CU-90")
            used, _, notes = models.run_role("architect", "p", hq.Task("CU-90"), "t", 60)
        finally:
            models.call_model = saved
        self.assertNotEqual(used, "claude")
        self.assertIn("claude", models.cooldowns())

    def test_model_label_names_the_real_model(self):
        self.assertEqual(models.model_label("agy-claude"), "claude-opus-5-5-high")
        self.assertEqual(models.model_label("agy"), models.AGY_DEFAULT)
        with mock.patch.dict(os.environ, {"ANTHROPIC_MODEL": "claude-test", "CODEX_HOME": str(self.ws)}):
            (self.ws / "config.toml").write_text('model = "gpt-test"\nmodel_reasoning_effort = "high"\n')
            self.assertTrue(models.model_label("claude").startswith("claude-test"))
            self.assertEqual(models.model_label("codex"), "gpt-test (high)")
        self.start("CU-92")
        models.invoke("agy-claude", "p", hq.Task("CU-92"), "probe", 60)
        rows = [json.loads(x) for x in hq.read(hq.tasks_root() / "_metrics" / "model-runs.jsonl").splitlines()]
        self.assertEqual(rows[-1]["model"], "claude-opus-5-5-high")
        rc, out = run("models", "-t", "CU-92")
        self.assertIn("claude-opus-5-5-high", out)

    def test_agy_may_run_read_only_git_dash_c_on_task_repos_only(self):
        (self.ws / "p.md").write_text("x")
        argv, _, _ = models.model_cmd("agy", self.ws / "p.md", self.ws / "o.md", self.ws / "task", [self.repo])
        allow = json.loads(argv[argv.index("--settings") + 1])["permissions"]["allow"]
        self.assertIn(f"command(git -C {self.repo} status)", allow)
        self.assertIn(f"command(git -C {self.repo} branch --show-current)", allow)
        self.assertNotIn(f"command(git -C {self.repo} branch)", allow)
        self.assertFalse([a for a in allow if "-C" in a and any(w in a for w in ("push", "commit", "checkout", "branch)"))])
        deny = json.loads(argv[argv.index("--settings") + 1])["permissions"]["deny"]
        self.assertIn("command(git push)", deny)
        self.start(lane="S")
        saved = models.call_model
        models.call_model = lambda *a, **k: (1, "", "HTTP 429 Too Many Requests")
        try:
            with self.assertRaises(models.QuotaError) as cm:
                models.invoke("codex", "hi", hq.Task("CU-1"), "x", 10)
        finally:
            models.call_model = saved
        self.assertEqual(cm.exception.minutes, 5)

    def test_legacy_flat_model_config(self):
        cfg = hq.load_config()
        cfg["models"] = {"architect": "codex", "critic": "claude", "lead": "agy"}
        with mock.patch.object(hq, "load_config", return_value=cfg):
            st = models.settings()
        self.assertEqual(st["roles"]["architect"][0], "codex")
        self.assertIn("claude", st["roles"]["architect"])  # defaults kept as fallbacks
        self.assertEqual(st["roles"]["critic"][0], "claude")


class Intake(FakeWorld):
    def test_request_becomes_draft_brief_that_a_human_confirms(self):
        rc, out = run("init", "--repos", "hr-leave-module",
                      "--request", "Sửa làm tròn OT cho Philippines\nAC: 7.5h -> 7.5h, không làm tròn lên 8h")
        self.assertEqual(rc, 0, out)
        tid = next(t.id for t in hq.all_tasks())
        self.assertRegex(tid, r"^REQ-\d{8}-sua-lam-tron-ot-cho-philippines$")
        t = hq.Task(tid)
        self.assertEqual(t.meta["title"], "Sửa làm tròn OT cho Philippines")
        self.assertIn("không làm tròn", t.path("00-request.md").read_text())
        self.assertIn(("intake", "agy"), self.calls)
        self.assertTrue(t.path("00-brief.md").read_text().startswith("> **DRAFT**"))
        self.assertEqual(council.next_step(t)[0], "1-brief-confirm")
        rc, out = run("research", "-t", tid)
        self.assertEqual(rc, 2)
        self.assertIn("confirm-brief", out)
        self.assertEqual(run("confirm-brief", "-t", tid)[0], 2)  # needs a human (no TTY, no --yes)
        self.assertEqual(run("confirm-brief", "-t", tid, "--yes")[0], 0)
        t = hq.Task(tid)
        self.assertFalse(t.path("00-brief.md").read_text().startswith("> **DRAFT**"))
        self.assertEqual(council.next_step(t)[0], "2-research")

    def test_no_model_keeps_raw_request(self):
        self.quota.update({"claude", "agy-claude", "codex", "agy"})
        rc, out = run("init", "-t", "REQ-1", "--repos", "hr-leave-module", "--request", "Thêm cột Overtime vào report")
        self.assertEqual(rc, 0, out)
        brief = hq.Task("REQ-1").path("00-brief.md").read_text()
        self.assertIn("Thêm cột Overtime vào report", brief)
        self.assertEqual(hq.Task("REQ-1").meta["brief"]["status"], "draft")

    def test_clickup_needs_a_token(self):
        with mock.patch.dict(os.environ, {"CLICKUP_API_TOKEN": ""}):
            rc, out = run("init", "--repos", "hr-leave-module", "--clickup", "CU-86abc123")
        self.assertEqual(rc, 2)
        self.assertIn("CLICKUP_API_TOKEN", out)

    def test_clickup_task_is_read(self):
        payload = {"id": "86abc123", "name": "OT rounding PH", "url": "https://app.clickup.com/t/86abc123",
                   "status": {"status": "to do"}, "markdown_description": "Round OT to 15 minutes, not 1 hour."}

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with mock.patch.dict(os.environ, {"CLICKUP_API_TOKEN": "pk_test"}), \
                mock.patch("urllib.request.urlopen", return_value=Resp(json.dumps(payload).encode())) as op:
            rc, out = run("init", "--repos", "hr-leave-module", "--clickup", "https://app.clickup.com/t/86abc123")
        self.assertEqual(rc, 0, out)
        self.assertIn("/task/86abc123", op.call_args[0][0].full_url)
        t = hq.Task("CU-86abc123")
        self.assertEqual(t.meta["title"], "OT rounding PH")
        self.assertIn("15 minutes", t.path("00-request.md").read_text())
        self.assertIn("https://app.clickup.com/t/86abc123", t.path("00-brief.md").read_text())

    def test_slug(self):
        self.assertEqual(council.slug("Đồng bộ  dữ liệu: Payroll/OT!"), "dong-bo-du-lieu-payroll-ot")
        self.assertEqual(council.slug("!!!"), "task")


class GuardAndMetrics(unittest.TestCase):
    def setUp(self):
        self.ctx = TempWorkspace()
        self.ws = self.ctx.__enter__()
        self.repo = make_repo(self.ws, "hr-leave-module", "feat/x")

    def tearDown(self):
        self.ctx.__exit__(None, None, None)

    def test_confirm_brief_is_asked(self):
        r = guard.decide("../_ai-hq/scripts/council.sh confirm-brief -t REQ-1 --yes", self.repo)
        self.assertEqual(r[0], "ask")

    def test_guard_log_never_contains_the_command(self):
        guard.pretooluse({"tool_name": "Bash", "cwd": str(self.repo),
                          "tool_input": {"command": 'git commit -m "token=sk-123456"'}})
        log = (hq.tasks_root() / "_metrics" / "guard.jsonl").read_text()
        self.assertIn('"category": "commit"', log)
        self.assertNotIn("sk-123456", log)

    def test_metrics_report(self):
        home = self.ws / "home"
        proj = home / ".claude" / "projects" / "-Users-x-hr-leave-module"
        proj.mkdir(parents=True)
        now = hq.now()
        lines = [
            {"timestamp": now, "message": {"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": "blast-radius"}}]}},
            {"timestamp": now, "message": {"content": [{"type": "tool_use", "name": "Read",
                                                        "input": {"file_path": "/w/hr-leave-module/.agents/skills/verify-runtime/SKILL.md"}}]}},
        ]
        (proj / "s1.jsonl").write_text("\n".join(json.dumps(x) for x in lines))
        maint = home / ".claude" / "projects" / "-Users-x-Public--ai-hq"
        maint.mkdir(parents=True)
        (maint / "s2.jsonl").write_text(json.dumps(lines[0]))  # editing _ai-hq is not usage
        sess = home / ".codex" / "sessions" / "2026"
        sess.mkdir(parents=True)
        (sess / "r.jsonl").write_text("\n".join(json.dumps(x) for x in [
            {"timestamp": now, "type": "session_meta", "payload": {"cwd": "/w/time-tracker-api"}},
            {"timestamp": now, "type": "response_item", "payload": {"type": "function_call",
                                                                    "arguments": "cat .agents/skills/blast-radius/SKILL.md"}}]))
        hq.write(hq.tasks_root() / "_metrics" / "model-runs.jsonl",
                 "\n".join(json.dumps({"at": now, "task": "T", "tag": "x", "profile": "codex", "outcome": o, "secs": 5})
                           for o in ("ok", "quota", "quota", "quota")) + "\n")
        with mock.patch.object(metrics, "HOME", home):
            text = metrics.report(30)
        row = next(line for line in text.splitlines() if line.startswith("| blast-radius |"))
        self.assertIn("| 1 | 1 | 0 | 2 |", row)  # one Claude session (maintenance excluded) + one Codex session
        self.assertIn("| verify-runtime |", text)
        self.assertIn("codex hit its quota 3 times", text)


class InstallGuards(unittest.TestCase):
    def test_install_is_idempotent_and_reversible(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"HOME": tmp}):
            home = Path(tmp)
            (home / ".codex").mkdir()
            agy = home / ".gemini" / "antigravity-cli"
            agy.mkdir(parents=True)
            (agy / "settings.json").write_text(json.dumps({"permissions": {
                "allow": ["command(git status)"], "deny": ["command(git commit)", "command(rm -rf)"]}}))
            cfg = home / ".gemini" / "config"
            cfg.mkdir()
            (cfg / "config.json").write_text(json.dumps({"userSettings": {"globalPermissionGrants": {
                "allow": ["unsandboxed(git show)", "command(git show)"]}}}))
            with mock.patch("sys.stdout", io.StringIO()):
                self.assertEqual(install_guards.main([]), 0)
                self.assertEqual(install_guards.main([]), 0)
                self.assertEqual(install_guards.main([]), 0)
            rules = (home / ".codex" / "rules" / "ai-hq.rules").read_text()
            self.assertIn('pattern=["git", "push"], decision="forbidden"', rules)
            self.assertIn("deploy.sh", rules)
            st = json.loads((agy / "settings.json").read_text())
            deny = st["permissions"]["deny"]
            self.assertNotIn("command(git commit)", deny)  # agy may commit when the user allows it
            self.assertIn("command(git push origin develop)", deny)
            self.assertIn("command(git push --force)", deny)
            self.assertIn("command(rm -rf)", deny)  # the user's own entries stay
            self.assertEqual(st["permissions"]["allow"], ["command(git status)"])
            self.assertIn("council.sh risk", (home / ".gemini" / "GEMINI.md").read_text())
            self.assertIn("Ready for Claude Code", (home / ".codex" / "AGENTS.md").read_text())
            grants = json.loads((cfg / "config.json").read_text())["userSettings"]["globalPermissionGrants"]
            self.assertEqual(grants["allow"], ["command(git show)"])
            settings = json.loads((home / ".claude" / "settings.json").read_text())
            self.assertEqual(len(settings["hooks"]["PreToolUse"]), 1)
            self.assertEqual((home / ".codex" / "AGENTS.md").read_text().count("ai-hq:begin"), 1)
            self.assertLessEqual(len(list((agy).glob("settings.json.bak-*"))), 2)
            with mock.patch("sys.stdout", io.StringIO()):
                self.assertEqual(install_guards.main(["--uninstall"]), 0)
            self.assertFalse((home / ".codex" / "rules" / "ai-hq.rules").exists())
            st = json.loads((agy / "settings.json").read_text())
            self.assertEqual(st["permissions"]["deny"], ["command(rm -rf)"])
            self.assertNotIn("ai-hq:begin", (home / ".codex" / "AGENTS.md").read_text())


if __name__ == "__main__":
    unittest.main()
