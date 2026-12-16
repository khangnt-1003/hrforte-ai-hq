---
name: time-tracking-utc-gps
description: Clock-in/out timestamps (TZ=UTC), cross-midnight shifts, timezone offsets, GPS/geofence checks (geolib) and mandatory audit trails in time-tracker-api. Use when changing time entries, schedules, overtime logs, location checks or their audits.
metadata:
  source: project
---

# Time Tracking (`TZ=UTC`), GPS & Audit Trail Rules

## 1. Timezone & Shift Boundary Discipline
- `time-tracker-api` runs with `TZ=UTC`. Store and transmit timestamps in UTC (ISO-8601); convert to company/employee local timezone ONLY for schedule window matching, daily totals, and reporting (`culture-setting`, `format-setting`).
- Always test these boundary scenarios when changing `time-entry`, `time-entry-change-request`, `overtime-day-schedule-log`, or `schedule-setting`:
  - Cross-midnight shifts (clock-in 22:00 Day 1 -> clock-out 06:00 Day 2)
  - Simultaneous / duplicate clock-in taps (concurrency / idempotency guard!)
  - Missing clock-out (open time entry) and manual adjustment overrides (`employee-manual-clock-permission`)
  - Date boundaries at `00:00:00` and `23:59:59` in UTC+7 / UTC+8 / negative offsets

## 2. GPS & Location Verification (`geolib`)
- Validate latitude (`-90..90`) and longitude (`-180..180`) explicitly before passing to `geolib` distance/geofence calculations — guard against `null`, `NaN`, or `(0, 0)` spoof/default coordinates.
- Respect company `location` & `time-tracking-setting` policies (strict geofence block vs warning-only flag).

## 3. Mandatory Audit Trails
- Any mutation to `time-entry`, `employee`, `group`, or `project` MUST emit the corresponding audit record (`time-entry-audit`, `employee-audit`, `group-audit`, `project-audit` / `audit-log-queue`) containing actor ID, timestamp (UTC), before/after values, and `companyId`.
- Never silently delete historical time entries without preserving audit trail and checking approval/lock status (`approval`, `approval-log`).
