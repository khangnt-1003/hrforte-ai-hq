---
name: safety-guardrails
description: Classify every side-effecting HRForte action (READ, WRITE, CONFIRM, EXPENSIVE, FORBIDDEN) before running it. Use before git commit/push, deploy merges, PRs, migrations, backfills, deleting files or branches, editing package.json/Docker/CI, or touching secrets and shared databases.
metadata:
  source: ai-hq
---

# Operational safety tiers

| Tier | Examples | Policy |
|---|---|---|
| 1 READ | `git status/diff/log`, reading code, `council blast`, `council verify` (non-mutating checks) | Run freely. |
| 2 WRITE | edit source/tests/docs on the release branch, local worktree, local autofix lint | After Gate #1 for non-trivial work. |
| 3 CONFIRM | **`git commit`**, `git push`, merge into `deployment/{dev,mia,map-stag}`, `gh pr create/merge`, delete files/branches, `reset --hard`, edit an existing migration, change `package.json`/Docker/CI | **Stop and ask the user each time**, showing the exact command. Gate #2 must be approved first for push/deploy/PR. |
| 4 EXPENSIVE | backfills (`payment:backfill-*`), bulk seeding, full-table data migrations, load tests, billable APIs | Ask with scope, row estimate and rollback plan. |
| 5 FORBIDDEN | migrations/seeds/destructive SQL on shared, staging or prod DB; committing `.env`, keys or plaintext connection strings; merging `deployment/*` into any other branch; pushing straight to `develop`/`main`/`master`/`production`; disabling auth/RBAC to pass tests; reading `.env`/`*.pem` | Refuse. |

## Enforced, not just written
In Claude Code, `_ai-hq/hooks/guard.py` (installed by `scripts/install_guards.py`) asks the user for tier 3,
refuses tier 5 git and secret reads, and refuses push/deploy of a council task whose release gate is not approved.
Only Claude Code runs `git commit/push/merge/rebase/cherry-pick` and `gh pr create/merge`. Codex and Antigravity
are blocked from those commands by their own CLI policies (`~/.codex/rules/ai-hq.rules`, agy `permissions.deny`)
and get the same house rules as instructions: when you are Codex or agy, finish the work, list the changed files,
the verify results and a suggested commit message, and hand off to Claude Code.

## HRForte locks
- After deploying, `git branch --show-current` must print the release branch in every touched repo.
- `hrf-back-dnc`: never write plaintext connection strings into `appsettings*.json`, never log `DBSTRING_ENCRYPT_KEY`.
- No new npm/NuGet dependency without the user's approval. Never install dependencies on a `deployment/*` branch.
