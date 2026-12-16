---
name: dual-storage-pg-mongo
description: Rules for writing across PostgreSQL (TypeORM) and MongoDB (Mongoose) in time-tracker-api without cross-store inconsistency, N+1 queries or schema drift. Use when changing entities, schemas, repositories, migrations or any flow that writes to both stores.
metadata:
  source: project
---

# Dual Storage Rules: PostgreSQL (TypeORM) + MongoDB (Mongoose)

`time-tracker-api` persists core relational data in **PostgreSQL (TypeORM)** and high-volume/flexible/audit data in **MongoDB (Mongoose)**. There is NO distributed 2PC transaction across Postgres and Mongo!

## Mandatory Rules
1. **PostgreSQL Is Source of Truth for Transactional State:**
   - Commit the PostgreSQL mutation first inside a transaction, then dispatch MongoDB audit/log writes via async queue (`audit-log-queue` / BullMQ) or idempotent upsert so a Mongo hiccup never leaves Postgres corrupted.
2. **TypeORM (PostgreSQL) Hygiene:**
   - Every schema change needs a reversible migration (`yarn migration:create` with working `down()`).
   - Avoid N+1 queries inside loops over employees/time entries; use targeted `QueryBuilder` joins or `In(ids)` batching with explicit `.select(...)`.
   - Always scope queries by `companyId` (and soft-delete flags like `isDeleted` where applicable).
3. **Mongoose (MongoDB) Hygiene:**
   - Always use `.lean()` for read-only queries to avoid Mongoose hydration overhead.
   - Ensure every frequent filter field (`companyId`, `employeeId`, `createdAt`, `timeEntryId`) has a matching compound index; avoid unbounded collection scans.
   - Sanitize user-controlled filter values to prevent MongoDB operator injection (`$ne`, `$gt`, `$regex`).
4. **Redis Cache Consistency:**
   - When mutating settings/permissions cached via `cache-manager-ioredis-yet`, invalidate or refresh the exact cache keys deterministically.
