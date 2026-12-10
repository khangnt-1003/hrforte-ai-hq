---
name: session-handoff
description: Generate a structured 6-section session handoff and persistent markdown plan so long or multi-session tasks survive context resets, /clear, or switching between Antigravity, Claude Code, and Codex. Inspired by Marc Taccolini + planning-with-files.
metadata:
  source: hrforte-core
---

# Session Handoff & Persistent Memory

Eliminate "codebase archaeology" when wrapping up a session, hitting context limits, or handing work from one AI model to another.

## When to Use
- User says "wrap up", "handoff", "close session", or before `/compact` / `/clear`.
- Switching execution across Antigravity, Claude Code, and Codex.
- Pausing a multi-repo task mid-implementation.

## 6-Section Handoff Structure
Write the handoff into the active Blackboard (`e:\Zigvy\_ai-hq\tasks\<TASK_ID>\handoff-<YYYYMMDD-HHMM>.md`) or update `04-impl-log.md`:

1. **Goal & Current State:** Task ID, branch name(s) per repo, current stage (1–6), and exact `git status` summary.
2. **Completed Work (Verified Only):** Exact file paths + symbols changed + verification commands and exit codes already passed.
3. **Key Decisions & Rationale:** Architectural choices made and rejected alternatives (so the next session never re-litigates solved questions).
4. **Remaining Work & Blockers:** Ordered checklist of exact next steps with file paths; list any open user decisions.
5. **Known Risks / Watch-Outs:** Subtle traps discovered (e.g., MSSQL quirk, cache key, cross-repo contract dependency).
6. **Exact Resume Command:** Single copy-pasteable starting instruction for the next agent session.

## Integrity Check (Mirror Look)
Before saving the handoff, verify every claim against disk (`git status`, `git diff --stat`) — never record planned edits as completed edits.
