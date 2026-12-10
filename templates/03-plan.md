# 03 - Approved Implementation Plan

- **Human Gate #1 Status:** `PENDING_APPROVAL` _(change to `APPROVED` after user confirmation)_
- **Target Branch:** `<RELEASE_BRANCH>`

## Execution Order (Dependency-Safe)
1. Schema / Contract changes (backward-compatible first)
2. Backend services + tests
3. Frontend integration + browser QA

## Per-Repo Checklist

### `hr-leave-module`
- [ ] Step 1: _(exact file + change)_
- [ ] Tests: _(exact spec path)_
- [ ] Verify: `yarn ts:check`, `yarn lint`, `yarn check:no-cycle`, `yarn test <spec>`

### `hrf-back-dnc`
- [ ] Step 1: _(exact file + change + `DepInject.cs` if new service)_
- [ ] Tests: _(xUnit project & test case)_
- [ ] Verify: `dotnet build HRF3.sln`, `dotnet test <test-project>`

### `time-tracker-api`
- [ ] Step 1: _(exact file + change)_
- [ ] Verify: `yarn lint`, `yarn check:no-cycle`, `yarn test <spec>`

### `hrforte-web-app`
- [ ] Step 1: _(exact file + change)_
- [ ] Verify: `npm run typecheck`, `npm run lint`, `npm run build:dev`, Browser QA flow

## Rollback Plan
- Migration `down()` verified on PG & MSSQL?
- Feature flag / safe revert steps:
