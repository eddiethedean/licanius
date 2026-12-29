---
tags:
  - Planned work
search:
  boost: 0.25
---

# Python and Node.js feature parity from 0.16

**Published baseline.** [0.16.0](../releases/0.16.0.md#qualification-matrix) shipped bidirectional contract exchange and normalization. The [roadmap](../../ROADMAP.md#nodejs-parity-from-016) applies the checks below to future releases.

A developer should be able to define a portable rule in either language and get the same decision, findings and requested logical output on equivalent input. Share the Rust implementation of parsing, rules, plans and diagnostics. Let each binding handle its own types, ownership and I/O. Preserve the immutable JavaScript and TypeScript builders and strict defaults.

The [Node.js integration proposals](node-integrations.md) cover runtime-specific work such as worker pools, streaming and framework adapters. Review them separately when scoping each phase. New portable semantics introduced by an integration still require a Python counterpart.

## 0.15 capability matrix

Use the [Python API](../API.md), [Python reader matrix](../guide/INPUTS.md), [Node API](../NODE_API.md) and [0.15 transport matrix](0.15.md#routes-and-supported-layouts) as the versioned references for these operation families. Before 0.16 implementation, expand each row into tested combinations under N1. Keep [baseline and candidate results](0.16.md#baseline-and-candidate-records) separate for each binding.

| Operation | Python 0.15.0 | Node.js 0.15.0 | 0.16 gate |
|---|---|---|---|
| Author and exchange | Model declarations, compile, export and load v1 | Immutable builders for common scalars, objects, lists, aliases and refinements. Compile and load v1 | 16A ordered declarations, complete builders, binding options and lossless export |
| Preflight | Schema inspection, support checks, Arrow schema checks and workspace estimates | Validation checks support internally | 16A [estimate guarantees](#workspace-estimates), 16C Arrow metadata |
| Strict Arrow | C Data batches and streams, including eligible encoded, temporal and decimal layouts | IPC and a narrower Arrow JS table subset. Loaded contracts can apply predicates, ordered rules and projection | 16C match logical results and test transport limits separately |
| Records | Single dictionary, batches and one-pass readers | Checked single object or dense array, optional trusted access, BigInt for 64-bit integers | 16B sessions, one-pass input and [host numeric mappings](#numeric-inputs). Keep trusted access Node-specific. |
| Columns | Equal-length columns, nested cells, conversion, predicates, summaries and embedded JSON with route restrictions | No columns entry point | 16B base reader and output, 16D predicates, summaries and embedded JSON |
| JSON array | UTF-8 bytes, including nullable binary declarations | UTF-8 byte views or well-formed strings. Binary declarations return `json_binary` | 16B binary declaration behavior and remaining supported scalar domains |
| Explicit conversion and owned normalization | Eligible Arrow text columns, records, columns and JSON | Strict validation only | 16B records, columns and JSON, 16C Arrow |
| Predicates and ordered rules | Row and item predicates across readers. Ordered datasets on Arrow only | Arrow execution via loaded contracts. No record or JSON predicates | 16D predicates across eligible routes. Retain the Arrow restriction for ordered rules. |
| Opt-in grouped summaries | Eligible Arrow, records and columns. JSON returns `json_summary` | Eligible Arrow, records **and JSON** | 16D Python JSON and Node columns. Preserve Node JSON and extend to normalization. |
| Embedded decoding | Selected JSON payloads in records and columns, without summaries | No embedded decoder | 16D records and columns. Embedded summaries remain [unscheduled](exact-summaries.md). |
| Reports and execution | Exact counts, capped findings, escalation and execution statistics on supported routes | Exact BigInt counts and positions, capped findings, unsupported reports and thrown operational errors | 16D report helpers, statistics and documented worker controls |
| Input and resource limits | Reader-specific row, batch, workspace and output limits | [Fixed input limits](../NODE_API.md#fixed-input-limits), transport, row and workspace ceilings | 16A compilation, 16B reader limits, 16C Arrow limits, 16D summary and decoder reservations. Recheck all boundaries in 16E. |

**JSON regression fixtures.** Load the same Python-exported v1 bytes in both 0.15.0 packages. Retain these outcomes alongside the common success and failure cases.

- For nullable binary `x` with summaries off, Python accepts `[{"x":null}]` and reports one `type_mismatch` at row 0 for `[{"x":"b"}]`. Node returns `unsupported` with `json_binary` before parsing either input. In 16B require the Python outcomes on both bindings, including atomic normalization. Do not decode strings implicitly. A malformed document must raise a parse error once the plan is supported.
- For required Int32 `x` with summaries on and detail cap zero, Python returns `unsupported` with `json_summary` before reading. Node accepts `[{"x":2}]` with an empty summary. For `[{"x":1.0}]` it reports one `type_mismatch` in group `x` and retains no details. In 16D require both results for validation and normalization on both bindings. Verify [alias conflicts and summary order](0.16.md#alias-conflicts-and-json-summaries), duplicate decoded keys, late failures and disabled summaries independently.

## Closing the 0.15 gaps

These rows define the 0.16 acceptance cases. Retain them as regression tests. Only combinations explicitly excluded on both bindings or documented host boundaries can remain unsupported at 16E.

| Gate | Deliverable | Acceptance example |
|---|---|---|
| 16A | Export compiled contracts from Node. Support [ordered entries](#field-order) alongside object shapes. Add builders for inherited Arrow scalar declarations, including temporal, interval and decimal parameters, and for aliases, alternate input names, projection and exclusions. Expose schema inspection, operation support checks, Arrow schema checks and workspace estimates. | Load the original 14B contract, re-export it and load it in Python. Independently author the same model in Node. Preserve the adjacent UInt64 IDs above the safe integer limit, field order and nested paths. Report a wrong physical width before scanning values. Check each [estimate guarantee](#workspace-estimates) with an untouched one-pass source and a separate execution fixture. |
| 16B | Add [columns](columns-reader.md) for equal-length arrays with aliases, scalar rules and supported nested cells. Until 16D, reject predicates, summaries and embedded formats on the new Node columns route before reading cells. Preserve the shipped Python combinations. Add opt-in conversion and atomic normalization on single records, batches, columns and JSON. Cover the inherited logical scalar domains, including [exact decimals and temporal values](0.16.md#exact-temporal-and-decimal-output) where Python accepts them. | Transpose a record fixture and match reports and normalized values. Reject unequal lengths even for ignored columns. Distinguish a missing field from a nullable field. Check aliases, exact integers, nested output, row and output-byte ceilings and a bad last row. |
| 16B | Match [reader session](../API.md#reader-sessions) behavior for reusable inputs and one-pass records. Support bounded record iteration and retain the array entry point. | Verify that support checks leave the iterator untouched. Compare array and iterator results. Trace [pulls, limit probes and cleanup](0.16.md#one-pass-records) through success, rejection and producer failure. |
| 16C | Add explicit Arrow conversion and atomic normalized output for the [Python conversion matrix](../guide/COERCION.md) on released offset layouts. Keep strict validation available without materialization. | Compare both offset widths with the same tokens. Check exact typed results, rounding boundaries, nulls and late failures. Verify output ownership after source release and count transport copies separately. |
| 16D | Exercise the 16A builders for inherited encodings, [row and item predicates](../guide/PREDICATES.md) and [ordered dataset rules](../guide/DATASETS.md). Enable predicates and exact summaries on eligible columns. Add Python opt-in JSON summaries. Keep ordered rules Arrow-only. | Replay 16B columns with row and item predicates in strict mode and after successful conversion. Check capped summaries and discard output on a late failure. Test a group spanning empty Arrow batches and final flush. Verify that a trusted scan cannot skip a rule. Exercise predicates on records, columns, JSON and eligible Arrow routes, including a failed operand conversion. |
| 16D | Match [report and issue](../API.md#reports-and-issues) behavior, including failure escalation and execution statistics. Document supported worker controls and any runtime restrictions. | Check valid, metadata, data and unsupported outcomes. Keep the original report on escalation, omit input values and compare counts and ordered details across supported worker counts. |
| 16D | Enable embedded JSON on records and columns. Keep summary requests on these plans explicitly unsupported. Complete the audit of the [portable catalog](portable-contract-v1.md) against the cumulative builder and operation matrix. | Replay the rejected columns fixture from 16B with valid and malformed payloads. Exercise invalid inner text, depth and decoded-size limits, nested paths and atomic discard. Require a positive and negative fixture for every portable declaration. |
| 16E | Qualify every capability using the installed artifacts and [N1–N4](#required-checks-for-each-phase). | Upgrade from 0.15.0. Verify both directions of exchange and every portable operation with no unresolved differences. Record separate evidence for each host boundary. |

Carry these checks forward with every [later phase](../../ROADMAP.md#release-sequence). Include both bindings from the first declaration through installed operation tests. Apply the same requirements to [CSV in 0.21](csv-reader.md#nodejs-acceptance), [accepted Parquet batches](parquet-reader.md#22e--installed-evidence) and all three [Variant forms in 0.22](../../ROADMAP.md#parquet-variant), the [0.23 cursor workflow](sql-reader.md#23c--installed-evidence-and-handoff) and [0.24 Spark contract comparisons](spark-reader.md#24c--installed-evidence).

For the [0.21–0.24 reader API](../READERS.md#shared-reader-api-for-021-through-024), compare the same four orders, accepted IDs, skipped counts, diagnostic positions and completion boundaries on each applicable stream. Use `operation: "filter"` in Node support and workspace checks for filtered routes. Keep the existing report operation `validate`. Use the Node records comparison for Spark and verify distributed execution separately in Python.

For [adapter-specific field types](../READERS.md#adapter-specific-field-types), test independent builders and exchanged plans for CSV quoting and Parquet decimal storage. Require a footer-aware producer for the Parquet check. Reject execution from decoded batches alone. Exercise explicit export rejection for SQLAlchemy and Spark schema declarations and retain the portable value controls on both bindings.

Apply the [shared constraint contract](dataset-fundamentals.md#shared-constraint-contract) in 0.25–0.28. Author each rule independently in Python and JavaScript with TypeScript checks. Exchange composite keys, exact bounds, named reference requirements and list rules both ways. Build runtime reference snapshots separately. Compare full and capped results on records and Arrow IPC, including exact large integers, decimal coefficients and findings without a source row.

For [0.29–0.36](../../ROADMAP.md#type-phases-from-029-through-036), apply the [type contract](../CONTRACT.md#planned-type-families) to each portable type. Cover immutable JS builders, TypeScript inference, lossless host representations, independent reference fixtures and bidirectional exchange. Verify that [named constraints](constrained-types.md) expand to the same checks without a runtime dependency on the authoring package. Record host-only source requirements under N1.

Freeze exact host representations and signatures in the relevant phase plan before implementation. An Arrow-only layout does not imply a new JavaScript record representation. Preserve precision, scale, units and timezone labels. Do not round through JavaScript Number or Date when they cannot represent a value exactly. Model unsupported host combinations explicitly. No new conversion grammar, implicit conversion or default-on normalization is authorized here.

## Field order

Keep `lc.object(shape)` in JavaScript own-property order for compatibility. Add an immutable ordered-entry builder for explicit field order at the root and in nested objects. The proposed spelling under [ADR-060](../DECISIONS.md#adr-060--2026-12-24--ordered-declarations-and-portable-equivalence) is `lc.objectEntries([["10", lc.int32()], ["2", lc.int32()]])`. Snapshot the pairs in sequence, reject duplicate names before constructing a mapping and preserve literal keys in TypeScript. Mutating the source pairs after construction must have no effect.

Use a Python runtime schema with fields `"10"`, `"2"` in that order. On 0.15, loading its artifact in Node preserves the order, while an object shape enumerates `"2"` first. Compare the ordered builder, compiled plan and both reloaded artifacts at the following gates.

- In 16A inspect and export fields in declaration order. For an empty record count two missing fields. At cap one retain `"10"` at index 0. At cap two retain both in order. Repeat inside a nested object.
- In 16B repeat with ordinary field names and primary aliases `"10"`, `"2"`. Reverse the input keys. Test declared and alias output names on records, columns and JSON. Expose the ordered output keys on the plan for each object and naming mode. Read values in that sequence when comparing normalized output. JavaScript property enumeration alone cannot recover it.
- Keep the [reader-specific ordering](../API.md#reports-and-issues) for unexpected keys and metadata. An ordered declaration must never reorder source findings.

## Contract comparisons

Use the [v1 catalog](portable-contract-v1.md) for two independent checks.

1. **Artifact round trip.** For each canonical export, load and re-export in the other binding and again in the original binding. Require byte equality at both steps, including annotation labels, family, aliases, excluded positions and ordered rules. Compare noncanonical input with its canonical export after loading. Retain the original 14B bytes and hash.
2. **Independent authoring.** Compare the full ordered declarations and execute the same positive and negative fixtures. For identical v1 declarations require identical canonical bytes. For language aliases, compare a separate copy after removing only verified, redundant scalar annotation labels. For example, Python `int` adds `"annotation":"int"` to `int64`, while `lc.Int64` omits it. Cover `str` and `bytes` against explicit `Utf8` and `Binary` too. Require the same type parameters, bindings, rules, reports and normalized logical values. Fail on an unrecognized difference, a changed width or a reordered field. Never change exported bytes to perform this comparison.

## Numeric inputs

Pair strict record and column values by declared type. JavaScript `1` and `1.0` are the same Number. Python distinguishes the two types. Keep the [0.15 Node representations](../NODE_API.md#validation-methods) and [Python input domains](../guide/INPUTS.md) as separate controls.

| Declared type | Python input | Node input | Required checks |
|---|---|---|---|
| Signed and unsigned integers through 32 bits | Exact `int` | Integral Number | Accept both endpoints. Check one beyond each bound. Python `1.0` and Node `1n` fail strict typing. Node `-0` matches integer zero. |
| Int64 and UInt64 | Exact `int` | BigInt | Check both endpoints, one beyond each and adjacent IDs above the safe Number range. Reject even a small Number such as `1` in Node. |
| Float32 | Exact `float` | Number | Accept `1.5` and reject `0.1` with `precision_loss`. Test signed zero and the lossless narrowing boundary. |
| Float64 | Exact `float` | Number | Python `1.0` matches Node `1`. Reject Python `1` and Node `1n`. Preserve the sign of floating zero on output. |

Exercise nonfinite floats, Boolean inputs and fractional numbers for integer targets. Verify each host's strict rejections independently. Run explicit conversion as a separate operation. For raw JSON give both parsers the identical UTF-8 bytes. Check `1` against integer targets and `1.0` and `1e0` against floating targets, including the opposite strict failures. Verify exact UInt64 tokens above the safe Number range without parsing them through a JavaScript object first.

## Workspace estimates

Use the [estimate categories](../API.md#estimate_workspace) on each binding. Keep operation, schema, conversion, worker ceiling, summary setting and detail cap fixed. Assert that preflight neither opens nor advances the source. Compare each estimate with managed scratch on its own runtime. Record retained output and transport buffers separately.

| Guarantee | Acceptance check |
|---|---|
| Exact | Require the matching reservation to equal the estimate under its stated assumptions. Test a matching input at exact fit and one byte below a positive requirement. A known shortfall must fail before acquisition. Exercise Arrow metadata mismatches separately because diagnostics may need additional space. |
| Conservative | On matching Arrow inputs, require actual managed bytes to stay at or below the reported upper bound. Vary batch size and the effective worker count. Verify success at the bound. A byte below an upper bound alone does not prove exhaustion. |
| Unknown | For input-dependent embedded JSON, require an unknown estimate, absent byte count and empty categories. Exercise small and larger payloads. Check a real reservation failure during execution and atomic output discard. |
| Unsupported | Return the operation's unsupported reason without source access. Keep it distinct from a supported operation with unknown cost. |

For conservative or unknown cases, apply exact-fit and one-byte-short checks to a separately established, reproducible reservation when available. Verify that no budget failure returns a partial result.

## Required checks for each phase

### N1 — scope and declarations

Before starting 0.16, reconcile the [capability matrix](#015-capability-matrix) with both installed 0.15.0 packages. Cover each reader, declaration, option combination and limit, including defaults and preflight precedence. Record independent expected and observed outcomes on both sides, including absent APIs, unsupported reasons and host boundaries. Any untested or unassigned difference blocks implementation. For later phases, start from the previous release’s support matrix. For every added or changed type, rule, option, reader, report field or output mode, record the Python operation, Node builder and method, TypeScript type, portable representation, supported inputs, and any host-specific boundary. Include changed defaults, deprecations and fixes to shared behavior. Assign inherited portable gaps to 16A–D and verify closure at 16E.

Require equivalent JavaScript and TypeScript authoring for new portable declarations. Loading Python bytes alone is insufficient. Compare direct builders, compiled plans and contracts exchanged in both directions. Apply the [contract comparison rules](#contract-comparisons) to each direction of exchange. Keep the original [14B fixture](0.14.md#shared-order-fixture) immutable. Test older supported artifacts and explicit rejection of unknown versions, tags and options. Decide version compatibility before adding any declaration that changes the wire format.

### N2 — behavior and ownership

Use independent expected results on installed wheels and the installed npm tarball. For jointly supported operations and all capabilities due this phase, compare acceptance, stage, rows examined, exact counts, summaries and the ordered prefix of codes, fields, logical paths and row positions at caps 0, 1, 100 and above the total. Keep Node counts and row positions exact with BigInt. Verify malformed input, unsupported plans before source access, strict and opt-in paths, source immutability and cleanup. Compare [equivalent numeric inputs](#numeric-inputs) and verify [logical field order](#field-order), names, output types and values after normalization. A late failure exposes no partial normalized output.

Keep the 0.15 differences as version-specific controls. At 16E require matching outcomes for every portable capability, preserving the stronger behavior on each side. Never narrow existing support to obtain a match.

Exercise checked and trusted records, JSON bytes, IPC and supported Arrow JS tables separately. Include columns and CSV as they ship. Check trusted results against checked results on eligible inputs, with a correct fallback when specialization is unavailable. A table producer gap needs a tested native alternative such as IPC and an explicit unsupported case. Do not silently flatten, decode or coerce a layout to claim coverage.

### N3 — installed packages and performance

Run ESM and CommonJS examples, strict TypeScript inference and negative type tests against the packed declarations. Verify the declared Node and OS matrix, upgrades from the previous release and clean installations both with and without the optional Arrow JS peer. Keep non-table operations usable without the peer. Check retained plan reuse, [workspace estimates and reservation boundaries](#workspace-estimates), bounded scratch, input lifetimes and output accounting on each binding.

Run each portable [phase workload](../../ROADMAP.md#planning-and-evidence-for-remaining-phases) on both bindings. Measure a host-only integration on its runtime with a matched local control. Document the boundary and test any changed portable operation on both bindings. Recheck affected existing routes against the previous published version of that binding. Keep new routes separate from regressions. Include preparation required inside the public call, with independent correctness checks, raw samples and separate managed, producer, output and RSS measurements. Apply [U4 and U6](../PERFORMANCE.md#measurement-protocol) without comparing unlike workflows.

### N4 — release decision

In the release record, identify the candidate commit, package versions and hashes. Include one row per changed capability using the following template.

| Feature and operation | Python route | Node builder, type and route | Fixture and expected result | Environment, command and evidence | Status or approved exception |
|---|---|---|---|---|---|
| _Phase and feature_ | _Installed adapter_ | _Installed tarball_ | _Independent oracle_ | _Run and artifact links_ | Pending |

Update the root and npm READMEs, guides, API references, migration notes, support tables and release notes. Run the [coordinated distribution checks](../RELEASING.md#planned-npm-release-gates) for every phase, including CSV. Verify the exact public packages after authorized publication.

A regression, unresolved portable gap, failed comparison or missing evidence blocks approval. A host-specific integration such as pandas, a Python import path or a Node stream needs a documented rationale, the equivalent portable operation and tests of the boundary. A missing portable operation cannot be classified as host-specific. Deferring one requires a maintainer-approved roadmap change with a target phase and an explicit unsupported result in the interim.
