---
name: move-and-repoint
description: Safely move, rename, or retire files, modules, endpoints, or documentation while updating all active code imports, config paths, and living docs/wiki without touching historical archives. Inspired by Marc Taccolini.
metadata:
  source: hrforte-core
---

# Move & Repoint Safely

Renaming or moving code/docs breaks silent references (barrel exports, path aliases, Swagger docs, LLM Wiki links, scripts, CI workflows, DI registrations).

## Procedure
1. **Inventory All References First:** Search across the repo (and sibling HRForte repos if public endpoint/contract) for:
   - Code imports & barrel files (`index.ts`)
   - Path aliases (`tsconfig.json`, `webpack.resolver.config.js`, `.csproj` includes/excludes)
   - DI registrations (`DepInject.cs`, NestJS `@Module` providers/exports)
   - Living docs (`AGENTS.md`, `CLAUDE.md`, `docs/modules/`, `docs/code-map/`, skills)
   - Scripts & CI/CD (`.github/workflows/`, `package.json` scripts, `Dockerfile`)
2. **Distinguish Active vs. Historical:**
   - **Update:** All active code, configs, `AGENTS.md`, active `docs/modules/` & wiki pages.
   - **Do NOT rewrite:** `CHANGELOG.md`, archived completed plans, or past migration files (unless explicitly instructed).
3. **Execute Move & Repoint:** Use `git mv` where possible to preserve git history, then update all active references in one coherent changeset.
4. **Verify Zero Broken Links/Imports:**
   - NestJS: `yarn ts:check`, `yarn check:no-cycle`, `yarn lint` (and `yarn code-map` in `hr-leave-module`).
   - .NET: `dotnet build HRF3.sln`.
   - Web App: `npm run typecheck`, `npm run lint`.
   - Re-grep for the old path/symbol to confirm zero stale active hits remain.
