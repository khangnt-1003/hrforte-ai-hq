---
name: verify-runtime
description: Evidence-based verification across all HRForte repos (hr-leave-module, hrf-back-dnc, time-tracker-api, hrforte-web-app). Enforces Lauren Tan's "Evidence Before Confidence" — real build, lint, tests, exit codes, and browser QA before declaring done.
metadata:
  source: hrforte-core
---

# Runtime & Evidence-Based Verification

Green build != working product. Never claim a task is done without running the real verification commands for every touched repo and inspecting full output + exit codes.

## Per-Repo Verification Matrix

### 1. `hr-leave-module` (NestJS 11)
```powershell
yarn ts:check
yarn lint
yarn check:no-cycle   # required whenever imports changed
yarn test <affected-spec-paths>
```
- If migration added: verify PG + MSSQL compatibility and `down()` rollback.

### 2. `hrf-back-dnc` (.NET 6)
```powershell
dotnet build HRF3.sln
dotnet test HRForte.Service.Philippines.Tests/HRForte.Service.Philippines.Tests.csproj
dotnet test HRForte.Service.Thailand.Tests/HRForte.Service.Thailand.Tests.csproj
# Plus any other affected *.Tests project
```
- If new service added: verify registration in `HRForte.Api2/DepInject.cs`.

### 3. `time-tracker-api` (`e-smart-time-api`, NestJS 10)
```powershell
yarn build
yarn lint
yarn check:no-cycle
yarn test <affected-spec-paths>
```

### 4. `hrforte-web-app` (React 16 + Webpack 5)
```powershell
npm run typecheck
npm run lint
npm run build:dev
```
- **Mandatory Browser QA:** Because `hrforte-web-app` has no unit test framework, verify affected UI screens live in the browser (happy path, error/empty state, zero console errors, valid API payloads).

## Red Flags (STOP if You Catch Yourself Doing Any of These)
- Saying "should work", "probably passes", or "looks good" without executing verification.
- Skipping exit code checks or truncating failure logs.
- Testing only the happy path while skipping null/empty/cross-tenant/timezone edge cases.
- Fixing lint/type errors by silencing rules (`@ts-ignore`, `eslint-disable`, `any`) without justification.
