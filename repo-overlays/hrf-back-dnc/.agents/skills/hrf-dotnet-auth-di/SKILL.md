---
name: hrf-dotnet-auth-di
description: BaseController JWT/RBAC (GOLD to BRONZE), MOD_* constants, CompanyID repository scoping (IBasicRepositoryAsync2 vs IAppRepositoryAsync2), DepInject.cs registration and AES connection-string rules in hrf-back-dnc. Use when adding or changing a controller, endpoint, permission check, repository or service registration.
metadata:
  source: project
---

# hrf-back-dnc Auth, Multi-Tenant Scoping & DI Rules

## 1. Controllers & RBAC (`BaseController`)
- Every API controller MUST inherit `BaseController` (`HRForte.Api2/Controllers/BaseController.cs`) to keep JWT extraction (`_email`, `_role`, `_utcOffset`), Redis cache helpers, and `ApiLog` auditing intact.
- Set `_modName` using canonical `MOD_*` IDs from `HRForte.Infra2/Constants.cs` (e.g., `MOD_EMPLOYEE`, `MOD_PAYROLL`).
- Enforce explicit permission checks (`AllowView`, `AllowCreate`, `AllowEdit`, `AllowDelete`, `AllowFullAccess`) on every endpoint. Remember role hierarchy: **GOLD** (admin, bypasses checks) -> **PLATINUM** -> **SILVER** -> **BRONZE** (employee self-service).
- For `BRONZE` self-service endpoints, verify the requested resource belongs to the authenticated employee — never trust client-supplied `EmployeeId` alone!

## 2. Multi-Tenant Repository Selection
- **Company-scoped data:** Use `IBasicRepositoryAsync2<T>` (preferred for all new code) — automatically enforces `CompanyID` scoping.
- **Shared master tables (countries, currencies, statutory rates):** Use `IAppRepositoryAsync2<T>`.
- Never switch a company-scoped entity to an unscoped `AppDbContext` query without explicitly filtering `.Where(x => x.CompanyID == companyId)`.

## 3. Dependency Injection (`HRForte.Api2/DepInject.cs`)
- All services are registered as **Scoped** in `DepInject.cs` under domain static methods (`DIGeneralService`, `DIEmployee`, `DIPayroll`, `DISetup`, `DIOvertime`, `DIClaim`, `DILeave`, `DIImport`, `DITimesheet`, `DIApplication`, `DIReports`, `DIPITF`, `DIOctoPro`).
- Whenever adding a new interface/service, register it in the right `DI*` method immediately — missing DI throws runtime 500s that `dotnet build` will NOT catch!

## 4. Secrets & Encryption
- Connection strings in `appsettings*.json` are AES-encrypted (`DBSTRING_ENCRYPT_KEY`). NEVER commit plaintext connection strings or log decrypted secrets.
