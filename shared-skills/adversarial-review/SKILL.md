---
name: adversarial-review
description: Independent cross-model code review and security audit for HRForte changes (tenant isolation, RBAC/IDOR, PG + MSSQL, migrations, concurrency, UTC/payroll math, cross-repo contracts). Use before asking the user to approve a release, before commit/push/PR, or when asked to review a diff written by another model. If the repo ships `hrf-review`, use it for the per-repo pass and this skill for the cross-repo, cross-model part.
metadata:
  source: ai-hq
---

# Adversarial code review

Assume the diff hides defects until code and runtime evidence prove otherwise. Never rubber-stamp code you wrote:
run `council review --task-id <ID> --author <you>` so other models review it, in parallel, read-only.

## Scope of the diff
Fork point from `develop` -> working tree, **including uncommitted and untracked files** (that is what
`council review` writes to `review/round-N/<repo>.patch`). Read every patch fully; then open the callers.

## Reuse the repo's own reviewer
- `hr-leave-module`: `hrf-review` (run `node .agents/skills/hrf-review/scripts/detect.mjs` to pick the checklists).
- Other repos: their `AGENTS.md` / overlay skills (`hrf-dotnet-auth-di`, `est-rbac-ownership`, ...).

## Six axes
1. **Tenant & auth:** every query/mutation scoped by `companyId`/`CompanyID`; guards/`BaseController` permissions;
   self-service endpoints check ownership; no secrets/PII in logs or error payloads; input validated at the boundary.
2. **Persistence:** PG **and** MSSQL (`columnType()`, `BaseTypeormMigration`, EF LINQ, boolean vs bit, case);
   migration `down()` works on both; never edit a deployed migration; multi-write flows are transactional.
3. **Domain edges:** payroll `decimal` + explicit rounding + bracket boundaries; `TZ=UTC`, cross-midnight, DST;
   Excel serial dates and formula cells in dynamic import.
4. **Reliability:** no N+1, bounded queries, indexes for new filters, idempotent queue/webhook consumers,
   no swallowed errors, no `console.*`.
5. **Contracts:** DTO/enum/event/webhook changes match every producer and consumer (`cross-repo-contract`).
6. **Diff hygiene:** no unrelated churn, dead code, duplicate helpers or speculative abstractions.

## Output
Short Markdown, then one fenced JSON block (the schema `council review` parses):
`{"verdict": "APPROVED|CHANGES_REQUESTED", "checked": [...], "findings": [{"severity": "CRITICAL|WARNING|INFO",
"repo", "file", "line", "title", "scenario", "fix"}]}`. Each finding needs a concrete failure scenario.
If the change is solid, list what you checked instead of inventing nits.
