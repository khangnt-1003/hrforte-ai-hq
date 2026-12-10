---
name: blast-radius
description: Pre-change impact analysis before modifying shared services, entities, DTOs, constants, migrations, or large files (>500 lines like time-entry.service.ts or PayrollRunners). Inspired by Lauren Tan's pstack. Use before editing core or shared code.
metadata:
  source: hrforte-core
---

# Blast Radius Analysis

Never edit shared, foundational, or high-complexity code blindly. Map what can break OUTSIDE your immediate diff before writing a patch.

## When Mandatory
- Editing any file > 500 lines (e.g., `time-entry.service.ts`, `dynamic-import-transaction.service.ts`, `PayrollRunner*.cs`).
- Changing an entity, DB schema/column default, shared util, DTO, enum, constant (`Constants.cs`), or base class (`BaseController`).
- Changing API endpoints, RabbitMQ/BullMQ payloads, or webhook schemas consumed by another HRForte repo.

## Procedure
1. **Enumerate Direct Callers:** Search the entire repo (and sibling HRForte repos if public/shared) for every reference to the symbol, endpoint, event name, or DB column being modified.
2. **Trace Indirect Side Effects:** Check:
   - Redis caches (stale key/shape mismatch?)
   - BullMQ / RabbitMQ queues & consumers (in-flight jobs with old payload shape?)
   - Cron jobs, reports, exports, dynamic-import adapters, and audit logs
   - Dual-DB queries (PostgreSQL AND MSSQL behavior differences)
   - Multi-tenant `CompanyID` / `companyId` filtering assumptions
3. **Check Rolling-Deploy Safety:** If a column is renamed/dropped or a payload field changes, will old code running during deployment crash? If yes, split into expand-and-contract steps.
4. **Produce Blast-Radius Table** (concise, max 10 rows):
   - `Target` | `Callers / Consumers` | `Failure Mode if Broken` | `Verification Proof`
5. **Prove Safety:** State which existing or new test/check will prove zero regression for each high-risk caller.
