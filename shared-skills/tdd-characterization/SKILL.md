---
name: tdd-characterization
description: Red-green-refactor for new logic and bug fixes, and characterization tests before changing untested legacy code (country payroll runners, statutory tax, leave accrual, time-entry math, payments, dynamic import). Use when implementing a fix or feature in business logic, or before editing code that has no tests.
metadata:
  source: ai-hq
---

# TDD and characterization tests

## Track A: new logic or bug fix
1. **Red:** a focused test that reproduces the bug or states the new behaviour. Run it and see it fail for the right reason.
2. **Green:** the smallest production change that passes it.
3. **Refactor** with tests green.
4. **Edges:** null/empty, 0, negative, cross-midnight UTC, bracket boundaries, other company's data.

## Track B: untested legacy code (characterize first)
1. Pin today's behaviour with representative inputs; it must **pass** on the current code.
2. Make the change; intended differences fail, everything else stays green.

## Where tests live (check before writing)
- `hr-leave-module`, `time-tracker-api`: Jest specs next to the code (`*.spec.ts`); run related ones with
  `council verify` (uses `jest --findRelatedTests`).
- `hrf-back-dnc`: xUnit projects `HRForte.Service.{Brazil,CostaRica,Ecuador,Hongkong,Indonesia,Malaysia,Philippines,
  Taiwan,Thailand}.Tests`, `HRForte.Service2.Tests`, `HRForte.Tests`. Vietnam, Singapore, Cambodia and Generic have
  **no test project**: characterize in the closest project or add one (ask the user first: it changes the solution).
- `hrforte-web-app`: Jest (`jest.config.js`, e.g. `src/modules/e-smart-time-new/__tests__`) for logic, Playwright
  (`e2e/`, `npm run e2e:<project>`) for flows. UI-only changes still need a live browser check.

## Hard bans
- Never mock the unit under test to force green.
- Never claim "all tests pass" after running one unrelated spec.
