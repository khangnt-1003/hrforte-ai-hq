---
name: blast-radius
description: Map what can break outside the diff before changing shared HRForte code: entities, DB columns, DTOs, enums, constants (Constants.cs), base classes (BaseController), queue/webhook payloads, API endpoints, or files over 500 lines (time-entry.service.ts, PayrollRunner*.cs). Use before editing any of these, and during council research.
metadata:
  source: ai-hq
---

# Blast radius analysis

## 1. Find every reference, across all repos (evidence, not memory)
```bash
../_ai-hq/scripts/council.sh blast <SymbolOrEndpointOrColumn> [--task-id <ID>]
```
It runs `git grep` over every managed repo and groups hits by kind (contract, async, entrypoint, migration, test).
Repeat for each renamed field, enum value, route, queue/job name and DB column.

## 2. Trace indirect effects
- Redis cache keys and cached shapes; BullMQ/RabbitMQ jobs already queued with the old payload shape.
- Cron jobs, reports, exports, dynamic-import adapters, audit logs, webhooks.
- PostgreSQL vs MSSQL behaviour; `companyId`/`CompanyID` filtering assumptions.

## 3. Rolling-deploy safety
Old and new code run side by side during deploy. Renaming/removing a column or payload field, or narrowing an enum,
needs expand -> migrate -> contract in separate releases.

## 4. Table (max 15 rows) in `01-research.md`
| Target | Callers / consumers (`file:line`) | Failure mode if broken | Proof (test or command) |

## 5. Prove it
For every high-risk row, name the existing or new test that will fail if that caller breaks.
