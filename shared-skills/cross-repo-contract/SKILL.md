---
name: cross-repo-contract
description: Check API, DTO, enum, RabbitMQ/BullMQ message, webhook and shared-table contracts between hr-leave-module, hrf-back-dnc, time-tracker-api and hrforte-web-app. Use when a change touches anything another HRForte repo produces or consumes, before finalizing a plan, and during review.
metadata:
  source: ai-hq
---

# Cross-repo contract verification

A change that is clean in one repo breaks production when the other side drifts. All repos sit side by side in the
workspace (`../<repo>` from any repo); open both sides, never guess the other repo from memory.

## Known bridges
1. `hr-leave-module` <-> `hrf-back-dnc`: shared DB tables (PG + MSSQL: names, types, nullability, status codes in
   `HRForte.Infra2/Constants.cs`), dynamic-import DNC schema cache (`dnc-schema-cache.service.ts`), payroll / leave /
   employee / payslip integration APIs.
2. `hr-leave-module` <-> `time-tracker-api`: time entries, approvals, schedules, webhooks, RabbitMQ and BullMQ
   payloads, ISO-8601 UTC timestamps.
3. `hr-leave-module` / `hrf-back-dnc` -> `hrforte-web-app`: REST routes, query params, response envelopes, error codes,
   permission codes, i18n keys. The web app picks the backend per request with flags in the request config
   (`srvLeaveApi: true` -> `HR_FORTE_API_SERVICE` + time-tracker headers, else `HR_FORTE_CORE_API`; see
   `src/utils/apiUtils.js`): a new or moved route needs the right flag or it silently hits the wrong backend.
   New UI strings go only into `assets/translations/en-US.json` (the other locales are generated).

## Checklist for every boundary you touch
1. **Locate both sides**: `council blast <name>` finds producer and consumer files in all repos.
2. **Compatibility**: adding optional fields is safe. Renaming, removing or narrowing a field or enum value is
   **breaking**: expand-and-contract, or one coordinated release of all repos (branch names may differ per repo:
   `council init --branch repoA=br1,repoB=br2`). In `hr-leave-module` an existing route's request, response,
   status code and auth never change, only additive changes (old web/mobile builds depend on it; checklist
   `.agents/skills/hrf-review/criteria/api-compat.md`).
   Shared tables (`hr-leave-module` <-> `hrf-back-dnc`): one migration owner, PG + MSSQL, and refresh the
   dynamic-import schema cache (`dnc-schema-cache.service.ts`) consumers.
3. **Serialization**: camelCase (NestJS) vs .NET JSON settings; enum wire values (int `STATUS_DRAFT = 0` vs string
   enums); date-only `YYYY-MM-DD` vs ISO timestamp; nullability.
4. **Record** the exact before/after shapes in `01-research.md` and `03-plan.md` of the council task.
