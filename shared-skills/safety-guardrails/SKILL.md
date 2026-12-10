---
name: safety-guardrails
description: 5-tier operational safety classification (READ, WRITE, DESTRUCTIVE, EXPENSIVE, FORBIDDEN) protecting HRForte databases, migrations, secrets, payment webhooks, and deployment branches. Inspired by Marc Fargas.
metadata:
  source: hrforte-core
---

# HRForte 5-Tier Operational Safety Guardrails

Classify every side-effecting command or edit BEFORE running it.

## Tier Matrix

| Tier | Actions | Policy |
|---|---|---|
| **1. READ** | `git status/diff/log`, read files, grep, `yarn ts:check`, `dotnet build`, local unit tests | Execute freely. |
| **2. WRITE** | Edit local source/test/doc files on a feature/release branch, create local git worktree, run local autofix lint | Execute after Plan approval (Human Gate #1 for non-trivial work). |
| **3. DESTRUCTIVE** | Edit an existing DB migration, `git push`, merge into `deployment/{dev,mia,map-stag}`, `gh pr create`, delete branches/files, reset/rebase shared branches, modify `package.json`/Docker/CI | **STOP & ASK explicit user approval (Human Gate #2).** |
| **4. EXPENSIVE** | Backfill scripts (`payment:backfill-*`), bulk seeding, full-table data migrations, high-volume load tests, third-party billable API calls | **STOP & ASK explicit user approval** with scope & rollback plan. |
| **5. FORBIDDEN** | Run migrations/seeds/destructive SQL on shared/staging/prod DB; commit `.env`, API keys, or plaintext AES DB strings; merge `deployment/*` BACK into a feature branch; disable auth/RBAC guards to "make tests pass"; push directly to `main`/`master`/`production` | **HARD REFUSAL. Never execute.** |

## HRForte-Specific Hard Locks
- **Deployment Branch Direction:** ONLY `RELEASE_BRANCH -> deployment/{dev,mia,map-stag}`. Always verify `git branch --show-current` returns `<RELEASE_BRANCH>` after deploy.
- **Encrypted Configs (`hrf-back-dnc`):** Never write plaintext connection strings into `appsettings*.json` or log decrypted `DBSTRING_ENCRYPT_KEY` values.
- **No Unapproved Dependencies:** Never add npm/NuGet packages without explicit team approval.
