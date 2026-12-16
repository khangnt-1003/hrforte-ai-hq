---
name: est-rbac-ownership
description: Authorization, ownership-checker, role/individual permissions, API-key tiers and Redis throttling rules in time-tracker-api. Use when adding or changing an endpoint, guard, permission, ownership check or API key flow.
metadata:
  source: project
---

# E-Smart Time RBAC, Ownership & API Key Rules

`time-tracker-api` combines JWT user auth, granular role/individual permissions, resource ownership checks, and multiple API key tiers.

## Mandatory Authorization Checkpoints
1. **Default-Deny on Routes:** Every controller endpoint MUST declare explicit authentication (`auth` JWT guard or API key guard from `api-key` / `company-api-key` / `user-api-key` / `api-credentials`). Public endpoints must be explicitly justified and rate-limited (`throttler-module`).
2. **Multi-Tenant Isolation (`companyId`):** Never trust a `companyId` from request body/query without verifying it against the authenticated JWT/API-key context.
3. **Resource Ownership (`ownership-checker`):**
   - Before reading/updating/approving a `time-entry`, `time-entry-change-request`, `project`, or `employee` resource, verify ownership or manager/group hierarchy via `ownership-checker`, `assignee-employee`, `assignee-group`, and `approver`.
   - Combine `role-permission` and `individual-permission` overrides consistently (never check only role while ignoring individual grants/revocations or `employee-manual-clock-permission`).
4. **Secret & Input Hygiene:**
   - Hash/compare API keys and passwords safely (`bcrypt` / constant-time compare); never log `Authorization`, `x-api-key`, or raw credentials in `api-log` or Winston logs.
   - Sanitize any HTML/rich text inputs via `dompurify` (`dompurify` + `jsdom` are already installed) and keep `helmet` enabled.
