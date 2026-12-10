---
name: dotnet-project-context
description: Solution architecture, project responsibilities, feature flags, databases, and build/test workflow for hrf-back-dnc (ASP.NET Core 6 HRForte Core API). Use before making any change in hrf-back-dnc.
metadata:
  source: project
---

# hrf-back-dnc Project Context

ASP.NET Core 6 monolith powering HRForte core HRM, 7-country statutory payroll (`VN`, `PH`, `MY`, `SG`, `HK`, `TH`, `KH`), and `OctoPro`.

## Solution Layout
- `HRForte.Api2` — Controllers (`BaseController`), Startup, `DepInject.cs`, `OctoPro` controllers.
- `HRForte.Model2` — EF Core `AppDbContext`, entities, DTOs, repository implementations.
- `HRForte.Service2` — Company-agnostic core HRM services + `OctoPro` services.
- `HRForte.Infra2` — `Constants.cs`, shared helpers, AES encryption utilities.
- `HRForte.Service.{Country}` — Country-specific `PayrollRunner{Country}` + statutory calculators + `*.Tests` (xUnit).
- `HRForte.Service.Generic` — Cross-country payroll services.
- `HRForte.TimetecCloud` / `HRForte.TimetecCore` — Timetec integration.
- `HRForte.DbTool` — CLI tool for PostgreSQL DB migrations.
- **Ignore legacy:** `HRForte.EF`, `HRForte.ApiEx` (`netcoreapp2.1`).

## Key Feature Flags (`appsettings.json -> AppConfiguration`)
- `Database`: `"PG"` or `"MSSQL"`
- `QuestPdfPayslip`: QuestPDF (new) vs iTextSharp (legacy)
- `NewYearEndTax`: new year-end tax calculation flow
- `Overtime2`: Overtime 2.0 module
- `mongo` / `redis` / `RedixPrefix`: MongoDB report storage & Redis caching/data protection

## Done Means
1. `dotnet build HRF3.sln` passes with 0 errors.
2. Affected `dotnet test <Project>.Tests.csproj` passes (and new xUnit tests added for modified payroll/statutory logic).
3. Any new service is registered in `HRForte.Api2/DepInject.cs`.
4. Cross-repo impacts on `hr-leave-module` / `hrforte-web-app` verified.
