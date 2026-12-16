---
name: unslop-refactor
description: Keep HRForte diffs minimal and idiomatic: smallest safe change, reuse existing helpers, no speculative abstractions, no narrating comments, no unrelated reformatting. Use when implementing or refactoring any code, and when reviewing a diff for bloat. For behaviour-preserving restructuring in hr-leave-module, its own `refactor` skill takes precedence.
metadata:
  source: ai-hq
---

# Minimal, idiomatic diffs

1. **Smallest safe change.** Do not rename, reformat or refactor lines and files the task does not need.
2. **Search before writing a helper.**
   - `hr-leave-module`: `docs/code-map/index.md`, `src/common/`.
   - `hrf-back-dnc`: `HRForte.Infra2`, `HRForte.Service2`.
   - `time-tracker-api`: `src/common/`, `src/libs/`. `hrforte-web-app`: `src/utils/`, `src/hooks/`, existing modules.
3. **No speculative abstractions.** No factory, base class, flag or generic wrapper for a single call site.
   Follow the module's existing pattern; do not migrate patterns unless asked.
4. **Keep safety behaviour.** Error handling, logging (`HrfLoggerService`, Winston, `ILogger`), null checks and guards stay.
5. **Comments explain why, not what.** Keep business rules, statutory formulas, workarounds; delete narration.
6. **Dead code:** report what you find outside scope; do not delete it silently.
7. **Lint autofix only on files you changed** (`yarn lint` in hr-leave-module rewrites files across the repo).
