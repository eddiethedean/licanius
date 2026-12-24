---
tags:
  - Planned work
search:
  boost: 0.25
---

# Python and Node.js feature parity from 0.16

**Planned work.** The [0.15 Node API](../NODE_API.md) is the shipped baseline. The [roadmap](../../ROADMAP.md#nodejs-parity-from-016) schedules the changes below, starting with [full portable parity](0.16.md). Implementation, candidate evidence and publication approval are pending for every phase.

A developer should be able to define a portable rule in either language and get the same decision, findings and requested logical output on equivalent input. Share the Rust implementation of parsing, rules, plans and diagnostics. Let each binding handle its own types, ownership and I/O. Preserve the immutable JavaScript and TypeScript builders and strict defaults.

The [Node.js integration proposals](node-integrations.md) cover runtime-specific work such as worker pools, streaming and framework adapters. Review them separately when scoping each phase. New portable semantics introduced by an integration still require a Python counterpart.

## 0.15 capability matrix

Use the [Python API](../API.md), [Python reader matrix](../guide/INPUTS.md), [Node API](../NODE_API.md) and [0.15 transport matrix](0.15.md#routes-and-supported-layouts) as the versioned references for these operation families. Before 0.16 implementation, expand each row into tested combinations under N1. Keep a separate result for each binding for the 0.15 baseline.

| Operation | Python 0.15.0 | Node.js 0.15.0 | 0.16 gate |
|---|---|---|---|
| Author and exchange | Model declarations, compile, export and load v1 | Immutable builders for common scalars, objects, lists, aliases and refinements. Compile and load v1 | 16A full builder catalog, binding options and export |
| Preflight | Schema inspection, support checks, Arrow schema checks and workspace estimates | Validation checks support internally | 16A public checks and estimates, 16C Arrow metadata |
| Strict Arrow | C Data batches and streams, including eligible encoded, temporal and decimal layouts | IPC and a narrower Arrow JS table subset. Loaded contracts can apply predicates, ordered rules and projection | 16C match logical results and test transport limits separately |
| Records | Single dictionary, batches and one-pass readers | Checked single object or dense array, optional trusted access, BigInt for 64-bit integers | 16B sessions, one-pass input and remaining supported host domains. Keep trusted access Node-specific. |
| Columns | Equal-length columns, nested cells, conversion, predicates, summaries and embedded JSON with route restrictions | No columns entry point | 16B base reader and output, 16D predicates, summaries and embedded JSON |
| JSON array | UTF-8 bytes, including nullable binary declarations | UTF-8 byte views or well-formed strings. Binary declarations return `json_binary` | 16B binary declaration behavior and remaining supported scalar domains |
| Explicit conversion and owned normalization | Eligible Arrow text columns, records, columns and JSON | Strict validation only | 16B records, columns and JSON, 16C Arrow |
| Predicates and ordered rules | Row and item predicates across readers. Ordered datasets on Arrow only | Arrow execution via loaded contracts. No record or JSON predicates | 16D predicates across eligible routes. Retain the Arrow restriction for ordered rules. |
| Opt-in grouped summaries | Eligible Arrow, records and columns. JSON returns `json_summary` | Eligible Arrow, records **and JSON** | 16D Python JSON and Node columns. Preserve Node JSON and extend to normalization. |
| Embedded decoding | Selected JSON payloads in records and columns, without summaries | No embedded decoder | 16D records and columns. Embedded summaries remain [unscheduled](exact-summaries.md). |
| Reports and execution | Exact counts, capped findings, escalation and execution statistics on supported routes | Exact BigInt counts and positions, capped findings, unsupported reports and thrown operational errors | 16D report helpers, statistics and documented worker controls |
| Input and resource limits | Reader-specific row, batch, workspace and output limits | [Fixed input limits](../NODE_API.md#fixed-input-limits), transport, row and workspace ceilings | 16E test each host boundary and output accounting |

**JSON regression fixtures.** Load the same Python-exported v1 bytes in both 0.15.0 packages. Retain these outcomes alongside the common success and failure cases.

- For nullable binary `x` with summaries off, Python accepts `[{"x":null}]` and reports one `type_mismatch` at row 0 for `[{"x":"b"}]`. Node returns `unsupported` with `json_binary` before parsing either input. In 16B require the Python outcomes on both bindings, including atomic normalization. Do not decode strings implicitly. A malformed document must raise a parse error once the plan is supported.
- For required Int32 `x` with summaries on and detail cap zero, Python returns `unsupported` with `json_summary` before reading. Node accepts `[{"x":2}]` with an empty summary. For `[{"x":1.0}]` it reports one `type_mismatch` in group `x` and retains no details. In 16D require both results for validation and normalization on both bindings. Verify summary totals, duplicate keys, late failures and disabled summaries independently.

## Closing the 0.15 gaps

All rows are required for one 0.16 release. Intermediate unsupported cases protect callers while the reader and rule work is in progress. Only combinations explicitly excluded on both bindings or documented host boundaries can remain unsupported at 16E.

| Gate | Deliverable | Acceptance example |
|---|---|---|
| 16A | Export compiled contracts from Node. Add builders for inherited Arrow scalar declarations, including temporal, interval and decimal parameters, and for aliases, alternate input names, projection and exclusions. Expose schema inspection, operation support checks, Arrow schema checks and workspace estimates. | Load the original 14B contract, re-export it and load it in Python. Independently author the same model in Node. Preserve the adjacent UInt64 IDs above the safe integer limit, field order and nested paths. Report a wrong physical width before scanning values. Test estimates against actual reservations for each operation without consuming a one-pass source. |
| 16B | Add [columns](columns-reader.md) for equal-length arrays with aliases, scalar rules and supported nested cells. Reject column predicates, summary requests and embedded formats before reading cells until 16D. Add opt-in conversion and atomic normalization on single records, batches, columns and JSON. Cover the inherited logical scalar domains, including lossless decimal and temporal values where Python accepts them. | Transpose a record fixture and match reports and normalized values. Reject unequal lengths even for ignored columns. Distinguish a missing field from a nullable field. Check aliases, exact integers, nested output, row and output-byte ceilings and a bad last row. |
| 16B | Match [reader session](../API.md#reader-sessions) behavior for reusable inputs and one-pass records. Support bounded record iteration and retain the array entry point. | Verify that support checks leave the iterator untouched. Compare array and iterator results, including early exit, a throwing producer, exhaustion and exactly-once cleanup. |
| 16C | Add explicit Arrow conversion and atomic normalized output for the [Python conversion matrix](../guide/COERCION.md) on released offset layouts. Keep strict validation available without materialization. | Compare both offset widths with the same tokens. Check exact typed results, rounding boundaries, nulls and late failures. Verify output ownership after source release and count transport copies separately. |
| 16D | Exercise the 16A builders for inherited encodings, [row and item predicates](../guide/PREDICATES.md) and [ordered dataset rules](../guide/DATASETS.md). Enable predicates and exact summaries on eligible columns. Add Python opt-in JSON summaries. Keep ordered rules Arrow-only. | Replay 16B columns with row and item predicates in strict mode and after successful conversion. Check capped summaries and discard output on a late failure. Test a group spanning empty Arrow batches and final flush. Verify that a trusted scan cannot skip a rule. Exercise predicates on records, columns, JSON and eligible Arrow routes, including a failed operand conversion. |
| 16D | Match [report and issue](../API.md#reports-and-issues) behavior, including failure escalation and execution statistics. Document supported worker controls and any runtime restrictions. | Check valid, metadata, data and unsupported outcomes. Keep the original report on escalation, omit input values and compare counts and ordered details across supported worker counts. |
| 16D | Enable embedded JSON on records and columns. Keep summary requests on these plans explicitly unsupported. Complete the audit of the [portable catalog](portable-contract-v1.md) against the cumulative builder and operation matrix. | Replay the rejected columns fixture from 16B with valid and malformed payloads. Exercise invalid inner text, depth and decoded-size limits, nested paths and atomic discard. Require a positive and negative fixture for every portable declaration. |
| 16E | Qualify every capability using the installed artifacts and [N1–N4](#required-checks-for-each-phase). | Upgrade from 0.15.0. Verify both directions of exchange and every portable operation with no unresolved differences. Record separate evidence for each host boundary. |

Carry these checks forward with every [later phase](../../ROADMAP.md#release-sequence). Include both bindings from the first declaration through installed operation tests. Apply the same requirements to [CSV in 0.21](csv-reader.md#nodejs-acceptance) and all three [Variant forms in 0.22](../../ROADMAP.md#0220--parquet-variant).

Freeze exact host representations and signatures in the relevant phase plan before implementation. An Arrow-only layout does not imply a new JavaScript record representation. Preserve precision, scale, units and timezone labels. Do not round through JavaScript Number or Date when they cannot represent a value exactly. Model unsupported host combinations explicitly. No new conversion grammar, implicit conversion or default-on normalization is authorized here.

## Required checks for each phase

### N1 — scope and declarations

Before starting 0.16, reconcile the [capability matrix](#015-capability-matrix) with both installed 0.15.0 packages. Cover each reader, declaration, option combination and limit, including defaults and preflight precedence. Record independent expected and observed outcomes on both sides, including absent APIs, unsupported reasons and host boundaries. Any untested or unassigned difference blocks implementation. For later phases, start from the previous release’s support matrix. For every added or changed type, rule, option, reader, report field or output mode, record the Python operation, Node builder and method, TypeScript type, portable representation, supported inputs, and any host-specific boundary. Include changed defaults, deprecations and fixes to shared behavior. Assign inherited portable gaps to 16A–D and verify closure at 16E.

Require equivalent JavaScript and TypeScript authoring for new portable declarations. Loading Python bytes alone is insufficient. Compare direct builders, compiled plans and contracts exchanged in both directions. For equivalent declarations with the same model name and field order, require identical canonical exports in the same format version. Keep the original [14B fixture](0.14.md#shared-order-fixture) immutable. Test older supported artifacts and explicit rejection of unknown versions, tags and options. Decide version compatibility before adding any declaration that changes the wire format.

### N2 — behavior and ownership

Use independent expected results on installed wheels and the installed npm tarball. For jointly supported operations and all capabilities due this phase, compare acceptance, stage, rows examined, exact counts, summaries and the ordered prefix of codes, fields, logical paths and row positions at caps 0, 1, 100 and above the total. Keep Node counts and row positions exact with BigInt. Verify malformed input, unsupported plans before source access, strict and opt-in paths, source immutability and cleanup. For normalization, compare logical values, names, output order and types. A late failure exposes no partial normalized output.

Keep the 0.15 differences as version-specific controls. At 16E require matching outcomes for every portable capability, preserving the stronger behavior on each side. Never narrow existing support to obtain a match.

Exercise checked and trusted records, JSON bytes, IPC and supported Arrow JS tables separately. Include columns and CSV as they ship. Check trusted results against checked results on eligible inputs, with a correct fallback when specialization is unavailable. A table producer gap needs a tested native alternative such as IPC and an explicit unsupported case. Do not silently flatten, decode or coerce a layout to claim coverage.

### N3 — installed packages and performance

Run ESM and CommonJS examples, strict TypeScript inference and negative type tests against the packed declarations. Verify the declared Node and OS matrix, upgrades from the previous release and clean installations both with and without the optional Arrow JS peer. Keep non-table operations usable without the peer. Check retained plan reuse, exact-fit and one-byte-short reservations, bounded scratch, input lifetimes and output accounting on each binding.

Run each portable [phase workload](../../ROADMAP.md#planning-and-evidence-for-remaining-phases) on both bindings. Measure a host-only integration on its runtime with a matched local control. Document the boundary and test any changed portable operation on both bindings. Recheck affected existing routes against the previous published version of that binding. Keep new routes separate from regressions. Include preparation required inside the public call, with independent correctness checks, raw samples and separate managed, producer, output and RSS measurements. Apply [U4 and U6](../PERFORMANCE.md#measurement-protocol) without comparing unlike workflows.

### N4 — release decision

In the release record, identify the candidate commit, package versions and hashes. Include one row per changed capability using the following template.

| Feature and operation | Python route | Node builder, type and route | Fixture and expected result | Environment, command and evidence | Status or approved exception |
|---|---|---|---|---|---|
| _Phase and feature_ | _Installed adapter_ | _Installed tarball_ | _Independent oracle_ | _Run and artifact links_ | Pending |

Update the root and npm READMEs, guides, API references, migration notes, support tables and release notes. Run the [coordinated distribution checks](../RELEASING.md#planned-npm-release-gates) for every phase, including CSV. Verify the exact public packages after authorized publication.

A regression, unresolved portable gap, failed comparison or missing evidence blocks approval. A host-specific integration such as pandas, a Python import path or a Node stream needs a documented rationale, the equivalent portable operation and tests of the boundary. A missing portable operation cannot be classified as host-specific. Deferring one requires a maintainer-approved roadmap change with a target phase and an explicit unsupported result in the interim.
