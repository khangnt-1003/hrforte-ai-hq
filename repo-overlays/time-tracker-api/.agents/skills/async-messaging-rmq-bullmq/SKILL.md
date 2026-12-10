---
name: async-messaging-rmq-bullmq
description: Rules for RabbitMQ/AMQP messaging, BullMQ queues, and outbound webhooks (webhook-setting) in time-tracker-api, ensuring idempotency, retry safety, and contract compatibility with hr-leave-module.
metadata:
  source: project
---

# RabbitMQ, BullMQ & Webhook Reliability Rules

`time-tracker-api` integrates asynchronously with `hr-leave-module` and external consumers via **RabbitMQ (`amqplib` / `amqp-connection-manager`)**, **BullMQ (Redis)**, and **Webhooks (`webhook-setting`)**.

## 1. Message & Payload Contract Stability
- Load `cross-repo-contract` before changing ANY RabbitMQ exchange/routing key/queue name, BullMQ job name, or payload schema.
- Make schema changes additive (optional fields with defaults) so rolling deployments never crash consumers reading in-flight messages.

## 2. Idempotency & Retry Safety
- Both RabbitMQ (at-least-once delivery) and BullMQ retries WILL deliver duplicate messages during reconnects or transient failures.
- Every consumer MUST be idempotent: deduplicate using natural keys (`timeEntryId` + `version`/`updatedAt`, or explicit idempotency key) before mutating DB or emitting downstream events.
- Distinguish transient errors (network/DB timeout -> retry/nack with backoff) from permanent poison payloads (schema validation error -> log structured error & dead-letter, do NOT infinite-retry!).

## 3. Outbound Webhooks (`webhook-setting`)
- Never block HTTP request threads waiting on external webhook endpoints — enqueue delivery asynchronously with strict HTTP timeout.
- Validate target webhook URLs to prevent SSRF (block private/loopback/metadata IPs if user-configurable) and never log webhook signing secrets.
- Always acknowledge/clean up AMQP channels gracefully on shutdown (`OnModuleDestroy`).
