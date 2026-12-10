---
name: est-project-context
description: Architecture, coding conventions (from GUIDELINE.md and FOLDER_STRUCTURE.MD), module layout, and verification commands for time-tracker-api (HRForte E-Smart Time API, NestJS 10).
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
`yarn build`, `yarn lint`, `yarn check:no-cycle`, and affected `yarn test` specs all pass with exit code 0.
