---
tags:
  - Planned work
search:
  boost: 0.25
---

# Node.js integrations

**Proposed roadmap.** These are candidates for the [0.16+ roadmap](../../ROADMAP.md#nodejs-integrations). The [published Node API](../NODE_API.md) remains the reference for current support. The phase numbers identify opportunities to reuse planned work. Each addition needs implementation and release approval.

Prioritize integrations that let developers reuse a compiled schema across tools, avoid materializing a whole input or keep a server responsive. Start with shared interfaces. Add framework or database packages only where a tested example cannot provide the required behavior.

| Priority | Earliest phase | Integration | First deliverable |
|---|---|---|---|
| 1 | 0.17 | [Standard Schema](#standard-schema) | One typed adapter used in tRPC and Hono on Node.js |
| 1 | 0.17 | [Worker threads](#worker-threads) | A bounded worker pool example for JSON and Arrow IPC requests |
| 1 | 0.18 | [Streams and async iterables](#streams-and-async-iterables) | A record validation sink for Node pipelines and a bridge for Web Streams |
| 2 | 0.18 | [Fastify and Express](#fastify-and-express) | Route-level examples for parsed records and raw JSON uploads |
| 2 | 0.19 | [PostgreSQL](#postgresql) | A cursor example that validates a query result in bounded batches |

## Standard Schema

Let an application pass one Licanius record model to a [tRPC procedure](https://trpc.io/docs/server/validators) or [Hono validation middleware](https://hono.dev/docs/guides/validation) without rewriting rules. Target [Standard Schema v1](https://standardschema.dev/schema) through an opt-in adapter. Scope the first version to strict single-record validation.

- Support a root builder or compiled plan. Check route support before accepting input. On success return the original record. Preserve the actual input key spelling in the output type, including aliases. Reject ambiguous mappings until they can be typed soundly. Keep shapes inferred from arbitrary contract bytes unknown.
- On failure emit bounded issues with fixed messages, declared field names and numeric indices only. At cap zero emit a generic failure without details. Keep the native report private to callers that need exact counts. Keep unsupported schemas and operational errors distinct from invalid records.
- **HTTP failures.** Supply a failure hook to [Hono’s Standard Schema validator](https://github.com/honojs/middleware/blob/main/packages/standard-validator/src/index.ts) that returns a response on every rejection. Falling through allows the default response to include submitted JSON. Use a tRPC error formatter with the same allowlist. Bound response bytes, issue count and path length. Omit submitted data, unknown keys, raw issues, causes and stacks from responses and application logs. Apply the same policy to parser errors and size limits.
- **Acceptance.** Use the installed tarball in a tRPC procedure and a Hono route on Node. Check inferred handler types, negative TypeScript cases, nested lists, aliases, extra keys, nulls, accessors, BigInt and cap zero. Send real invalid HTTP requests containing distinct sentinel passwords, tokens and unexpected nested keys, including oversized bodies. Assert one bounded failure response, no sentinel in the body, headers or captured logs and zero handler calls, even at cap zero. Compare the adapter with direct record validation. No implicit conversion, trusted access or browser support is assumed.

## Worker threads

Keep large validation calls off the request thread. Start with a runnable [Node worker pool](https://nodejs.org/api/worker_threads.html) example using the existing synchronous methods. Evaluate a packaged helper only after measuring the example.

- Load a portable contract once per worker and reuse its local plan. Submit bounded UTF-8 JSON or Arrow IPC byte views. Reject detached, shared or resizable storage before reading payloads. Bound workers and queue slots. Reserve a slot and the selected byte length against a combined queued and active byte limit before allocating.
- Snapshot exactly the selected range synchronously into an independent, right-sized, unpooled buffer before enqueueing, yielding or returning from submission. Retain no caller view or backing store. Transfer only the owned snapshot. Roll back admission on failure and release each reservation exactly once on queued cancellation, completed execution or confirmed worker termination.
- Define overload, deadline, abort, worker failure and shutdown behavior. Drop cancelled queued jobs before dispatch. If an active native call cannot be interrupted, discard its late result and keep its capacity charged until it finishes. Settle each request once.
- **Acceptance.** Match synchronous reports and thrown error codes, including BigInt fields, malformed input and exact-fit budgets. Saturate the pool, queue offset slices of pooled and very large buffers with sentinel bytes on each side, then mutate the source immediately after submission. Require the original report, exact snapshot length and intact caller storage. Test exact-fit and one-byte-short admission, rejection before copying, copy and dispatch failures, cancellation races and worker replacement. Verify all charges return to zero. Compare direct calls with a warm pool under concurrent load. Measure from submission through settlement, including snapshot and queue time. Record cold setup, copied bytes, throughput, p50/p99 latency, [event-loop delay](https://nodejs.org/api/perf_hooks.html#perf_hooksmonitoreventloopdelayoptions) and process RSS. Report where offloading costs more than it saves.

## Streams and async iterables

Build on the [one-pass records work](node-parity.md#closing-the-015-gaps). Support an async iterable of records, an object-mode Node readable and a Web readable through the [Node stream bridges](https://nodejs.org/docs/latest-v22.x/api/stream.html). Provide a validation sink usable with `stream.pipeline` and `AbortSignal`.

- Use one logical validation pass with global row numbers, counts, limits and a single capped prefix across chunks. Check support and reserve scratch before pulling. Respect downstream demand and bound in-flight rows and bytes. Own only the resources opened by the integration.
- **Acceptance.** Compare arbitrary chunking against the same dense array, including empty input, a bad row at a chunk boundary and a failure after the detail cap. Exercise slow producers, early exit, source errors and abort. Verify exactly-once cleanup and no final report after an interrupted pass. Measure time to completion and peak buffered bytes at fixed settings as input grows.
- Reuse the lifecycle for the already scheduled [0.21 CSV accepted-byte stream](csv-reader.md#nodejs-acceptance). Exercise Web Stream consumers and a slow writable with exact header and record bytes. Keep [JSON Lines](ndjson-reader.md) separately scheduled. Arbitrary byte chunks are not complete JSON documents.

## Fastify and Express

Show how to validate a request before running business logic. Use [Fastify’s validator compiler](https://fastify.dev/docs/latest/Reference/Validation-and-Serialization/) and route-scoped Express middleware for parsed records. Demonstrate an independent bulk upload route using a [Fastify buffer parser](https://fastify.dev/docs/latest/Reference/ContentTypeParser/) or [Express raw body middleware](https://github.com/expressjs/body-parser#bodyparserrawoptions).

- Compile once during route setup. Use checked record validation for already parsed objects. Send bounded, unparsed UTF-8 arrays to the JSON validator when exact integer tokens and duplicate-key detection matter. Do not reserialize parsed objects to recover lost tokens. Document the body limit and parser order for each route. Apply the [HTTP failure policy and sentinel tests](#standard-schema) to both frameworks.
- **Acceptance.** Execute real HTTP requests for valid, malformed, oversized, duplicate-key and late-invalid bodies. Test adjacent integers beyond the safe Number range on the raw route. Verify one response, no handler call on failure, no echoed input, JSON-safe exact counts and bounded errors. Keep configuration failures separate from client errors. Measure request-to-response latency including parsing and report mapping, and test a disconnected client.

## PostgreSQL

The 0.19 review concerns an early example. The [0.23 SQL phase](sql-reader.md#23c--installed-evidence-and-handoff) requires a cursor workflow that also forwards accepted records and reports rejected rows, independently of the earlier review.

Use [node-postgres cursors](https://node-postgres.com/apis/cursor) to validate a large ordered query result without collecting every row. Build on the async record path. Ship an example first, with the driver installed only by the example.

- Specify an explicit query order and fetch size. Document [driver type parsing](https://node-postgres.com/features/types) for `int8`, decimal, timestamp, null and binary values. Show strict rejection of mismatched host values and explicitly selected lossless mappings. Never silently narrow an integer or decimal to Number.
- **Acceptance.** Compare one-row, uneven and large fetches against the same ordered fixture. Verify global coordinates, one report cap and no fetch after cancellation. Test a failed fetch, early exit, cursor closure and return of an example-owned client to its pool. Measure query-to-report time, driver buffering and RSS against a materialized result. Keep ordered dataset rules limited to supported routes.

## Approval and evidence

At each [phase review](../../ROADMAP.md#nodejs-integrations), record which proposals to include, defer or drop and why. For an included proposal, identify the supported runtimes and dependency versions, public API or example, fixtures and performance controls. Add the selected checks to the phase plan. For a deferred proposal, name the missing prerequisite and when to revisit it.

Start with the [two 0.17 decisions](0.17.md#node-integration-decisions). The worker example can proceed independently of Standard Schema. In 0.18 the HTTP examples can use existing byte and record validation even if async records are deferred. The PostgreSQL example needs the async record path first. The existing one-pass records and CSV commitments stand independently of these proposals.

Apply [N1–N4](node-parity.md#required-checks-for-each-phase) and [U1–U9](../../ROADMAP.md#universal-gates-u1u9-every-phase) to approved work. Keep optional consumers out of the base dependency graph. Test a clean install without them, then exercise each supported integration with pinned versions and the exact installed tarball. Verify JavaScript examples, strict TypeScript and supported module formats. Keep the native addon on Node.js. Never imply edge or browser runtime support from a framework or Web Streams test.

Use independent fixtures as well as direct Licanius comparisons. Test and measure changed portable operations on both bindings. Measure host-specific integration overhead on Node with a matched local control and document the corresponding portable operation. Keep framework lifecycle tests in Node. Report managed workspace, queued and copied bytes, producer memory, retained output and sampled RSS separately. Record limitations and regressions before making any performance claim.
