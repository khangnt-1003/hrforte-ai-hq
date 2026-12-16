---
name: verify-runtime
description: Prove a change works with real, non-mutating checks (type check, lint, cycles, related tests, browser QA) in every touched HRForte repo and record exact commands and exit codes. Use before saying a task is done, before review, and before asking for Gate #2. Complements the repo's own `verify` skill where it exists.
metadata:
  source: ai-hq
---

# Evidence-based verification

A green build is not a working product. Never say "done", "should work" or "passes" without a run you can point to.

## 1. Run the checks
```bash
../_ai-hq/scripts/council.sh verify --task-id <ID>          # changed files only, all task repos
../_ai-hq/scripts/council.sh verify --repos hrf-back-dnc     # no task needed
../_ai-hq/scripts/council.sh verify --task-id <ID> --full    # whole-repo lint/tests (before release)
```
Commands come from `_ai-hq/config/repos.json` and **never modify files** (no `--write`/`--fix`):

| Repo | Checks |
|---|---|
| `hr-leave-module` | `yarn ts:check`, `yarn biome lint <files>`, `yarn check:no-cycle`, `yarn jest --findRelatedTests <files>` |
| `hrf-back-dnc` | `dotnet build HRF3.sln`, `dotnet test` for the `*.Tests` projects matching changed projects (shared projects -> `HRForte.Service2.Tests`, `HRForte.Tests`) |
| `time-tracker-api` | `yarn tsc --noEmit --incremental false -p tsconfig.json`, `yarn eslint <files>`, `yarn check:no-cycle`, `yarn jest --findRelatedTests <files>` |
| `hrforte-web-app` | `npm run typecheck`, `npx --no eslint <files>`, Jest related tests, `npm run e2e:typecheck` if `e2e/` changed; `--slow` adds `npm run build:dev` |

Results (command, exit code, log path) are appended to `04-impl-log.md`; the run's code fingerprint is stored so
Gate #2 knows whether the code changed afterwards.

## 2. Things the script cannot do
- **Browser QA** for `hrforte-web-app` UI: run the matching Playwright project (`npm run e2e:<project>`) or check the
  screen live: happy path, empty/error state, zero console errors, correct request payloads. Record what you saw.
- **Migrations:** run `up` and `down` on a local PG **and** MSSQL database. Never on shared/staging/prod.
- The repo's own `verify` checklist (hr-leave-module): re-read the plan and confirm every item is really implemented.

## Red flags: stop and redo
- "should work", "probably passes", "looks good" without a run.
- Ignoring exit codes or cutting failure logs.
- Only the happy path; no null/empty/cross-tenant/timezone case.
- Silencing errors (`@ts-ignore`, `eslint-disable`, `any`, `biome-ignore`) without a written reason.
