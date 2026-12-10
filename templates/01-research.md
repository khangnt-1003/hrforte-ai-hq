# 01 - Multi-Repo Research & Blast Radius

## Codebase Trace (Evidence Only)
_(List exact files, symbols, and call chains inspected across affected repos)_

### `hr-leave-module`
- Entrypoints / Services:
- Entities / Migrations / Queues:

### `hrf-back-dnc`
- Controllers / Services / PayrollRunners:
- Repositories / DI (`DepInject.cs`) / Feature Flags:

### `time-tracker-api`
- Modules / PG Entities / Mongo Schemas / RMQ-BullMQ:

### `hrforte-web-app`
- Modules / Hooks / API endpoints / i18n:

## Blast Radius Analysis
| Changed Symbol / Contract | Direct Callers | Indirect Side-Effects (Cache/Queue/Webhook/Report) | Risk Level |
|---|---|---|---|
| | | | |

## Cross-Repo Contracts
- Producer -> Consumer payload/schema shapes:
- Backward compatibility requirements during rolling deploy:

## Existing Tests & Verification Commands
- Commands that prove current behavior before changes:
