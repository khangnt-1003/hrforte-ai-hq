---
name: move-and-repoint
description: Move, rename or retire files, modules, endpoints or docs and update every live reference (imports, barrels, path aliases, DI registration, scripts, CI, living docs) without rewriting history. Use when the user asks to move, rename, split or delete a file/module/endpoint/doc page.
metadata:
  source: ai-hq
---

# Move and repoint safely

## 1. Inventory references first
Run `council blast <old-path-or-symbol>` and also search for:
- imports and barrel files (`index.ts`), path aliases (`tsconfig.json`, webpack resolver config, `.csproj` includes)
- DI registration (`HRForte.Api2/DepInject.cs`, NestJS `@Module` providers/exports)
- living docs (`AGENTS.md`, `CLAUDE.md`, `docs/`, skills), scripts and CI (`.github/workflows/`, `package.json`, `Dockerfile`)

## 2. Active vs historical
Update active code, config and living docs. Do **not** rewrite `CHANGELOG.md`, archived plans or past migrations.

## 3. Move
Use `git mv` to keep history, then update every active reference in the same change.

## 4. Prove zero broken references
- `council verify --repos <repo>` (type check, lint, cycles, related tests).
- Search again for the old path/symbol: zero active hits.
