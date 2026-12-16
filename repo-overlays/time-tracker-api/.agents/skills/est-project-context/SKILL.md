---
name: est-project-context
description: Architecture, conventions (GUIDELINE.md, FOLDER_STRUCTURE.MD), module map and verification commands of time-tracker-api (HRForte E-Smart Time API, NestJS 10). Use before making any change in time-tracker-api or when looking for the module that owns a feature.
metadata:
  source: project
---

# E-Smart Time API (`time-tracker-api`) Project Context

NestJS 10 workforce & time-tracking API serving clock-in/out, approvals, projects, activities, GPS location verification, webhooks, and reporting for HRForte.

## Conventions (from `GUIDELINE.md`)
- File names: dot-separated kebab case (e.g., `time-entry.service.ts`).
- Naming: `camelCase` variables/functions, `UPPER_CASE` constants, `PascalCase` classes/interfaces/enums, `lower_snake_case` enum values.
- Types: explicit TypeScript types; `interface` for object shapes, `type` for unions/intersections/aliases.
- Logging: use `nest-winston` logger — never `console.*`.
- Validation: DTOs validated with `class-validator` + `class-transformer`; config validated with `joi`.
- Utilities: check `src/common/` and `src/libs/` before adding new helpers.

## Key Modules
- Core tracking: `time-entry`, `time-entry-change-request`, `time-entry-audit`, `overtime-day-schedule-log`, `schedule-setting`, `time-tracking-setting`.
- Org & Work: `company`, `employee`, `member`, `group`, `unit-group`, `unit-member`, `project`, `activity`, `client`, `location`.
- Approvals & Policies: `approval`, `approval-log`, `approver`, `policy`, `time-off-policy`, `accrual-setting`, `holiday-event`, `google-calendar`.
- Security & Infra: `auth`, `role`, `permission`, `role-permission`, `individual-permission`, `ownership-checker`, `api-key`, `company-api-key`, `user-api-key`, `throttler-module`, `webhook-setting`, `audit-log-queue`, `stream-file`, `image-upload`.

## Done Means
`council verify --repos time-tracker-api` passes (`yarn tsc --noEmit --incremental false -p tsconfig.json`, `yarn eslint <changed files>`, `yarn check:no-cycle`, related Jest specs), all with exit code 0. Do not use `yarn lint` as a check: it runs `eslint --fix` and rewrites files. `yarn build` is not a check either: it deletes and rebuilds `dist/`.
