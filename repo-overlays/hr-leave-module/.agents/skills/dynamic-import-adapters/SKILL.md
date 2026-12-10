---
name: dynamic-import-adapters
description: Architecture, validation, transaction batching, Excel parsing, and DNC schema cache rules for src/modules/dynamic-import/ in hr-leave-module. Use when adding or modifying import adapters, preview/execute flows, cross-check validations, or DNC schema synchronization.
metadata:
  source: project
---

# Dynamic Import Adapters & Transaction Rules

`src/modules/dynamic-import/` handles multi-module Excel imports (`employee`, `employee-contract`, `employee-compensation`, `employee-work`, `employee-dependent`, `employee-overtime`, `leave`, `claim`, `loan`, `payroll-timesheet`, `payroll-variation`, `time-entry`, `timesheet-adjustment`) and syncs schema metadata with `hrf-back-dnc`.

## Key Architecture Checkpoints
1. **Target Registration & Ordering:**
   - Every adapter MUST be registered in `import-target.registry.ts` and respect `constants/module-execution-order.constant.ts` (dependency order across multi-module imports).
   - Check `constants/canonical-fields.constant.ts`, `header-canonical-field-mapping.constant.ts`, and `required-headers.contant.ts` before adding new fields.
2. **DNC Schema Cache & Cross-Repo Contract:**
   - Changes touching `dnc-schema-cache.service.ts` or `queue/dynamic-import-dnc-schema-warm.consumer.ts` MUST be verified against `hrf-back-dnc` (load `cross-repo-contract`).
   - Respect `utils/dnc-schema-visibility.util.ts` and `utils/filter-headers-by-country-code.util.ts`.
3. **Excel & Data Hygiene:**
   - Reuse existing utils in `src/modules/dynamic-import/utils/`: `normalize-excel-value.util.ts`, `excel-serial-to-date.util.ts`, `excel-date-format.util.ts`, `empty-cached-formula-cells.util.ts`, `build-normalized-file.util.ts`.
   - Never assume Excel cells are plain strings — handle formula cells, serial dates, trailing spaces, and localized numbers.
4. **Transaction & Partial-Failure Safety:**
   - Respect `dynamic-import-transaction-status.enum.ts` and transaction gates (`dynamic-import-transaction-gates.spec.ts`).
   - Validate permissions via `services/dynamic-import-permission.helper.ts` and scope all queries by `companyId`.
   - Keep preview (`preview-data-report-snapshot.service.ts`) and execute paths consistent so users never import data different from what they previewed.
5. **Testing Standard:**
   - Follow existing unit test patterns (`*.adapter.spec.ts`, `dynamic-import-transaction-gates.spec.ts`). Always test: valid rows, missing required headers, invalid dates/formulas, cross-company isolation, and cross-check validation failures.
