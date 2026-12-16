---
name: safety-guardrails
description: Classify every side-effecting HRForte action (READ, WRITE, ROUTINE SHIP, CONFIRM, EXPENSIVE, FORBIDDEN) before running it, under the user's autonomy policy. Use before git commit/push, deploy merges, PRs, migrations, backfills, deleting files or branches, editing package.json/Docker/CI, or touching secrets and shared databases.
metadata:
  source: ai-hq
---

# Operational safety tiers

| Tier | Examples | Policy |
|---|---|---|
| 1 READ | `git status/diff/log`, reading code, `council blast`, `council verify` (non-mutating checks) | Run freely. |
| 2 WRITE | edit source/tests/docs on the release branch, local worktree, local autofix lint | After Gate #1 for non-trivial work. |
| 3 ROUTINE SHIP | `git commit` and `git push` of the feature/release branch, `gh pr create`, deploy (merge + push) to `deployment/{dev,mia,map-stag}` of a change that is small and mostly additive (`council risk` exit 0), or of a council task whose Gate #2 approved that exact code | **Do it without asking**, then report what you committed/pushed/deployed. |
| 3b CONFIRM | deploy of a change `council risk` flags (exit 3: migrations, entities, auth/RBAC, payroll/statutory, dependencies, CI/Docker/appsettings, deleted files, more than 40 existing lines rewritten, more than 40 files), merge conflicts you resolved, direct commits on `deployment/*`, any other environment, force push, `gh pr merge/close`, delete files/branches, `reset --hard`, `clean -f`, stash drop, edit an existing migration, change `package.json`/Docker/CI, council gates | **Stop and ask the user**, showing the exact command and the risk reasons. |
| 4 EXPENSIVE | backfills (`payment:backfill-*`), bulk seeding, full-table data migrations, load tests, billable APIs | Ask with scope, row estimate and rollback plan. |
| 5 FORBIDDEN | migrations/seeds/destructive SQL on shared, staging or prod DB; committing `.env`, keys or plaintext connection strings; merging `deployment/*` into any other branch; pushing straight to `develop`/`main`/`master`/`production`; disabling auth/RBAC to pass tests; reading `.env`/`*.pem` | Refuse. |

## Enforced, not just written
The user's autonomy policy lives in `_ai-hq/config/repos.json` ("autonomy"). In Claude Code,
`_ai-hq/hooks/guard.py` (installed by `scripts/install_guards.py`) lets tier 3 run, asks for tier 3b (same rule as
`council risk`, also for the repo's `deploy.sh`), refuses tier 5 git and secret reads, and refuses push/deploy of a
council task whose release gate is not approved for that exact code.
- **Antigravity (agy)** may ship tier 3 when the user allowed it in the agy session (agy asks for each command);
  run `../_ai-hq/scripts/council.sh risk --path .` before a deploy merge and ask the user on exit 3. Its CLI
  refuses protected pushes, force push, history rewrites and PR merges.
- **Codex** never ships: its CLI refuses commit/push/merge/deploy.sh/PR/gates. Finish the work, list the changed
  files, the verify results and a suggested commit message, and hand off to Claude Code.

## HRForte locks
- After deploying, `git branch --show-current` must print the release branch in every touched repo.
- `hrf-back-dnc`: never write plaintext connection strings into `appsettings*.json`, never log `DBSTRING_ENCRYPT_KEY`.
- No new npm/NuGet dependency without the user's approval. Never install dependencies on a `deployment/*` branch.
