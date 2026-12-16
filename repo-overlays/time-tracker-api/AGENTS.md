# AGENTS.md

Instructions for AI coding agents working on **time-tracker-api** (**HRForte E-Smart Time API** — NestJS 10, TypeScript, TypeORM PostgreSQL + Mongoose MongoDB, BullMQ, Redis, RabbitMQ/AMQP, AWS S3).

See also [`README.md`](./README.md), [`GUIDELINE.md`](./GUIDELINE.md), and [`FOLDER_STRUCTURE.MD`](./FOLDER_STRUCTURE.MD).

## Commands

```bash
yarn start:dev              # dev server (sets TZ=UTC — required)
yarn build                  # nest build: DELETES and rebuilds dist/ (deleteOutDir) - not a verify step
yarn tsc --noEmit --incremental false -p tsconfig.json   # type check without touching dist/ or tsbuildinfo
yarn lint                   # eslint --fix (REWRITES files): for checks use `yarn eslint <files>` or council verify
yarn check:no-cycle         # madge circular dependency check
yarn test [path|-t name]    # Jest unit tests
yarn migration:create       # TypeORM migration scaffolder
../_ai-hq/scripts/council.sh verify --repos time-tracker-api   # non-mutating typecheck/lint/cycle/related tests
```

## Architecture Snapshot

- **Framework:** NestJS 10 (`src/main.ts` -> `src/app.module.ts`), modular layout under `src/modules/` (55+ modules: `time-entry`, `approval`, `employee`, `project`, `activity`, `location`, `ownership-checker`, `role-permission`, `individual-permission`, `webhook-setting`, `audit-log-queue`, etc.).
- **Dual Storage:** PostgreSQL (TypeORM) for transactional entities + MongoDB (Mongoose) for flexible/audit/logging schemas.
- **Messaging & Queues:** Redis + BullMQ (`@nestjs/bullmq`) + RabbitMQ (`amqplib` / `amqp-connection-manager`) + Webhooks (`webhook-setting`).
- **Logging & Security:** `nest-winston` (no `console.*`), `helmet`, `@nestjs/throttler` with Redis storage, Passport JWT + API keys (`api-key`, `company-api-key`, `user-api-key`).

## Non-Negotiable Rules

1. **Always `TZ=UTC`:** Never rely on local server timezone for clock-in/clock-out, schedule logs, or cross-midnight shift math.
2. **RBAC & Ownership:** Protect every route with Auth + permission/ownership checks (`ownership-checker`, `role-permission`, `individual-permission`) and scope all queries by `companyId`.
3. **Dual-Storage Integrity:** Know whether data lives in PostgreSQL (TypeORM) or MongoDB (Mongoose); handle cross-store writes idempotently without leaving orphan state.
4. **Audit Trails:** Mutations to `time-entry`, `employee`, `group`, and `project` must preserve their audit trails (`*-audit` modules / `audit-log-queue`).
5. **Cross-Repo Sync:** Any change to time-entry DTOs, webhooks, or RabbitMQ/BullMQ payloads synced with `hr-leave-module` or consumed by `hrforte-web-app` MUST pass `cross-repo-contract`.
6. **Zero Circular Imports:** Run `yarn check:no-cycle` whenever imports or module exports change.

## Load These Skills When Relevant

| Task | Skill |
|---|---|
| Repo conventions, structure, build/lint commands | `est-project-context` |
| PostgreSQL (TypeORM) vs MongoDB (Mongoose) queries/writes | `dual-storage-pg-mongo` |
| Clock-in/out, `TZ=UTC`, cross-midnight shifts, `geolib` GPS, audits | `time-tracking-utc-gps` |
| RabbitMQ/AMQP, BullMQ queues, webhooks, idempotency | `async-messaging-rmq-bullmq` |
| `ownership-checker`, RBAC, API keys, throttling | `est-rbac-ownership` |
| Multi-model council, impact analysis, review, safety | `council`, `blast-radius`, `tdd-characterization`, `verify-runtime`, `adversarial-review`, `safety-guardrails`, `cross-repo-contract` |

## House rule
Shipping follows the autonomy policy (`../_ai-hq/config/repos.json` "autonomy"): commit, push of feature/release branches, PR creation and deploys to `deployment/dev|mia|map-stag` run without asking; report them afterwards. Ask the user when a deploy can change existing behaviour (check with `../_ai-hq/scripts/council.sh risk --path .`), for AI-resolved conflicts, force push, PR merge, migrations and other environments. Deploy is one-way: release branch -> `deployment/*`; after deploying, check out the release branch again (never leave the repo on `deployment/*`).
