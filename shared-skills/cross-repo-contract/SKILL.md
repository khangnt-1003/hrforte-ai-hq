---
name: cross-repo-contract
description: Verify API, DTO, enum, RabbitMQ/BullMQ event, webhook, and shared DB contracts across hr-leave-module, hrf-back-dnc, time-tracker-api, and hrforte-web-app before finalizing changes.
metadata:
  source: hrforte-core
---

# Cross-Repo Contract Verification (HRForte Ecosystem)

HRForte is a multi-repo platform. A "clean" change in one repo silently breaks production if its producer/consumer in another repo drifts.

## Repo Topology & Known Bridges
1. **`hr-leave-module` <-> `hrf-back-dnc`:**
   - Shared DB tables (PostgreSQL & MSSQL) — watch column names, types, nullability, and status code enums (`Constants.cs`).
   - Dynamic Import DNC schema cache (`dnc-schema-cache.service.ts` / `dynamic-import-dnc-schema-warm.consumer.ts`).
   - Payroll / Leave / Employee / Payslip integration APIs.
2. **`hr-leave-module` <-> `time-tracker-api` (`e-smart-time-api`):**
   - Time entries, approvals, schedules, webhooks, RabbitMQ/AMQP & BullMQ sync payloads.
   - `TZ=UTC` timestamp serialization format (ISO-8601 UTC).
3. **`hr-leave-module` & `hrf-back-dnc` <-> `hrforte-web-app`:**
   - REST endpoints, query params, response envelopes, error codes, role/permission codes, and i18n error keys.

## Mandatory Checklist When Touching Any Boundary
1. **Locate Both Sides:** Open the exact producer file AND consumer file across `e:\Zigvy\*` — never guess the other repo's contract from memory.
2. **Check Backward Compatibility:**
   - Additive fields (optional) = safe for rolling deploy.
   - Renaming/removing/narrowing a field or enum value = **BREAKING** -> requires expand-and-contract or coordinated multi-repo release on the same branch.
3. **Check Serialization Details:**
   - Case style (`camelCase` in NestJS/TS vs `PascalCase`/`camelCase` JSON serializer settings in .NET 6).
   - Enum wire values (string vs integer — e.g. `STATUS_DRAFT = 0` in `Constants.cs` vs string enums in NestJS).
   - Dates/times (`TZ=UTC`, date-only `YYYY-MM-DD` vs ISO timestamp).
4. **Document in Blackboard:** Record exact contract diffs in `01-research.md` and `03-plan.md` before coding.
