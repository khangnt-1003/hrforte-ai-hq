---
name: dotnet-project-context
description: Solution layout, project responsibilities, feature flags, databases and build/test workflow of hrf-back-dnc (ASP.NET Core 6 HRForte Core API). Use before making any change in hrf-back-dnc or when you need to know which project or test suite owns a piece of code.
metadata:
  source: project
---

# hrf-back-dnc Project Context

ASP.NET Core 6 monolith powering HRForte core HRM, statutory payroll for 12 countries (`BR`, `KH`, `CR`, `EC`, `HK`, `ID`, `MY`, `PH`, `SG`, `TW`, `TH`, `VN`) plus `Generic`, and `OctoPro`.

## Solution Layout
- `HRForte.Api2` — Controllers (`BaseController`), Startup, `DepInject.cs`, `OctoPro` controllers.
- `HRForte.Model2` — EF Core `AppDbContext`, entities, DTOs, repository implementations.
- `HRForte.Service2` — Company-agnostic core HRM services + `OctoPro` services.
- `HRForte.Infra2` — `Constants.cs`, shared helpers, AES encryption utilities.
- `HRForte.Service.{Country}` — country `Payroll/PayrollRunner{CC}2.cs` (or `PayrollRunner{CC}.cs` for BR/CR/EC/HK/ID/TW/TH) + statutory calculators. `_Excluded/` folders hold legacy runners that are not compiled.
- `HRForte.Service.{Country}.Tests`, `HRForte.Service2.Tests`, `HRForte.Tests` — xUnit. Vietnam, Cambodia and Generic have no test project.
- `HRForte.Service.Generic` — Cross-country payroll services.
- `HRForte.Worker` — background worker (`PayrollComputeWorker`, `CompanyDataCloneWorker`, own `Dockerfile`); `HRForte.Service.Bootstrap` — `PayrollComputeRegistration` (DI wiring of the country payroll services for the worker). Both are covered by `HRForte.Tests`.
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
2. `council verify --repos hrf-back-dnc` passes: it runs the `*.Tests` projects matching the changed projects (new xUnit tests added for modified payroll/statutory logic).
3. Any new service is registered in `HRForte.Api2/DepInject.cs`.
4. Cross-repo impacts on `hr-leave-module` / `hrforte-web-app` verified.
