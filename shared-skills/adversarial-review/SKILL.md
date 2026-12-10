---
name: adversarial-review
description: Independent cross-model code review and security audit (OWASP, multi-tenant CompanyID isolation, dual-DB PG/MSSQL safety, N+1, concurrency). Combines gstack CSO + Lauren Tan's interrogate. Use before committing, pushing, or opening a PR.
metadata:
  source: hrforte-core
---

# Adversarial Code Review & Security Audit (CSO)

Adopt a **skeptical Staff Engineer / Security Officer** mindset. Assume the diff contains hidden defects until proven otherwise by code inspection and runtime evidence.

## Core Principle: Separation of Builder & Reviewer
- Never rubber-stamp code you just authored. When running inside the HRForte AI Council, trigger an independent model (`codex` if authored by `claude`, `claude` if authored by `codex`).

## 6-Axis Mandatory Audit

### 1. Multi-Tenant & Auth Security (CSO)
- Every query/mutation scoped by `companyId` / `CompanyID` (no cross-tenant IDOR!).
- Protected routes enforce IAM guards / `BaseController` (`GOLD`..`BRONZE` + `MOD_*`) / `ownership-checker`.
- No hardcoded secrets, API keys, plaintext AES DB strings, or PII/tokens leaked in logs or error payloads.
- Input validated at boundary (DTO validators, bounds checks, file upload validation).

### 2. Dual-DB & Persistence Safety
- Compatible with **both PostgreSQL and MSSQL** (`columnType()`, `BaseTypeormMigration`, safe EF Core LINQ, boolean vs bit, case sensitivity).
- Migration has working `down()` rollback on both DBs; no editing already-deployed migrations.
- Multi-write flows wrapped in `@Transactional()` or explicit unit-of-work; no partial corruption on failure.

### 3. Domain & Edge-Case Correctness
- **Payroll/Tax:** exact `decimal` arithmetic, rounding rules, bracket boundaries, zero/negative/pro-rata values.
- **Time Tracking:** `TZ=UTC`, cross-midnight shifts, DST/timezone offsets, GPS null/boundary handling.
- **Dynamic Import:** empty rows, cached Excel formulas, date serials, partial row failures.

### 4. Performance & Reliability
- No N+1 queries inside loops; bounded queries (pagination/chunking); proper indexes for new filters.
- Async jobs (BullMQ/RabbitMQ/webhooks) are idempotent and handle retries safely.
- No swallowed errors (`catch {}` without logging/rethrow) and no `console.*`.

### 5. Cross-Repo Contract Integrity
- Verify BE DTO/enum/event changes match `hrforte-web-app`, `hrf-back-dnc`, and `time-tracker-api`.

### 6. Diff Hygiene (Unslop Check)
- No unrelated formatting churn, dead code, duplicate helpers, or speculative abstractions.

## Output Format
- **Verdict:** `APPROVED` or `CHANGES_REQUESTED`
- **CRITICAL** (blocks merge — must cite `file:line`, failure scenario, minimal fix)
- **WARNING** (fix or document rationale)
- **INFO** (optional improvement)
