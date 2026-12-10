---
name: unslop-refactor
description: Enforce Lauren Tan's Laziness Protocol and Matt Pocock / Karpathy YAGNI discipline. Prevents AI slop, over-engineering, duplicate helpers, and bloated diffs when implementing or refactoring code.
metadata:
  source: hrforte-core
---

# Unslop & Laziness Protocol

The best code is code you did not need to write. Keep every diff minimal, idiomatic, and tightly scoped to the task.

## Mandatory Rules
1. **Minimum Necessary Change:** Solve the exact problem with the smallest safe diff. Do not refactor, rename, or reformat untouched lines/files.
2. **Search Before Writing Helpers:**
   - In `hr-leave-module`: check `docs/code-map/index.md` and `src/common/` first.
   - In `hrf-back-dnc`: check `HRForte.Infra2` and `HRForte.Service2` helpers first.
   - In `time-tracker-api` / `hrforte-web-app`: check `src/common/` and `src/utils/` first.
   - Never duplicate an existing helper or silently import across unrelated modules.
3. **Ban Speculative Abstractions (YAGNI):**
   - Do not invent factories, base classes, feature flags, or generic wrappers for a single call site.
   - Follow the existing module's pattern (DDD / Composite / Hybrid / Legacy) — never migrate patterns unless explicitly asked.
4. **Preserve Safety Behavior:** When cleaning up code, preserve all existing error handling, logging (`HrfLoggerService` / Winston / ILogger), null checks, and edge-case guards.
5. **Kill AI Writing Tells & Redundant Comments:**
   - Delete comments that merely narrate what the next line does (`// increment counter`).
   - Keep comments ONLY for non-obvious business rules, statutory formulas, workarounds, or JSDoc on exported helpers.
   - Keep prose responses, PR descriptions, and plans direct, factual, and scannable.
6. **Dead Code Policy:** Flag dead code you spot in your report; do NOT silently delete unrelated dead code outside task scope.
