---
name: bullmq-and-utc-safety
description: Rules for BullMQ queues/consumers, cron jobs, idempotency, TZ=UTC timestamps, and time-entry / payroll-timesheet batch processing in hr-leave-module. Use when modifying queues, scheduled jobs, webhooks, or time-tracker modules.
metadata:
  source: project
---

# BullMQ Queue, Idempotency & TZ=UTC Safety

`hr-leave-module` runs API (`main.ts`) and worker (`worker-main.ts`) processes with **TZ=UTC required** and BullMQ + Redis for asynchronous execution.

## Mandatory Queue & Worker Rules
1. **Idempotency First:** BullMQ retries jobs on transient network/DB errors. Every consumer handler MUST be safe if executed twice with the same payload (use idempotency keys, upserts, or state-machine guards before mutating DB or calling external APIs).
2. **Payload Backward Compatibility:** In-flight jobs in Redis during rolling deploys carry the OLD payload shape. Add optional fields first; never require a newly added field without safe defaults in the consumer.
3. **No Heavy Loops Without Chunking:** Batch large employee/time-entry operations into bounded chunks; avoid loading tens of thousands of rows into memory inside a single worker tick.
4. **Error Routing & Alerting:** Load `notification-channels` before adding Slack/alert notifications inside catch blocks. Never swallow exceptions silently; rethrow retryable errors and dead-letter non-retryable validation errors.
5. **Transactions & CLS Context:** Workers do NOT have an HTTP request context — never assume HTTP-only `nestjs-cls` fields exist without checking; pass `companyId` and actor metadata explicitly in job payloads.

## Timezone (`TZ=UTC`) & Time-Entry Safety
- All server processes MUST assume `TZ=UTC`. Never use local machine timezone (`new Date().getHours()` without UTC or explicit company/employee timezone offset).
- Always test boundary cases in time-tracker & leave calculations:
  - Cross-midnight shifts (e.g., 22:00 -> 06:00 next day)
  - UTC+7 / UTC+8 / UTC-5 date rollover edges (`00:00` and `23:59:59`)
  - Leap years and month-end boundaries (Feb 28/29, 30/31)
- Before editing massive services like `time-entry.service.ts`, ALWAYS run `blast-radius` first.
