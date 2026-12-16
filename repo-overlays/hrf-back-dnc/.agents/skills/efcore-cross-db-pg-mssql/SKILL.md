---
name: efcore-cross-db-pg-mssql
description: Rules for EF Core LINQ, raw SQL and HRForte.DbTool migrations in hrf-back-dnc that must run on both PostgreSQL and SQL Server. Use when writing or changing queries, entities, DbContext mappings, migrations or SQL scripts in hrf-back-dnc.
metadata:
  source: project
---

# EF Core Dual-DB Rules (PostgreSQL + MSSQL)

`hrf-back-dnc` switches between PostgreSQL (`PgConnection`) and SQL Server (`MsSqlConnection`) via `AppConfiguration:Database`. Any dialect-specific query or migration breaks half of deployments.

## Mandatory Compatibility Rules
1. **Prefer Pure EF Core LINQ:** Avoid `FromSqlRaw` / raw SQL unless unavoidable. If raw SQL is required, branch cleanly on `AppConfiguration:Database` (`"PG"` vs `"MSSQL"`) and cover both dialects.
2. **Watch SQL Dialect Divergences:**
   - **Identifier Quoting & Case Sensitivity:** PostgreSQL folds unquoted identifiers to lowercase and requires `"Column"` for mixed case; MSSQL uses `[Column]` and is typically case-insensitive.
   - **Boolean vs Bit:** Never hardcode `= 1` or `= true` in raw SQL across both DBs; use parameterized LINQ booleans.
   - **Pagination & Top:** Use LINQ `.Skip().Take()` (never raw `LIMIT` vs `TOP`).
   - **String Comparison:** Be careful with `StringComparison` / `.ToLower()` translation and `ILike` (PG-only!).
   - **Dates/UTC:** Keep UTC consistency and watch PostgreSQL `timestamp with time zone` (`timestamptz`) vs `timestamp without time zone` behavior in Npgsql 6+.
3. **Query Performance & Safety:**
   - Use `.AsNoTracking()` for read-only queries and report projections.
   - Avoid N+1 queries inside `foreach` loops over employees/pay items — batch load by `employeeIds.Contains(x.EmployeeId)` (chunked if > 1000 items to avoid SQL parameter limits!).
4. **Migrations & Shared Tables:**
   - Never run `HRForte.DbTool` or destructive SQL against shared/staging/prod databases.
   - Check `hr-leave-module` TypeORM entities whenever modifying shared tables.
