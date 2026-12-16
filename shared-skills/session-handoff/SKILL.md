---
name: session-handoff
description: Write a verified 6-section handoff so work survives context resets or moves between Claude Code, Codex and Antigravity, or between machines. Use when the user says wrap up, handoff, pause, "để mai", before /compact or /clear, or when switching tool or machine mid-task.
metadata:
  source: ai-hq
---

# Session handoff

Write to `_ai-hq/tasks/<TASK_ID>/handoff-<YYYYMMDD-HHMM>.md` (sibling folder of the repos). Without a council task,
write it to the repo's own plan/notes location the user names.

## Six sections
1. **Goal and state:** task ID, branch per repo, output of `council next --task-id <ID>`, `git status` summary.
2. **Done (verified only):** files and symbols changed, checks run with exit codes (link the `04-impl-log.md` run).
3. **Decisions and why:** chosen design, rejected alternatives, so nobody reopens them.
4. **Remaining work:** ordered checklist with file paths; open questions for the user.
5. **Watch-outs:** traps found (MSSQL quirk, cache key, contract dependency, flaky test).
6. **Resume prompt:** one copy-paste instruction for the next session.

## Integrity check
Before saving, compare every claim with `git status` and `git diff --stat`. Never record planned edits as done.

## Moving to the other machine
Commit and push the work branch before handing off (routine under the autonomy policy; report it). `_ai-hq/tasks/` is git-ignored and does not
travel: copy the handoff file yourself or paste its resume prompt.
