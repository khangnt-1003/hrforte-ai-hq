---
name: tdd-characterization
description: Enforce Red-Green-Refactor TDD for new features/bugs and Characterization Tests before editing untested legacy code (especially hrf-back-dnc payroll runners and large legacy services). Combines Superpowers TDD + Lauren Tan discipline.
metadata:
  source: hrforte-core
---

# TDD & Legacy Characterization Testing

Never modify critical business logic (payroll, statutory tax, leave accrual, time-entry calculation, payment flows, dynamic import) without an automated safety net.

## Track A: New Logic or Bug Fixes (Strict Red -> Green -> Refactor)
1. **RED:** Write a focused unit test that reproduces the bug or specifies the new behavior. Run it and **observe it FAIL for the expected reason**.
2. **GREEN:** Write the minimal production code to make the test pass. Do not add unrelated changes.
3. **REFACTOR:** Clean up while keeping all tests green.
4. **EDGE CASES:** Add boundary cases (null/empty, 0, negative, cross-midnight UTC, tax bracket boundary, wrong `CompanyID`).

## Track B: Untested Legacy Code (Characterization First)
Especially critical for **`hrf-back-dnc`** (where most modules outside PH/TH tax are untested) and legacy services in `hr-leave-module` / `time-tracker-api`:
1. Before changing existing code, write a **Characterization Test** that pins down current observable behavior with real/representative inputs (following `HRForte.Service.Philippines.Tests` / `HRForte.Service.Thailand.Tests` in-memory stub patterns for .NET, or Jest unit specs for NestJS).
2. Run the characterization test and confirm it **PASSES** against current code.
3. Now apply your bugfix or refactor and prove intentional changes while confirming unchanged cases stay green.

## Track C: Frontend (`hrforte-web-app` — No Unit Test Runner)
- Do NOT invent fake Jest commands (`hrforte-web-app` has no test framework).
- Instead, define a concrete **Verification Script** (routes, user roles, input payloads, expected network calls, console-error check) and verify it live in the browser.

## Hard Ban
- Never mock away the exact unit under test just to force a green test.
- Never claim "all tests pass" after running only 1 unrelated spec.
