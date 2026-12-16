# AGENTS.md

Instructions for AI coding agents working on **hrf-back-dnc** (HRForte Core API — ASP.NET Core 6 / C#).
See also [`CLAUDE.md`](./CLAUDE.md) for detailed architecture and feature flag notes.

## Commands

```bash
# Build full solution
dotnet build HRF3.sln

# Run main API
dotnet run --project HRForte.Api2/HRForte.Api.csproj

# Run the xUnit projects that cover what you changed (council picks them for you)
../_ai-hq/scripts/council.sh verify --repos hrf-back-dnc
# Or one project by hand, e.g.
dotnet test HRForte.Service.Philippines.Tests/HRForte.Service.Philippines.Tests.csproj
```

Test projects: `HRForte.Service.{Brazil,CostaRica,Ecuador,Hongkong,Indonesia,Malaysia,Philippines,Taiwan,Thailand}.Tests`,
`HRForte.Service2.Tests`, `HRForte.Tests`. No test project yet: Vietnam, Cambodia, Generic.

## Architecture & Module Map

```text
Controller (HRForte.Api2)
  -> Service (HRForte.Service2 or HRForte.Service.{Country} or HRForte.Service.Generic)
  -> Repository (HRForte.Model2/Repositories)
  -> AppDbContext (EF Core: PostgreSQL OR MSSQL) + Redis + MongoDB
```

- **Do NOT touch legacy/unused projects:** `HRForte.EF` and `HRForte.ApiEx` (`netcoreapp2.1`).
- **DI Wiring:** Every new service MUST be registered as **Scoped** in `HRForte.Api2/DepInject.cs` under the matching `DI*` method.
- **Repositories:** Prefer the `2` suffix interfaces (`IBasicRepositoryAsync2<T>` for `CompanyID`-scoped entities; `IAppRepositoryAsync2<T>` for shared master tables).
- **Constants:** `HRForte.Infra2/Constants.cs` is the canonical source for status codes (`STATUS_DRAFT=0..STATUS_LOCK=9`), `MOD_*` IDs, country codes, and pay element types.

## Non-Negotiable Rules

1. **Dual-DB (PostgreSQL + MSSQL):** Controlled by `AppConfiguration:Database` (`"PG"` or `"MSSQL"`). Never hardcode single-DB SQL syntax.
2. **Multi-Tenant Security:** Every company-scoped query MUST enforce `CompanyID`. Controllers MUST extend `BaseController` and check `AllowView`/`AllowCreate`/`AllowEdit`/`AllowDelete`/`AllowFullAccess` with `_modName`.
3. **Encrypted Connection Strings:** Connection strings in `appsettings*.json` are AES-encrypted (`DBSTRING_ENCRYPT_KEY`). NEVER store or log plaintext connection strings.
4. **Payroll Math Safety:** Coverage is partial and Vietnam, Cambodia and Generic have no test project. Write an xUnit **characterization test** before modifying statutory/payroll calculation logic (`payroll-statutory-math`). Active runners are `PayrollRunner{CC}2.cs`/`PayrollRunner{CC}.cs`; files under `_Excluded/` are legacy and not compiled.
5. **Multi-Repo Contracts:** When changing DTOs, status codes, or shared DB tables used by `hr-leave-module` (e.g., Dynamic Import DNC schema) or `hrforte-web-app`, load `cross-repo-contract`.

## Load These Skills When Relevant

| Task | Skill |
|---|---|
| Solution layout, conventions, feature flags | `dotnet-project-context` |
| EF Core queries, `HRForte.DbTool`, PG/MSSQL compatibility | `efcore-cross-db-pg-mssql` |
| Country payroll runners & statutory tax/OT math | `payroll-statutory-math` |
| `BaseController`, RBAC (`GOLD..BRONZE`), `DepInject.cs`, repos | `hrf-dotnet-auth-di` |
| Payslip / report PDF rendering (QuestPDF vs iTextSharp) | `pdf-reporting-questpdf` |
| Multi-model council, impact analysis, review, safety | `council`, `blast-radius`, `tdd-characterization`, `verify-runtime`, `adversarial-review`, `safety-guardrails`, `cross-repo-contract` |

## House rule
Shipping follows the autonomy policy (`../_ai-hq/config/repos.json` "autonomy"): commit, push of feature/release branches, PR creation and deploys to `deployment/dev|mia|map-stag` run without asking; report them afterwards. Ask the user when a deploy can change existing behaviour (check with `../_ai-hq/scripts/council.sh risk --path .`), for AI-resolved conflicts, force push, PR merge, migrations and other environments. Deploy is one-way: release branch -> `deployment/*`.
