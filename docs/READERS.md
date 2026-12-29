---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.13 reader-first Python API

**Reader design for 0.13.0.** The [phase plan](phases/0.13.md) records the acceptance criteria.
The [0.12.2 API](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/API.md) is the comparison baseline. The [versioned 0.13.0 API reference](https://licanius.readthedocs.io/en/v0.13.0/docs/API/) describes that release. See the [current API reference](API.md) for the columns reader and portable contract functions. This page also records design proposals and targets. See the [release notes](releases/0.13.0.md#known-limitations) for implementation limits. See the [implementation decisions](phases/0.13.md#implementation-decisions) for the selected defaults and evidence gates.

## Start with the data

Choose a reader for the source and pass it a model. A reader is the adapter users work with. It owns the source and knows its format. A model states what a valid record means.

```python
import licanius as lc
import pyarrow as pa  # Only for the Arrow example

class Order(lc.ValidationModel):
    order_id: int
    quantity: lc.Field = lc.Int64().where(lc.Gt(0))

report = lc.records.read([{"order_id": 7, "quantity": 2}]).validate(Order)
report = lc.json.read(b'[{"order_id": 7, "quantity": 2}]').validate(Order)
table = pa.table({"order_id": [7], "quantity": [2]})
report = lc.arrow.read(table).validate(Order)

reader = lc.records.read_one({"order_id": 7, "quantity": "2"})
strict = reader.validate(Order)                     # Invalid
checked = reader.validate(Order, coerce=True)       # Valid
report, row = reader.normalize(Order, coerce=True)  # {"order_id": 7, "quantity": 2}
```

Use `validate` for a report and `normalize` for a report plus a new value. Both default to strict validation. Set `coerce=True` on that call to permit documented conversions. Validation can check a conversion without retaining output. Normalization without coercion still decodes the declared format, projects fields and checks every rule. Neither method mutates the input. There is no separate `coerce()` method.

### Common interface

| Call | Result and effect |
|---|---|
| `reader.validate(model, *, coerce=False, options=None)` | A [`ValidationReport`](#unified-validation-reports). Consumes one pass when supported. |
| `reader.normalize(model, *, coerce=False, names="python", options=None, max_output_bytes=DEFAULT_MAX_OUTPUT_BYTES)` | `(report, output)` on success, `(report, None)` on invalid or unsupported input. Consumes one pass when supported. |
| `reader.check_support(model, *, operation="validate", coerce=False, options=None)` | Frozen support result with a bounded reason for an unsupported request. No source access. |
| `reader.estimate_workspace(model, *, operation="validate", coerce=False, options=None)` | `WorkspaceEstimate` for a supported plan, otherwise `UnsupportedReason`. Never probe a stream. |
| `arrow_reader.check_schema(model, schema, *, coerce=False, options=None)` | A `ValidationReport` for supplied Arrow metadata. No reader acquisition or batch pull. |

Every `model` argument accepts a `ValidationModel` subclass or an immutable `CompiledSchema`. Resolve the default class plan lazily, once per model class. `Order.compile()` is optional. Use `Order.compile(predicates=(...), dataset_rules=(...))` for explicit rules and reuse the result across readers. Custom rule sets bypass the default cache. `Order.clear_schema_cache()` leaves existing snapshots and other classes intact. Keep handles, reader settings, overrides, buffers and counters out of the model cache.

| Factory | Source | Normalization result |
|---|---|---|
| `lc.records.read_one(row)` | One exact Python dict | One fresh dict |
| `lc.records.read(rows)` | List or iterable of dicts, including a one-pass iterator | Fresh list of dicts accumulated in one pass |
| `lc.json.read(data)` | Exact bytes containing a JSON array of objects | Fresh list of dicts |
| `lc.arrow.read(source)` | Compatible CPU Arrow batch, table or stream | PyArrow table for supported layouts with ownership preserved after close |

For Arrow conversion declare `text_sources` on the reader using [Python field names](#aliases-across-readers) and exact UTF-8, Large UTF-8 or UTF-8 view layouts. Require a nonempty mapping for text conversion. Strict calls on the same reader ignore the mapping, so one reader serves both modes. Strict validation requires the declared physical types. No automatic cast, layout substitution or lossy timestamp conversion.

### Operation support

Use the same preparation for inspection and execution. `check_support()` returns a frozen `SupportResult` with `reason: UnsupportedReason | None` and `supported` derived from the absence of a reason. `estimate_workspace()` returns that same reason for an unsupported plan. On a supported plan, retain the [0.12.2 estimate attributes](https://github.com/eddiethedean/licanius/blob/v0.12.2/python/licanius/__init__.py) and estimate labels. Use `required_bytes=None`, `categories=()` and `estimate="unknown"` if no input-independent bound can be supplied. Document assumptions for matching schemas, including any additional metadata mismatch scratch. Never treat an unknown estimate as zero or reserve from it. Enforce actual limits at execution.

| Request | Records | JSON | Arrow |
|---|---|---|---|
| Strict `validate` | Single dict or iterable | Exact bytes, one array of objects | Compatible CPU C Data or Stream source |
| Strict `normalize` | Fresh projected containers | Decoded, projected Python records | Projected PyArrow table for representable layouts |
| `coerce=True` on either | Released scalar conversions, recursively | Released JSON conversions, recursively | Explicit flat text mapping only |
| `check_schema` | No method | No method | Supplied metadata only, including declared text sources when converting |
| `summarize=True` | Exact on every supported operation without an embedded decoder | Unsupported in 0.13 | Exact on all three operations |
| Ordered dataset rules | Unsupported in 0.13 | Unsupported in 0.13 | Strict `validate` and `normalize` |

Use the same operation names for inspection. In 0.13 a non-Arrow schema query to `check_support` or `estimate_workspace` yields an unsupported reason. The [planned Parquet reader](phases/parquet-reader.md#22c--footer-and-batch-input) adds a footer check in 0.22. A bad operation name raises `InvalidOptionError`. A supported request can still fail on the actual source. Missing optional packages raise `ImportError` before acquisition. Reject incompatible adapter protocol versions before invoking a source hook.

**Rules and conversions.** Every strict base-model route enforces row and item predicates. Arrow strict routes also enforce ordered dataset rules. Records and JSON return an unsupported result for them in 0.13, and a [follow-up phase](phases/record-dataset-rules.md) adds them. Where ordered rules run, the following applies. Run the same rules on canonical values in records and JSON conversion and normalization, including embedded fields. Use the [released operand domains](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/guide/DATASETS.md). A missing, ambiguous, ill-typed or unsuccessfully converted operand is unavailable. Break adjacency at that row, suppress a dependent predicate or group sum, and disable that key tuple for the rest of the pass when any component is unavailable. Discard its open group, preserve earlier findings and continue independent rules. Preserve the released behavior for decreasing keys, nullable values and representable values that fail ordinary constraints. End each pass independently, including a single record.

Keep the [0.12.2 conversion grammar](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/phases/0.9.md) and exactness rules. Conversion is explicit and leaves already strict values valid. For JSON, absence of a token for a declared type produces `type_mismatch` on a non-null incompatible value, even when conversion has no additional rule. A physical declaration from another adapter family beyond the reader's capabilities is a preparation rejection. Preserve the distinction between a supported model with bad data and an unavailable operation.

**Arrow.** `coerce=True` requires a nonempty `text_sources` on the reader. A call without `coerce` uses the strict declared types and ignores the mapping, so a reader configured for conversion still serves strict `validate` and `normalize`. An empty mapping, unknown field, incompatible source descriptor or `coerce=True` without a mapping raises `InvalidOptionError` before acquisition. Retain the released flat, unencoded text matrix and row predicates. Nested text conversion, mapped unsupported targets and text conversion with dataset rules are unsupported. Strict execution still supports ordered rules and native nested projection. Strict normalization preserves the declared representation, including supported dictionary and run-end layouts. Reject YearMonthInterval and DayTimeInterval output and any layout the installed PyArrow binding cannot faithfully export before acquisition. Never silently decode, combine chunks or cast to make a table. Arrow validation and metadata checking do not require PyArrow for compatible protocol inputs.

### Shared reader API for 0.21 through 0.24

**Planned Python interface.** Choose the source once. Each source module exports `read`, `Reader`, `Settings`, `Model` and its [field types](#adapter-specific-field-types), following the [columns reader](phases/columns-reader.md#api). All four factories return a reader without starting a scan. Pass a model class, a compiled schema or the result of `load_contract` to the same methods on each reader. Source settings belong to `read`. Validation options belong to the operation.

| Phase and factory | Consumer inside `with reader.open_valid(Order, ...) as result` | When `result.report` and `result.rows_skipped` become available |
|---|---|---|
| [0.21 CSV](phases/csv-reader.md#valid-row-stream-for-pandas) · `lc.csv.read(path)` | `pd.read_csv(result)` reads original bytes. Pass `coerce=True` to `open_valid` for numeric fields in CSV text. | After the consumer drains the byte stream |
| [0.22 Parquet](phases/parquet-reader.md#first-workflow) · `lc.parquet.read(path)` | `pa.Table.from_batches(result, schema=result.schema)` reads projected batches. | After the iterator is exhausted |
| [0.23 SQL](phases/sql-reader.md#first-workflow) · `lc.sql.read(stmt, connection=conn)` | `result.mappings()` iterates over accepted SQLAlchemy rows. | After the shared cursor and pending output are exhausted |
| [0.24 Spark](phases/spark-reader.md#first-workflow) · `lc.spark.read(df, order_by=("order_id",))` | `result.frame` is a distributed DataFrame. | On successful context entry, after validating the snapshot |

Use the [common signatures](#common-interface) for `validate`, `normalize`, `check_support` and `estimate_workspace`. Add one context manager across these four phases.

```python
with reader.open_valid(model, coerce=coerce, options=options) as result:
    consume(result)
    report = result.report
    skipped = result.rows_skipped
```

- **Signature.** `reader.open_valid(model, *, coerce=False, options=None)` opens one filtered pass. Keep consumption specific to the source. Apply [session ownership](#session-rules) through context exit. Do not replay a source to calculate the report.
- **Results.** `report` is a read-only `ValidationReport | None` for the full input selection. `rows_skipped` is a read-only `int | None` counting rejected rows once each. Both are `None` until completion and remain available after a completed context closes. Early exit or failure before completion leaves both unavailable. An empty completed scan has zero counts. A downstream Spark limit cannot change a completed report.
- **Validation and output.** `validate` returns the report alone. Filtering preserves accepted source values, even when explicit conversion determines admission. `normalize` returns `(report, output)` atomically, with a list of dictionaries for CSV and SQL and a PyArrow table for Parquet. Invalid or unsupported normalization returns `(report, None)`. Spark 0.24 accepts the same signatures but reports normalization and coercion as unsupported.
- **Metadata and errors.** Only Parquet adds a separate footer-only `check_schema(model, *, coerce=False, options=None)` among these four readers. Other readers report that operation as unsupported during inspection. For a readable schema mismatch, validation returns the invalid metadata report and filtered entry raises `SchemaMismatchError` carrying that report. During filtering, a row failure contributes to the report and excludes that row. Input, resource and execution failures propagate as exceptions.
- **Conformance.** For each installed adapter, check signatures, keyword defaults, inferred consumer types and the [four-order fixture](phases/csv-reader.md#reuse-checks). Use the same logical model, cap and summary setting. Compare accepted IDs, skipped rows, issue coordinates, summary groups and truncation against the oracle and an independent validation pass on equivalent input. Compare resources separately. Verify completion, early exit, failed entry and cleanup without closing caller-owned resources.

### Adapter-specific field types

**Planned for 0.21–0.24.** Use `lc.ValidationModel` for a contract shared across sources. Choose the source's `Model` when two identical logical values should be distinguished by their representation. Both forms use the same reader methods, options and reports.

| Model | Added field types | Evidence required |
|---|---|---|
| [`lc.csv.Model`](phases/csv-reader.md#adapter-specific-types) | `QuotedString`, `UnquotedString` | Original field quoting in the scanner |
| [`lc.parquet.Model`](phases/parquet-reader.md#adapter-specific-types) | `Decimal` with `physical_type` | Exact leaf in the file footer |
| [`lc.sql.Model`](phases/sql-reader.md#adapter-specific-types) | `VarChar`, `Numeric`, `postgresql.CIText` | SQLAlchemy projection and, for dialect types, the connection dialect |
| [`lc.spark.Model`](phases/spark-reader.md#adapter-specific-types) | `ByteType`, `ShortType`, `IntegerType`, `LongType`, `BooleanType` with `schema_nullable` | Resolved Spark field type and nullability |

- **Declaration.** Export each type from its adapter namespace through standalone and facade imports. Follow the [model family rules](#models-types-and-rules). Preserve shared value constraints, aliases and nullability. Keep specialized parameters through chaining, inheritance and compilation. Reject wrong families and malformed parameters with `SchemaError`. A model using only shared fields requires only their capabilities.
- **Evidence.** Inspect the required capabilities without touching input. Reject an unsupported route before acquisition using the [operation support rules](#operation-support). When a supported source lacks reliable evidence at binding, raise `UnsupportedInputError`. Never infer a declaration from observed values or silently drop it during conversion.
- **Findings.** When a bound field fails a source type check, report `physical_type` once for that field at the metadata stage with zero rows examined. Preserve the usual missing, extra and duplicate name findings. Return the report from validation and schema checks, pair it with `None` for supported normalization and raise `SchemaMismatchError` with it on filtered entry. CSV spelling is a per-cell check. A wrong spelling rejects that row and contributes to the usual report even at cap zero.
- **Exchange and tests.** Preserve existing portable artifacts. Before each phase freezes its API, specify family tags, parameters and version compatibility under [N1](phases/node-parity.md#n1--scope-and-declarations). Require lossless two-way exchange for CSV and Parquet types. Reject export of SQLAlchemy and Spark schema requirements until a lossless mapping is specified. Never export a weaker base type. Test typing, support and workspace inspection, compiled plans, supported round trips, explicit rejections and positive and negative pairs with identical logical values.

### Filtered read preflight

**Planned from 0.21.** Use `operation="filter"` on the two inspection methods to plan a filtered read. Pass the same model, settings, conversion flag and validation options as the corresponding open call.

```python
reader = lc.csv.read("orders.csv")
options = lc.ValidationOptions(max_errors=0, summarize=True)
support = reader.check_support(Order, operation="filter", coerce=True, options=options)
estimate = reader.estimate_workspace(Order, operation="filter", coerce=True, options=options)
```

Inspection and open use one preparation path. Inspection never opens a file, reads a footer, pulls input, executes SQL or triggers Spark analysis, actions or checkpoints. It can determine eligibility and known workspace costs before acquisition. Source metadata checks still run at open.

| Reader | Additional checks and managed scratch for `operation="filter"` |
|---|---|
| [CSV](phases/csv-reader.md#shared-streaming-validation) | Require `header=True`. Include the bounded forwarding buffer. |
| [Parquet](phases/parquet-reader.md#22d--accepted-batches-and-reporting) | Include the batch mask and selection scratch. Verify exact column selection once the footer is available. |
| [SQL](phases/sql-reader.md#23a--bind-and-validate-one-result) | Include bounded adapter staging across fetches. Account for driver buffering separately. |
| [Spark](phases/spark-reader.md#24a--compile-native-spark-expressions) | Check supported rules, strict mode and ordering settings. Estimate managed driver scratch only. Check source-dependent prerequisites at execution. |

**Row eligibility.** Permit only rules whose outcome depends on the current row. Reject every nonempty `dataset_rules` tuple, including adjacent comparisons and group rules, even with `max_errors=0`. For example, [monotonic validation](guide/DATASETS.md#nulls-and-invalid-values) of `[3, 1, 2]` flags only the middle row. Dropping it leaves `[3, 2]`, which still fails. Preserve supported dataset checks on whole-input operations. Never drop a rule or change its meaning to enable filtering.

The [0.25–0.27 dataset rules](../ROADMAP.md#constraint-phases-from-025-through-028) follow this rejection policy, including rules with a prepared reference. The [0.28 collection rules](phases/collection-constraints.md) can filter a supported list within one row. Charge their scratch and check the whole row before forwarding it.

**Outcomes.** For a well-formed but unsupported filter request, `check_support` returns `supported=False`, `estimate_workspace` returns the same `UnsupportedReason` as `support.reason`, and open raises `UnsupportedOperationError` before acquisition. Its report has status `unsupported`, zero examined rows, no error count and that same reason. Use feature `filter_dataset_rules` for dataset rules on all four readers. A reader without a filtered operation reports `filter_unavailable`.

**Budget.** Include validation scratch and all simultaneously live filter buffers. Reserve known requirements before acquisition. Opening with insufficient workspace raises `MemoryBudgetError`. For input-dependent bounds follow the [unknown estimate contract](#operation-support) and check additional reservations before use. Account for producer memory and caller-held output separately.

**Acceptance.** Instrument each source. Verify no access on either inspection, unsupported open or a known one-byte shortfall. Exercise exact fit, unknown bounds, cap zero, supported row predicates and each dataset rule family on compiled and reloaded schemas. Compare the final report with standalone validation on identical input, allowing for different workspace usage. Verify equivalent outcomes on the corresponding Node streams. For Spark, compare the portable contract against the Node records route.

### Unified validation reports

**Agreed direction.** Use one immutable `ValidationReport` and one immutable `ValidationIssue` across readers. `validate()` and `check_schema()` return the report directly. `normalize()` pairs it with output only on success, otherwise `None`. A readable Arrow schema that violates the model produces an invalid report. `check_support()` and `estimate_workspace()` keep their own results because neither checks supplied data.

**Report fields.** `operation` identifies the requested method. `stage` identifies which check determined the result. Keep both even when the error cap is zero. A successful metadata check says nothing about values.

| Operation and outcome | `status` | `stage` | `rows_examined` | `error_count` |
|---|---|---|---|---|
| `check_schema` accepts metadata | `"valid"` | `"metadata"` | 0 | 0 |
| Any of the three finds incompatible metadata | `"invalid"` | `"metadata"` | 0 | Exact schema mismatches |
| `validate` or `normalize` completes a scan | `"valid"` or `"invalid"` | `"data"` | Exact rows, including invalid rows | Exact findings |
| A well-formed operation lacks support | `"unsupported"` | `None` | 0 | `None` |

The table shows the string values of the [report enums](#report-enums). The [generated outcome matrix](#permitted-report-outcomes) makes these combinations explicit. Keep `errors: tuple[ValidationIssue, ...]` in deterministic order. See [derived report attributes](#derived-report-attributes) for the construction rules. Only unsupported reports carry a bounded `unsupported` reason. They have no errors or summary.

#### Report enums

**Agreed direction.** Use a shared public `StrEnum` for each stable set of outcomes that applications branch on across readers. Return the specific enum type on each attribute. The plain strings in the examples remain valid comparisons.

| Attribute | Public type | Members |
|---|---|---|
| `issue.code`, `group.code` | [`DiagnosticCode`](#public-diagnostic-codes) | One per catalog code |
| `issue.scope` | `DiagnosticScope` | `SCHEMA`, `ROW`, `FIELD`, `ITEM`, `DATASET` |
| `report.operation`, `UnsupportedReason.operation` | `ValidationOperation` | `VALIDATE`, `NORMALIZE`, `CHECK_SCHEMA` |
| `report.status` | `ValidationStatus` | `VALID`, `INVALID`, `UNSUPPORTED` |
| `report.stage` | `ValidationStage \| None` | `METADATA`, `DATA` |

Each member has its lowercase string value, including `CHECK_SCHEMA = "check_schema"`. An unsupported request has `status=ValidationStatus.UNSUPPORTED` and `stage=None`. A completed schema check can have no issues. A failed normalization can have `operation=NORMALIZE` and `stage=METADATA`. Preserve those distinctions even with no retained errors.

```python
import licanius as lc

def failed_schema_check(report: lc.ValidationReport) -> bool:
    return (
        report.status is lc.ValidationStatus.INVALID
        and report.stage is lc.ValidationStage.METADATA
    )
```

**Comparisons.** Use `report.stage == "metadata"` for a string comparison or `report.stage is lc.ValidationStage.METADATA` for an exact member check. Stage describes the whole operation and scope describes one finding. The [distinct values](#equality-across-report-enums) also work with Python value patterns.

**Operation arguments.** For `check_support()` and `estimate_workspace()`, accept `ValidationOperation | Literal["validate", "normalize", "check_schema"]` as the type of `operation=`. Keep `"validate"` as the default. Callers can pass `operation="normalize"`, `operation=lc.ValidationOperation.NORMALIZE` or `operation=report.operation`. Check for the expected enum or an exact string before resolving the member once during preparation. Reject other enums and unknown spellings as invalid options before access to the source. A recognized operation still needs a capability check. Use `lc.ValidationOperation(text)` for a dynamically supplied string.

**Planned inspection extension.** From 0.21, widen the inspection argument type with `Literal["filter"]` for [filtered reads](#filtered-read-preflight). Keep this selector outside the generated report enum and outcome matrix. Filtered reads use `ValidationOperation.VALIDATE` for completed reports, metadata errors and unsupported reasons. Carry the filter selection through preparation so a cached validation plan cannot bypass its checks or buffer reservations.

**Other strings.** Keep input-only choices as `Literal`, including `names=` (`"python"`, `"alias"`), `extra=` and explicit `if_present=` (`"forbid"`, `"ignore"`). Keep adapter identifiers, unsupported feature codes, backend names, workspace categories, interval components and type labels as strings in 0.13. These can vary by implementation or describe a specialized part of a finding. Keep boolean flags such as `valid` and `reusable` unchanged.

**Ownership.** Export all five classes through `licanius` and reuse them across direct adapter imports. Preserve plain string values on existing wire boundaries and keep enum resolution outside the scan.

##### Equality across report enums

**Agreed direction.** Keep standard `StrEnum` equality and hashing. Each string value belongs to exactly one member across the five public report enums. Use `"metadata"` for the report stage and `"schema"` for the issue scope. For example, a failed Arrow metadata check with a retained finding satisfies all four comparisons.

```python
assert report.stage == "metadata"
assert report.stage is lc.ValidationStage.METADATA
assert report.errors[0].scope == "schema"
assert report.errors[0].scope is lc.DiagnosticScope.SCHEMA
```

Keep equality transitive for plain strings, dictionary keys, sets and value patterns. Check the five classes together in CI, including newly generated codes. Unrelated string enums can reuse these values, so keep explicit type checks on option inputs.

##### Generating the report enums

**Agreed direction.** Extend the [diagnostic catalog](#diagnostic-definitions-and-lazy-formatting) with the remaining report definitions. Generate all five classes together. The following tables would precede the existing `[diagnostics.<code>]` entries in the same file.

```toml
[report]
operations = ["validate", "normalize", "check_schema"]
statuses = ["valid", "invalid", "unsupported"]
stages = ["metadata", "data"]

[scopes]
schema = "metadata"
row = "data"
field = "data"
item = "data"
dataset = "data"
```

The three arrays define `ValidationOperation`, `ValidationStatus` and `ValidationStage`. The keys of `[scopes]` define `DiagnosticScope` and the values reference the required stage. The keys under `[diagnostics]` define `DiagnosticCode` once each, regardless of the number of owners or uses. `None` remains the absence of a stage on unsupported reports.

**Validate before writing.** Parse the complete catalog and check every public definition in a single pass over the five sets. Require nonempty sets and lowercase ASCII snake case. Derive uppercase member names and reject invalid identifiers or aliases. Track each exact string with its declaring class, member and catalog location. A duplicate within or across classes fails generation. For instance, adding `[diagnostics.invalid]` would conflict with `ValidationStatus.INVALID`. Report both locations and the shared string. Reject unknown stages and scopes. Complete these and existing diagnostic checks before updating any generated file.

**References.** Count definitions only. A stage may serve several scopes and a scope may appear in many diagnostic uses. Private owners such as `field`, message text, unrelated options and adapter identifiers do not participate in public uniqueness. Preserve the separate checks for legal uses and internal bit assignments. Adding a status or operation still requires an explicit decision about execution behavior and independent tests of the outcome table.

**Outputs.** Generate ordinary `@unique` classes with explicit assignments in one checked-in Python module. Generate the private `operation=` argument type from the same operation list. Keep `@unique` as a per-class check. Use the catalog's scope-to-stage mapping in the generated diagnostic tables and include all five enums in the reference documentation. Keep stable output order and verify regeneration in CI. Independently check the installed exports against expected names and values so a missing member or accidental rename cannot pass by being unique. Readers and package builds need no generator or catalog at runtime.

#### Permitted report outcomes

**Agreed direction.** Declare the allowed combinations of operation, status and stage in the same catalog as the [generated report enums](#generating-the-report-enums). Check the full triple. For example, `validate` can succeed, `validate` can stop at metadata, and `check_schema` can succeed at metadata. Checking pairs alone would let `validate` report success before completing a data scan.

```toml
[outcomes.validate]
metadata = ["invalid"]
data = ["valid", "invalid"]
unstaged = ["unsupported"]

[outcomes.normalize]
metadata = ["invalid"]
data = ["valid", "invalid"]
unstaged = ["unsupported"]

[outcomes.check_schema]
metadata = ["valid", "invalid"]
unstaged = ["unsupported"]
```

**Generation.** Expand the tables into 11 allowed triples. Reject the other 16 combinations of the three operations, three statuses and three stage choices including `None`. Reserve `unstaged` as a private key for `None`. It never appears as a public member or wire string. Require one table per operation, declared references, nonempty status lists without duplicates and coverage of all declared statuses and stages. Require `unsupported` as the only unstaged result for each operation and forbid it on completed stages. Reject malformed definitions before updating generated files. Generate an immutable lookup and the reference table. Keep independent fixtures for the intended semantics, including combinations that are structurally legal to write but wrong for a particular operation.

**One check per result.** Use the generated lookup in the common report construction path for every reader, including direct adapter imports and early unsupported results. Bind the operation from the caller. Take the stage from the actual execution path and derive status from the unsupported decision or the completed error count. Reject contradictory adapter claims. Neither an empty sample nor zero rows identifies the stage. A successful metadata comparison inside `validate` or `normalize` is intermediate. A matching empty table finishes at `data` with zero examined rows.

**Adapter capabilities.** The lookup defines possible outcomes across readers. The prepared reader and actual execution must also permit the result. For example, a records scan cannot claim an Arrow metadata mismatch. Keep method availability, support checks and workspace estimates outside this table. A missing method does not become callable by adding an outcome. Where native code checks full reports, generate its lookup from the same definitions. Native kernels that only supply counts or findings need no report state.

**Payload requirements.** Establish the following facts during shared result construction, including wire validation. Check any independently supplied evidence before publishing the report or output. An inconsistent adapter result is an execution error. Never turn it into an invalid or unsupported report.

| Condition | Required evidence |
|---|---|
| Unsupported | No stage, zero rows, absent error count, empty sample, no summary and a bounded reason matching the requested operation and adapter. |
| Completed | No unsupported reason. A valid result has zero errors and an invalid result has a positive count. Retain exactly `min(error_count, max_errors)` ordered issues. Reconcile enabled summaries to the full count even at cap zero. |
| Metadata | Zero rows, no scan workers or scan backends and only schema findings. Metadata preparation can use managed workspace. |
| Data | Exact rows examined, including zero for an empty scan. Only data scopes are allowed. |
| Normalization | Return output exactly on success. An empty result is still output. |

Use the existing scope-to-stage mapping and permitted diagnostic uses when recording findings, including count-only contributions. Validate retained issues and summary groups while processing them. Keep [statistics](#execution-statistics), [workspace accounting](#workspace-usage), exception selection and normalization ownership in their existing code paths. The lookup adds no per-row work, replay or extra pass over diagnostics. Execution failures still raise directly.

#### Derived report attributes

**Agreed direction.** Keep one immutable public `ValidationReport`. Give the shared report constructor three private paths, selected by the actual result. Each accepts only evidence the caller or adapter can supply independently. Custom readers using `open_source()` inherit this behavior without constructing reports.

| Path | Evidence | Set during construction |
|---|---|---|
| Unsupported | Explicit capability rejection with a bounded reason | `stage=None`, `error_count=None`, `rows_examined=0`, `errors=()`, `failure_summary=None` |
| Metadata | Completed metadata comparison, exact count, bounded issues, summary when requested and workspace usage | `stage=METADATA`, `rows_examined=0`, `unsupported=None` |
| Data | Completed scan, exact rows and count, bounded issues, summary when requested, execution statistics and workspace usage | `stage=DATA`, `unsupported=None` |

Bind `operation` once from the requested method, including on the unsupported reason. Bind worker and workspace limits from the effective settings and options. Set zero effective workers and empty backends for paths without a scan and for empty scans. Keep actual managed reservations independent of row count. A missing count on a completed path is an execution error. Only an explicit unsupported result may expose `error_count=None`.

**Public properties.** Expose the three values below as read-only, constant-time properties without additional stored fields or per-report caches. Their names, types and access syntax stay the same. Derive the status used by the outcome lookup with the same rule as `report.status`.

| Property | Rule after construction checks |
|---|---|
| `status: ValidationStatus` | `None` count → `UNSUPPORTED`, zero → `VALID`, positive → `INVALID` |
| `valid: bool` | `error_count == 0` |
| `truncated: bool` | `error_count is not None and error_count > len(errors)` |

Exclude these three properties from constructor arguments and adapter payloads. Do not retain `max_errors` just to compute truncation. If the report is a dataclass, `dataclasses.asdict()` omits properties. Any export requiring these values should read them from the report. Reconstruct them from the same facts on restoration.

**Checks that remain.** Require an exact nonnegative integer within the supported range for each completed count. Check `len(errors) == min(error_count, max_errors)` using the effective cap at construction. For example, three failures and an empty sample are correct at cap zero and a protocol error at cap three. Preserve the generated outcome check, actual reader capabilities, summary availability and totals, diagnostic scopes, resource checks and output presence. Reject unexpected fields and contradictions at adapter boundaries. Derivation must never hide a malformed payload.

**Limits of inference.** Keep the exact count independent of the sample and optional summary. A successful schema check and an empty data scan can both have zero rows, zero errors and no workers. Select the stage from execution. Keep `None` distinct from an empty enabled summary or empty normalized output. Do not add public result subclasses, adapter flags or a general expression language to the catalog.

##### Mutually exclusive count and reason

**Agreed direction.** Store one private `_result: int | UnsupportedReason` on the immutable report. Reuse the checked count or frozen reason directly. A completed check with failures still carries an integer. Both completed paths share this representation and keep their distinct stages. Unsupported requests carry the reason itself. Keep the three construction paths and the single public `ValidationReport` type.

| Private result | `report.error_count` | `report.unsupported` | `report.status` |
|---|---|---|---|
| `0` | `0` | `None` | `VALID` |
| Positive count | Exact count | `None` | `INVALID` |
| Checked reason | `None` | Same reason | `UNSUPPORTED` |

**Boundary.** Each private path accepts its own input type. Require a checked exact integer on metadata and data paths, including zero. Reject booleans, integer subclasses, negative counts and overflow. Require a validated reason matching the bound operation and adapter on the rejection path. Reject missing, mixed and wrong-path inputs before constructing the report. Never choose the path by guessing from an absent count. Apply the same checks to restored state. The generated matrix still checks the full outcome and the remaining payload rules still apply.

**Public access.** Expose `error_count: int | None` and `unsupported: UnsupportedReason | None` as read-only properties. Branch on the stored type, never its truth value. Preserve the [derived properties](#derived-report-attributes) and exception behavior. A caller can narrow either optional attribute directly. Checking `status` alone does not guarantee static narrowing of a separate property.

```python
if (reason := report.unsupported) is not None:
    print(reason.feature)
elif (count := report.error_count) is not None:
    print(count)
```

**Tradeoff.** Private `_Completed(count)` and `_Unsupported(reason)` wrappers would add an object per report while encoding the same choice. See the [comparison of private result classes](#private-result-classes) for the additional relationships that richer variants can enforce. Keep `_result` out of supported construction arguments, human-readable representations and public exports. A dataclass's default `asdict()` would include private storage and omit the properties. Do not rely on it as the public report format. No new serialization API or adapter protocol is required by this storage choice.

##### Private result classes

**Agreed direction.** Keep the single count-or-reason union on the finished report and give each of the three private construction paths a distinct typed signature. Build the report directly through the selected path. See the [adapter payload definitions](#typed-adapter-payloads) for typed dictionary inputs to these paths.

| Construction path | Inputs specific to the path | Excluded by the signature |
|---|---|---|
| Unsupported | Checked `UnsupportedReason` | Count, rows, issues, summary and scan activity |
| Metadata | Count, issues and optional summary | Unsupported reason, rows and scan activity |
| Data | Count, issues, optional summary, rows and scan activity | Unsupported reason |

The request supplies the operation and configured limits. Preserve workspace evidence separately, including metadata reservations. Each path determines the stage without accepting a caller-supplied stage argument. An empty data scan still goes through the data path. Keep normalized output outside the report.

**Where classes help.** A private union of `UnsupportedReason | _MetadataResult | _DataResult` can preserve these distinctions while passing a result between components. Reuse the frozen reason directly. Give the other two variants independent frozen, slotted definitions with the inputs above. Avoid making data a subclass of metadata, since accepting a data result where metadata is expected would discard the distinction. Use exhaustive dispatch if such a handoff is needed. Share the immutable issue and summary tuples.

**Storage decision.** Flattening temporary variants into the existing report adds a construction step and preserves the distinction only up to that point. Retaining the variants would replace `_result: int | UnsupportedReason` and allow the report to derive stage and absent scan fields directly. It would also retain an extra object for each completed report. Avoid storing both representations. For 0.13 prefer direct construction unless a concrete handoff needs the variants.

**Protect the finished report.** Prevent an unchecked all-fields constructor, copy with overrides or restoration from combining a metadata result with nonzero rows or an unsupported result with issues. Frozen fields alone cannot prevent an inconsistent replacement. Route supported reconstruction through checked paths. Keep the outcome matrix, cap, exact totals, scope, summary, workspace and output checks. Even a dedicated metadata class can carry an inconsistent issue count or a data-scoped finding.

##### Typed adapter payloads

**Agreed direction.** Describe the dictionary results of internal adapters with three private `TypedDict` definitions. The [0.12.2 protocol](https://github.com/eddiethedean/licanius/blob/v0.12.2/python/licanius/_adapter_protocol.py) already types dictionaries and compact tuples. Carry each representation directly to the appropriate checked construction path. Custom readers implementing `open_source()` never construct a payload or a report.

| Dictionary | Required `kind` | Other required keys |
|---|---|---|
| `_UnsupportedPayload` | `Literal["unsupported"]` | `feature`, `path`, `rule_id` |
| `_MetadataPayload` | `Literal["metadata"]` | `error_count`, `errors`, `failure_summary`, `managed_bytes`, `capacities` |
| `_DataPayload` | `Literal["data"]` | All completed fields above, plus `rows_examined`, `effective_workers`, `simd_backends` |

Use a private `_CompletedPayload` base for the shared completed keys only. Put `kind` on the three concrete dictionaries. All keys are required, including `path`, `rule_id` and `failure_summary` when their value is `None`. Use the existing precise wire types for nested coordinates, issues, summaries and workspace categories. Keep normalized output separate and preserve the operational failure channel.

A clipped nested issue carries its structural field positions and list indices alongside the bounded display path. Arrow capability findings carry field positions so the reason can use Python names even when the native spelling exceeds the display budget. Resolve those coordinates against the model before bounding the public path in Python field names. Clipped extra-field findings carry their source spelling and its truncation flag independently of the container path.

**Static checking.** The [typing specification](https://typing.python.org/en/latest/spec/typeddict.html) permits wider dictionaries to satisfy an open `TypedDict`. If data simply added keys to metadata, a data result could pass a metadata-only signature. The distinct literal tags prevent this substitution. Annotate producers and consumers with the narrowest permitted types. For a dictionary result that can stop at metadata or complete a scan, narrow the union using `payload["kind"]`. Handle unsupported requests during preparation. Keep a metadata-only signature for the completed `check_schema` result.

```python
from typing import Literal, TypedDict

class _UnsupportedPayload(TypedDict):
    kind: Literal["unsupported"]
    feature: str
    path: tuple[str | int, ...] | None
    rule_id: str | None

rejection: _UnsupportedPayload = {
    "kind": "unsupported",
    "feature": "embedded_json",
    "path": None,
    "rule_id": None,
}
```

**Runtime boundary.** The tag is a private dictionary key. Check it against the requested method, preparation decision and actual execution path before dispatch. Reject unknown or misplaced tags, non-exact types and extra or missing keys, including any attempt to supply `operation`, `stage`, `status`, `valid` or `truncated`. Keep the [outcome matrix](#permitted-report-outcomes) and payload checks. Type annotations cannot verify native values, exact integers or summary totals. Bind adapter and operation from the request when constructing the public unsupported reason. No sixth public enum is needed.

**Allocation.** A typed dictionary literal produces an ordinary dictionary with one tag entry. Consume the original dictionary once without copying it into a wrapper or retaining it on the report. Keep the [compact native tuple path](https://github.com/eddiethedean/licanius/blob/v0.12.2/python/licanius/_adapter_results.py) separately typed and checked. Feed its checked values directly to the same construction logic without creating a dictionary. Review any change in required dictionary keys as a private adapter protocol change and check compatibility before source access.

##### Generating adapter payloads

**Agreed direction.** Use a private `payloads.toml` alongside the diagnostic catalog in the same maintenance generator. The catalog owns diagnostic meaning, permitted outcomes and public enums. The payload file owns the ordered fields shared by the result dictionaries and compact tuples. The example covers three report paths plus estimates and structured failures. See [native adapter results](#native-adapter-results) for the representation and the treatment of other return values.

```toml
[fields]
feature = "identifier"
path = "optional_path"
rule_id = "optional_rule_id"
rows_examined = "u64"
error_count = "u64"
errors = "issues"
managed_bytes = "size"
capacities = "capacities"
effective_workers = "workers"
simd_backends = "backends"
failure_summary = "optional_summary"
required_bytes = "optional_size"
estimate = "identifier"
effective_workers_upper_bound = "workers"
code = "identifier"
detail = "failure_detail"
cause = "optional_exception"

[payload.unsupported]
fields = ["feature", "path", "rule_id"]

[payload.metadata]
fields = ["error_count", "errors", "managed_bytes", "capacities", "failure_summary"]

[payload.data]
fields = [
  "rows_examined", "error_count", "errors", "managed_bytes",
  "capacities", "effective_workers", "simd_backends", "failure_summary",
]

[payload.estimate]
fields = ["required_bytes", "capacities", "estimate", "effective_workers_upper_bound"]

[payload.failure]
fields = ["code", "detail", "cause"]
```

**One definition per field.** Use a small fixed set of type names. Each selects a Python annotation and reviewed validation helpers for the relevant Python and Rust paths. For example, `u64` maps to Python `int` with exact type and range checks. `optional_summary` requires the key and permits a `None` value. Keep bounded issue, summary, path and capacity logic in named helpers. Do not interpret Python expressions or allow arbitrary callbacks. Cross-check the three report tags against the registry definitions. All wire tags remain private.

**Generated outputs.**

| Source | Checked-in output |
|---|---|
| Payload names and fields | Three report `TypedDict` classes plus separate estimate and failure dictionaries, shared completed fields, narrow unions and exact dictionary validators |
| Ordered fields for each compact layout | Fixed-length Python tuple alias, positional unpacking, Rust packing order, length and named offsets for the native checker |
| Field types | Direct calls to exact scalar and nested validators, using the original payload and preserving existing error categories |

The field list specifies the order of the values. Generate the discriminator from the payload name separately. Select the permitted representation and layout through the bound route and protocol version. Reject incompatible adapters before source acquisition and reject wrong lengths before indexing.

**Validation boundary.** Check raw payloads before trusting typed access. Generate checks for exact container and key types, key sets, tags, tuple lengths, nullability and scalar domains. Perform context-sensitive checks such as the cap, worker ceiling, scope, actual route, summary totals, managed workspace and output presence in shared code. Check lengths against applicable bounds before walking nested data. Integrate the helper calls into existing validation passes. Avoid validating the same retained findings again in Python after native verification. Do not load the specification, inspect type hints or allocate a dictionary for a compact result during execution.

**Change detection.** Reject unknown or duplicate fields, invalid type names, reserved derived fields, incompatible shared definitions and ambiguous layouts before writing. Check deterministic regeneration and require a protocol version change for incompatible layouts. Keep an independent fixture with known field values and positions. For example, a cap-zero scan with summaries disabled can have 31 rows and 7 findings. Swapping those two integers still passes unsigned type checks. Compare the native producer, native checker and Python interpretation with the fixture and the equivalent dictionary. Generating all three from one list cannot by itself detect a mistake in that list.

##### Native adapter results

The 0.13.0 native data and Arrow metadata paths pack tagged report tuples directly. The metadata path also packs each retained issue as a tuple, including when validation stops at a schema mismatch.

**Agreed direction.** Choose the representation at the point where a result is produced. Native code packs a compact tuple directly from checked values. Python implementations produce generated `TypedDict` dictionaries. A Python adapter can return a dictionary during preparation and forward a native tuple unchanged during execution. Bind the allowed forms separately for each route. Both go directly to the same checked report construction paths. Never convert one form into the other just for dispatch.

**Report tuples.** Use the dictionary `kind` string as the first tuple element, followed by the ordered fields in `payloads.toml`. Use exact strings and generated `Literal` aliases. The three tags identify result layouts and remain private. They do not determine the public status.

| Slot zero | Remaining slots in order | Total slots |
|---|---|---|
| `"unsupported"` | Feature, path, rule ID | 4 |
| `"metadata"` | Error count, issues, managed bytes, capacities, summary | 6 |
| `"data"` | Rows, error count, issues, managed bytes, capacities, effective workers, backends, summary | 9 |

Use one exact, lowercase Python string at slot zero. Reuse the generated tag object per interpreter. The tag permits explicit dispatch when an Arrow operation can finish at metadata or data. Verify exact tuple type and nonempty length, then the exact tag, allowed route and expected width before accessing payload fields. Never dispatch by width alone. The [0.12.2 data tuple](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-pyo3/src/wire.rs) also has nine slots but starts with a row count and includes the requested worker ceiling. The 0.13 layout gets that ceiling from the request. Set the private adapter protocol to `2` for all packages. Bind the operation and accepted result layouts before acquisition. The old nine-slot layout must fail even if passed to a version 2 consumer.

**Other results.** Apply the tuple convention to native structural results while keeping separate meanings and validators.

| Path | Treatment |
|---|---|
| Support checks | Pass through a Python preparation rejection as a dictionary. Use the unsupported tuple only where native code makes that decision. Keep the prepared callable and public support result separate. |
| Workspace estimates | Use `("estimate", required_bytes, capacities, estimate, effective_workers_upper_bound)` or the equivalent Python dictionary. A capability rejection follows the unsupported path. Keep estimates outside the report outcome matrix. |
| Operational failures | Transport an existing structured failure as `("failure", code, detail, cause)` or the equivalent Python dictionary with `kind="failure"`. Retain checked code-specific detail shapes and exception chaining. Propagate direct exceptions including memory failures and interrupts. A readable schema mismatch follows the metadata path. |
| Normalization | Preserve the existing outer pair of result and output. Apply the convention to the report payload only. Keep user dictionaries, lists and Arrow objects in their intended representations. |

The estimate and failure layouts each use their own validator. An unknown estimate carries `required_bytes=None` and empty capacities. Failure details must match a supported failure code before translation. Reserve `estimate` and `failure` for their own channels. Exclude them from the public enum registry and the three report paths. Generate the retained issue layouts from the wire types, including the bounded coordinates needed for lazy messages. Use exact tags at result boundaries only. Nested records with a single known layout need no discriminator.

**Direct packing.** Include retained metadata issues in the native work. The [0.12.2 Arrow producer](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-arrow/src/arrow_report.rs) builds a report dictionary and an individual dictionary per issue. Pack immutable issue tuples at the source. Reuse existing compact nested layouts where applicable. Changing only the outer container after constructing the dictionaries would retain their allocation costs. Verify cold and warm costs, allocations and ownership before drawing performance conclusions.

#### Report fields and statistics

**Agreed direction.** Keep the validation result directly on `ValidationReport`. Group the worker and workspace fields in two frozen, slotted values. Give each fact a single public location. All three operations use the same layout, including empty, unsupported and metadata-only results.

| Access | Meaning |
|---|---|
| `report.operation`, `report.status`, `report.stage`, `report.valid` | What was requested, what completed and whether it passed |
| `report.rows_examined`, `report.error_count`, `report.errors`, `report.truncated` | Coverage, exact count and bounded sample |
| `report.failure_summary` | Optional exact counts by field and code |
| `report.unsupported` | Reason a capability was unavailable |
| `report.execution` | `ExecutionStats` for scan workers and kernel selection |
| `report.workspace` | `WorkspaceUsage` for this operation's managed reservations |

```python
options = lc.ValidationOptions(max_errors=0, summarize=True)
report = lc.records.read([
    {"order_id": 1, "quantity": 0},
    {"order_id": 2, "quantity": -1},
]).validate(Order, options=options)

assert report.error_count == 2 and report.errors == () and report.truncated
assert report.failure_summary is not None
assert [(group.field, group.code, group.count) for group in report.failure_summary] == [
    ("quantity", "lower_bound", 2)
]
assert report.execution.effective_workers == 1
assert report.workspace.managed_bytes <= report.workspace.limit_bytes
```

##### Failure summary

**Scope.** In 0.13, `summarize` defaults to `False` and works on records and Arrow as in 0.12.2. JSON and embedded decoders return unsupported. Exact `error_count` and ordered details still apply everywhere in 0.13. So the commit, embedded payload, forward parse and workspace rules in [exact summaries for JSON](#exact-summaries-for-json) and the [bounded checkpoints](#bounded-checkpoints-for-provisional-findings) govern totals and details on JSON and embedded JSON in 0.13, with summaries disabled. Phase [0.16](phases/0.16.md#alias-conflicts-and-json-summaries) schedules opt-in JSON reader groups. The [exact summaries phase](phases/exact-summaries.md) covers embedded groups and the sections from [checkpoint change bitsets](#checkpoint-change-bitsets) through [one registry for all summary counts](#one-registry-for-all-summary-counts), and [compact summary counters](#compact-summary-counters) through [cost of the summary default](#cost-of-the-summary-default). It also decides whether to turn summaries on by default. The [diagnostic definitions](#diagnostic-definitions-and-lazy-formatting) and [public diagnostic codes](#public-diagnostic-codes) are part of 0.13.

**Agreed direction.** Target `ValidationOptions(summarize=True)` as a later default once the [default-on criteria](phases/exact-summaries.md#decision-on-exact-summaries-by-default) pass. Then use `True` across `validate`, `normalize` and `check_schema` and preserve explicit opt-out. Select one default for the release. Never vary it by adapter, data, worker count, model width or remaining budget. Use the same default for capability checks, estimates and execution.

Every completed check provides an exact `error_count`. Set `summarize` per operation, including on repeated calls in the same session. Keep `failure_summary: tuple[FailureCount, ...] | None` directly on the report. The settings below are explicit and work under either default.

| Requested diagnostics | `max_errors` | `summarize` |
|---|---|---|
| Total and bounded sample | Default | `False` |
| Total only | `0` | `False` |
| Total and exact groups | `0` | `True` |
| Total, exact groups and bounded sample | Positive cap | `True` |

Choose before a one-pass scan. A sample cannot recover counts beyond its cap. Never replay the source or switch summary availability based on whether errors fit the sample. A report with exactly one detail can still summarize thousands of failures.

**Reservation cost.** The [0.12.2 counters](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-engine/src/summary.rs) use 32 ordinary 64-bit counters per field group. For 1,024 flat fields the [Arrow planner](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-core/src/workspace.rs) reserves 256 KiB for one group table and 2.25 MiB for a plan with eight local tables plus the aggregate. These figures cover ordinary summary counters only. They illustrate the baseline cost even on valid input, independent of the row count or detail cap. Measure the 0.13 implementation separately.

When disabled, omit dedicated summary counters and reduction work. When enabled, use the same options for support checks, workspace estimates and execution. Reserve summary scratch under `max_workspace_bytes` before use. Insufficient workspace raises `MemoryBudgetError`. A route lacking summary support returns unsupported before automatic acquisition. Such a gap in an otherwise supported built-in operation blocks release. Never return a partial summary.

| Outcome | `failure_summary` |
|---|---|
| Disabled or operation unsupported | `None` |
| Enabled and valid | `()` |
| Enabled and invalid, including schema mismatches | Nonempty tuple of exact counts, even at cap zero |

Each frozen `FailureCount` contains `field_index`, `field`, `code` and `count`. The [public code design](#public-diagnostic-codes) gives `code` the same `DiagnosticCode` type as `ValidationIssue.code`. Group by active top-level model field and code, using Python names. Nested declared failures and item predicates roll up to the top-level field. Unbound findings, including unknown keys, use `None` for both field attributes. Order by declaration index then code, with unbound groups last. Rows, individual list indices, source spellings and rule IDs do not split groups. The counts sum to `error_count` on every completed summarized operation.

##### Exact summaries for JSON

**Agreed direction.** Use the outer operation's compiled group layout, total, detail cap and workspace for both the JSON array reader and [JSON embedded in records](#shared-formats-and-embedded-data). Count a definitive finding once where its primary code becomes known. A private accumulator accepts a top-level field slot or the unbound slot, code and checked multiplicity. Detailed paths and source spellings are needed only for candidates for the ordered sample. Never reconstruct totals from the sample, reparse input to obtain summaries or create a report per payload.

| Finding | Summary group |
|---|---|
| Declared leaf, missing field, conversion or item predicate under `items[2].quantity` | Top-level `items` and the primary code |
| The same logical list under an embedded `payload.items` | Outer `payload` and the primary code |
| Invalid row, unknown key or other unbound failure | `None` and the code, including extras inside nested objects |
| Malformed embedded JSON | The containing top-level field and `invalid_json`, once per malformed payload |

**When to commit.** Apply these rules to exact totals and details in 0.13, to JSON reader groups in [16D](phases/0.16.md#alias-conflicts-and-json-summaries) and to [embedded groups](phases/exact-summaries.md) when scheduled. Count missing fields after object closure. Resolve disabled names, aliases and duplicates before committing field results. Add forbidden extras in bulk even when no names are retained. Count predicate findings by code before any detail truncation. Where ordered dataset rules run on JSON, after the [follow-up phase](phases/record-dataset-rules.md), update them only from resolved row operands and count end-of-source findings exactly once. A malformed top-level document, including a repeated decoded key, raises `JsonDocumentError` and publishes no report or output.

**Embedded payloads.** Resolve the outer dictionary's keys before invoking a field decoder. For each selected payload keep counts and candidate details provisional until the decoder checks the end of input. On complete syntax success commit the contributions exactly once, even when logical validation failed. See the [checkpoint rules](#bounded-checkpoints-for-provisional-findings). On malformed syntax, trailing content or a repeated decoded key, drop every provisional contribution for that payload and emit one `invalid_json` at the containing field. Keep sibling findings. A valid JSON value with the wrong model shape follows ordinary validation. Limits, cancellation, overflow and allocation failures abort the operation. They cannot become `invalid_json`. Preserve the outer row and Python path. Never count list elements as outer rows.

**Single-pass JSON.** Validation and normalization visit members in wire order. The scanner orders bounded findings by declaration and retains operands for deferred checks. When a later spelling can invalidate an earlier field, the scanner holds its contributions separately until the object closes. A late conflict replaces tentative findings with the name error and preserves qualifying sibling details. Ignored branches still undergo syntax checks. Duplicate decoded keys and distinct aliases produce different errors. Normalization orders the output by declaration and discards tentative output on failure.

**Workspace.** Preflight the maximum simultaneously live provisional slots from the schema and depth limits. Reuse them across sibling items and completed payloads. Each unresolved scope needs only reachable checked counts and at most its share of the candidate prefix, conservatively up to `max_errors` candidates per independently replaceable scope. Include all simultaneously live prefixes, bounded paths, parser key storage, operands and merge scratch in the estimate. Only the final report can materialize Python issues, with one global cap. At cap zero reserve no candidate details. With summaries off keep only the totals and ordering state necessary for identical reports. Avoid an input-sized key map, per-item count list or second decoded tree. Bound duplicate-key tracking by parser limits. Charge provisional normalized values to the separate output limit and discard the entire output on failure.

**Late syntax example.** For positive integer quantities and a required embedded `items` list, compare these two record fields.

| Outer row | Payload | Committed findings |
|---|---|---|
| 0 | `[{"quantity":0},{"quantity":-1}]` | Two `items/lower_bound` |
| 1 | `[{"quantity":0},` | One `items/invalid_json` |

With summaries enabled there are two examined rows and three failures. At cap one the only detail has row 0 and path `("items", 0, "quantity")`. At cap zero the totals and both groups stay identical. Normalization returns no output. The same broken syntax in a top-level JSON document aborts the call.

##### Bounded checkpoints for provisional findings

**Agreed direction.** Use the operation's existing counter slots and preallocated undo storage for work that can be undone in reverse nesting order. Open a checkpoint at a recoverable boundary, such as an embedded JSON payload. Ordinary array items need no checkpoint. A fatal top-level parse error discards the whole operation.

1. **Begin.** Save the exact total and the current undo and detail boundaries. On the first positive change to a writable group in this scope, save its previous value before mutation. The [change bitset](#checkpoint-change-bitsets) makes the slot identity implicit. Use bounded first-write tracking per active scope. Repeated increments, including bulk additions, require no further entries for that slot in this scope. Include shared unbound groups. When summaries are disabled only the total and necessary validation and detail state remain.
2. **Commit.** Leave the already applied counts in place. For a nested commit keep the earliest saved value needed by the parent for each touched slot. Preserve the parent's own earlier snapshot when both touched the same slot. Release child tracking. Uncommitted results cannot update independently owned kernel totals, dependent dataset state or externally observable output.
3. **Roll back.** Restore saved slots, first-write tracking and the exact total. Discard provisional details and operands. Preserve lazy initialization semantics. A previously unused array may retain its reserved capacity but no tentative counts. After restoring a malformed payload, record one `invalid_json` in the enclosing scope. Never undo consumed input, parser limits or resource charges by rewinding counters. Overflow, cancellation or resource failure aborts the operation.
4. **Defer independently replaceable fields.** A later alias can invalidate an earlier field after sibling work has intervened. At the end of the first candidate value, compute each touched slot's checked difference and the total difference. Restore the checkpoint immediately and keep those differences in its reserved entries, with the field's bounded detail candidates. At object closure apply a surviving contribution once through the enclosing accumulator, or discard it and record only the winning name error. Keep operands provisional until resolution. Never restore an old field snapshot over a sibling.

**Detail order.** A saved sample length suffices only for append-only work that cannot replace existing entries. For ordered insertion keep a separate provisional prefix in reserved native scratch and merge it in logical order only on commit. At cap two, suppose an unresolved earlier field could contribute two issues before a sibling. If it becomes a duplicate, its single `duplicate_field` leaves room for the sibling. Retaining only the tentative global first two would lose that issue. Discarding provisional details must preserve every previously eligible candidate. Retain no details at cap zero.

**Cost.** One million violations of one code in a single embedded list require one saved slot for that scope. Before acquisition check the worst-case sum of reachable mutable slots across simultaneously active and pending scopes. Include any mapping metadata, old values or pending differences, scope tracking, detail prefixes and merge space. Release entries as scopes resolve. A sparse log can save initialization and copying while costing more reserved bytes than a compact array of reachable counters. Compare both layouts before adoption. Never allocate an entry per finding or grow history with completed rows.

##### Checkpoint change bitsets

**Agreed direction.** Share a prepared [counter layout](#compact-summary-counters) and a checked allocation for checkpoint storage within each operation. Assign a disjoint bit range and saved-value range to each simultaneously live checkpoint or detached contribution. Give independent workers separate storage. The same counter can have different saved values in nested scopes. A single changed bit per operation-wide counter would lose that distinction.

**Layout.** Number each scope's reachable writable groups from zero in a stable order, including shared unbound groups. Reuse the prepared field and code layout to translate local indices to counter slots. Charge any additional translation data once in the plan. Reserve `R` saved 64-bit values for `R` reachable groups. The dense-slot baseline below uses `ceil(R / 64)` change words. The [direct code-bit layout](#tracking-changes-by-diagnostic-code) starts with one change word per nonempty field and code-word pair. The [shared word](#sharing-a-change-word-for-field-and-unbound-codes) can reduce this count. The exact total is saved separately. No group storage is needed when summaries are disabled or no group needs undo.

- **First write.** For a positive increment, test the local bit. If clear, save the old count at that local index and set the bit. Apply checked increments as usual. Saving zero is valid. Ignore zero increments. Reuse initialized storage and clear the change words on reuse. Never read a saved value behind a clear bit.
- **Commit.** Leave live counts unchanged. Enumerate the child's set bits. Translate each to the parent's local index by group identity. Where the parent bit is clear, transfer the child's saved value and set the parent bit. Where it is set, preserve the parent's earlier value. For dense slot bits, combine bitsets directly only for identical layouts.
- **Rollback.** Restore the exact total and only the slots behind set bits. For a parent starting at 10 and a child starting at 11, a child rollback restores 11 and a later parent rollback restores 10.
- **Detach.** For each set bit restore the old count and replace the saved value in place with the checked difference. Keep this range reserved with its own bitset and total difference until merge or discard. Apply a surviving difference through the enclosing first-write logic. Pending and active slices cannot overlap. Candidate details and their logical merge order follow the [checkpoint rules](#bounded-checkpoints-for-provisional-findings) independently of slot order.

**Why index by reachable group.** Appending saved values in encounter order loses the mapping when the first writes arrive at slots 5 and 1 and set bits are later visited as 1 and 5. Keeping only changed values in bit order requires ordered insertion or extra indexing. Both designs must reserve for every reachable group in the worst case. Prefer fixed positions within the compact layout.

| Reachable groups | 16-byte undo entries | Change words plus saved values | Plain 64-bit counters |
|---|---:|---:|---:|
| 1 | 16 B | 16 B | 8 B |
| 8 | 128 B | 72 B | 64 B |
| 32 | 512 B | 264 B | 256 B |
| 64 | 1,024 B | 520 B | 512 B |
| 65 | 1,040 B | 536 B | 520 B |

These are illustrative worst-case payload sizes per scope. The log column assumes a padded 16-byte entry and excludes separate first-write tracking. Include actual capacities, alignment, layout metadata, totals, frame headers, candidate prefixes and temporary merge space in preflight. The bitset saves space relative to that log. A plain provisional counter array remains slightly smaller. Measure first use, sparse updates, rollback and reuse against the plain array baseline.

##### Checkpoint reachability

**Agreed direction.** Reserve undo space only for summary groups that could change while this checkpoint is responsible for them. Determine the set during operation preparation, before automatic acquisition. Use the same plan for workspace estimates, runtime updates and rollback. Analyze the prepared operation without sampling input. Keep the full operation's aggregate counters separate.

1. **Bind the route.** Resolve the reader, active fields, aliases, exclusions, extra policies, format overrides, conversion mode, rule scopes and counter ownership. The compiled model can share structural information. Bind a reused child to the correct outer field at each occurrence. `max_errors=0` changes detail storage only. Disabled summaries need no summary undo slots.
2. **Collect possible writes.** For each recoverable scope include its own direct and bulk counter updates and the contributions that can reach it from a committing child or a later merge of pending work. Use the same group identities as the report, including unbound codes. Compute the union from children to parents. Deduplicate by group across alternatives, list items and repeated rules. Include both sides of an input-dependent choice. Never size from the observed failure rate or the first item.
3. **Place replacement findings at their actual write point.** A payload's own `invalid_json` is emitted after restoring that checkpoint. Account for it in the enclosing accumulator. Likewise a field's late `duplicate_field` or `forbidden_name` is resolved by its enclosing object. A descendant's replacement can still be reachable inside an ancestor. Exclude unrelated siblings, rules finalized outside the scope, fatal exceptions and groups derived solely from an already saved total. Never let a provisional write escape into an independently committed counter.
4. **Assign local slots.** Prefer the [field masks](#mapping-checkpoint-slots-with-code-masks) with dense local indices. For a single-root payload, the field's reachable codes and unbound codes can use separate masks. Translate by group identity on nested commit and merge. Share immutable shapes when safe. Avoid a full operation-wide reverse map per scope. Charge any added metadata. If precision is uncertain, reserve a proven superset, up to the whole writable layout. Treat an actual unplanned write as an internal error before mutation. Never silently lose a count or expand the plan mid-pass.

**Example.** A strict embedded `items` list can contribute `(items, lower_bound)` from any number of invalid quantities, plus `(None, extra_field)` if nested extras are forbidden. Ignoring those extras removes that source of the unbound group. A price failure outside the payload and an outer group closure need no payload slot. If the complete prepared set has six writable groups, the saved values and one dense change word require 56 bytes. Tracking 1,024 operation-wide groups in that same checkpoint would require 8,320 bytes. These are illustrative undo payloads, excluding the aggregate, layout metadata, headers and candidate details.

**Peak live storage.** Sum disjoint ranges for overlapping lifetimes even when they touch the same group. Reuse ranges after release. Sequential payloads or list elements need the largest child reservation. An unresolved alias can keep a detached contribution alive across later siblings. Reserve its retained portion until resolution. Never multiply by row count or list length.

For siblings processed one at a time in arbitrary order, let `P[i]` be each child's peak bytes including descendants and `D[i]` its reserved bytes held until the object closes, with `0 <= D[i] <= P[i]`. A sufficient child reservation is `sum(D) + max(P[i] - D[i])`, using zero for an empty maximum. Give each child its own retained range and share temporary space. Add the parent's own storage and any simultaneous merge scratch. For peaks of 32, 24 and 40 bytes with 32, 24 and 0 retained, a 56-byte parent needs 152 bytes including children. Use this bound only for compatible lifetimes and checked, aligned layouts. Account separately for concurrent workers, parser state and ordered candidate prefixes.

##### Mapping checkpoint slots with code masks

**Agreed direction.** Reuse the [packed counter layout](#compact-summary-counters) for both operation counts and checkpoint snapshots. The [0.12.2 ordinary counters](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-engine/src/summary.rs) use dense arrays. Use mask-based addressing for 0.13. Keep three roles distinct.

| Mask | Meaning | Lifetime |
|---|---|---|
| Operation field | Codes with writable packed counters for this top-level field | Immutable prepared operation |
| Checkpoint field | Subset this checkpoint may modify for the same field | Immutable prepared scope |
| Changes | Groups with a saved value, tracked by dense slot or by diagnostic code | Mutable per live checkpoint |

**Forward lookup.** Assign each code a stable internal bit. For a nonzero single bit `b`, check membership before using `base + popcount(mask & (b - 1))`. Use the operation mask and field base for the aggregate, the checkpoint mask and local base for the saved value. Check both lookups before mutation. Never rank the mutable change bits. A repeated increment cannot change the slot. When masks are identical, reuse the same rank. Hoist fixed indices into prepared rules where this avoids repeated work without duplicating large tables.

| One field, bit 5 selected | Mask | Set bits in storage order | Rank |
|---|---|---|---:|
| Operation | `10110111` | 0, 1, 2, 4, 5, 7 | 4 |
| Parent | `10110010` | 1, 4, 5, 7 | 2 |
| Child | `10100010` | 1, 5, 7 | 1 |

At operation base 40 and local bases zero, the same code uses aggregate slot 44, parent slot 2 and child slot 1. A child commit transfers the previous value only if the parent has no snapshot for this group.

**Dense-slot baseline.** During rollback, commit or detached merge, visit each affected field's slice of changed slots. Subtract its local base to obtain the zero-based rank within the field. Recover the corresponding set bit in the immutable checkpoint mask. For example, child rank 1 selects bit 5. The [shared position table](#one-lookup-table-for-loading-and-diagnostics) can select it by skipping bytes using their population counts and indexing the qualifying byte. For dense changes, compare walking the reachable bits in order with a running local index. Once the code is known, rank it in the destination mask for the same field. Preserve earlier parent snapshots and keep report ordering independent of numeric bit order.

**Metadata and bounds.** A single-root payload inherits its bound field identity. Its first local base is zero. Place any unbound block after the field's reachable codes and derive its local base from their population count. Omit empty blocks and share identical masks. For other layouts retain a short ordered list of participating fields with masks and bases. Never conflate a field with an unbound group or two occurrences of a reused model. For codes spanning multiple words include the population of earlier words in the rank and bound every shift. Validate subset relationships on preparation and checked indices before writes. Exclude groups owned elsewhere. If a destination is missing, fail before mutation.

This removes most explicit slot pairs when a mask describes several counters. Small sparse layouts can cost more in field descriptors than a short index list. Compare total incremental metadata against a compact direct map, including alignment, bases, multiword prefixes and plan reuse. The addressing scheme leaves saved-value capacity unchanged. Size the change bits for the selected representation.

##### Tracking changes by diagnostic code

**Agreed direction.** For each nonempty 64-code word of a checkpoint field, track mutable `changed` bits in the same code positions as the immutable `reachable` bits. Require `changed & ~reachable == 0` for each logical group. Keep unbound codes logically distinct. A bit identifies a group only together with the top-level field or unbound identity and the code-word number. Share the immutable layout across calls where compatible. Never share live bits between checkpoints.

**First write.** Check the code belongs to both the reachable and operation masks before updating anything. Test its bit directly in `changed`. Only on the first positive update compute the saved slot by ranking the bit in `reachable`. Save the previous aggregate value there and set the bit. Later updates can skip the local rank. The aggregate still needs its own checked slot. Use a base including the population of earlier words. Never rank the evolving change mask.

**Example.** With the child mask `10100010`, saved positions 0, 1 and 2 correspond to code bits 1, 5 and 7. First writing code 5 then code 1 gives `changed = 00100010`. The snapshot for code 5 stays at position 1 throughout. Position 2 remains untouched.

- **Rollback.** Enumerate only set code bits in each changed word. Rank each in the immutable checkpoint and operation masks to locate its saved and live values. This removes reverse selection from the dense slot index. Restore the exact total separately.
- **Commit.** Match words by field identity and code range. Verify all transferred bits are reachable in the parent. Compute `transfer = child_changed & ~parent_changed`. For each transfer bit copy the child's saved value to its independently ranked parent slot. Then combine the changed words with OR. Do not overwrite earlier parent snapshots or add the committed counts again.
- **Detach and merge.** Keep the same code bits when replacing saved values with checked differences. Apply every pending difference through the enclosing first-write logic, even for codes the parent already touched. The transfer filter applies only to snapshots. Restore logical issue order separately from code-bit iteration.

**Reservation before sharing.** For `R` reachable groups across `W` nonempty field and code-word pairs, the payload is `8 * R + 8 * W` bytes. For six groups in one word this is 56 bytes. Five field codes and one unbound code cost 64 bytes. A wide scope with one code on each of 32 fields costs 512 bytes versus 264 with dense slot bits. Compare direct code bits first for single-root payloads. Keep the dense representation as a benchmark baseline for sparse multi-field layouts. Use the selected size in all peak-live calculations. No additional public setting or instruction-specific implementation is needed.

##### Sharing a change word for field and unbound codes

**Agreed direction.** Share a change word for one top-level field and its unbound groups when their bit positions are disjoint. The [internal assignment](#distinct-bit-positions-for-field-and-unbound-codes) guarantees this for the ordinary data codes below. For a general layout, compare its immutable field mask `F` and unbound mask `U` in the same 64-code range during preparation. If both are empty, allocate no change word. If `F & U == 0`, use a single live word `D` with ordinary code bits. If any code can reach both groups, reserve separate words for that range. Use reachability even when input happens to touch only one side. Keep the separate layout for multiple field identities. Never share mutable words between simultaneously live checkpoints, pending contributions or workers.

**Example.** With `F = 00100110`, `U = 00010000` and `D = 00110000`, the field changed at bit 5 and the unbound group at bit 4. If bit 5 were reachable in both groups, setting that bit alone could mean the field, the unbound group or both changed. Even two reachable counters can require two words to preserve their original bit positions.

- **Write.** Validate the requested field identity and code against its own immutable mask before testing or setting the direct code bit. A check against the union alone would accept writes to the wrong group. Require `D & ~(F | U) == 0`. Keep the existing packed saved-value order. Rank field bits in `F` and unbound bits in `U` with the unbound base after the field slots.
- **Resolve.** Recover logical changes with `D & F` and `D & U`. Use the same logical views for separate words. Roll back, transfer snapshots or merge detached contributions by field identity and code range. A child can share a word when its parent cannot. Never OR a combined child word into a single side of a split parent. Preserve the parent's earliest snapshot and apply every detached difference once.
- **Reserve.** Choose storage before acquisition, with the same choice in estimates and execution. Keep the two immutable reachability masks. The saving is one mutable 64-bit word for each eligible range where both sides are nonempty. Five field slots plus one disjoint unbound slot take 56 bytes instead of 64 for saved values and change bits. A field-only layout saves nothing. Check actual alignment, any extra mode metadata and peak overlapping lifetimes. Compare with always using separate words before adoption.

##### Distinct bit positions for field and unbound codes

**Agreed direction.** Assign an internal position to each supported pair of summary owner (field or unbound) and diagnostic code. Reuse that assignment in the ordinary operation masks, scope reachability and change words. Keep the actual top-level field identity in the prepared binding. Use one shared registry with checked forward and reverse mappings. Internal positions have no effect on public code strings, existing diagnostic tags, issue scope or report ordering.

The [0.12.2 diagnostic enum](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-engine/src/diagnostics.rs) has 38 codes. Its [ordinary summary table](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-engine/src/summary.rs) covers the first 32 through `predicate_null`. The ordinary layout takes 37 positions. The table includes the [extension to dataset and schema findings](#one-registry-for-all-summary-counts). Those additional positions stay outside ordinary JSON checkpoint masks.

| Bits, zero-based | Owner | Internal assignment |
|---|---|---|
| 0–26 | Field | Existing ordinary codes through `invalid_uuid`, in tag order, omitting `invalid_row`, `extra_field` and `invalid_key` |
| 27–28 | Field | `predicate_failed`, `predicate_null` for item predicates |
| 29–31 | Field | `duplicate_field`, `forbidden_name`, `invalid_json` |
| 32–34 | Field | `dataset_null`, `not_monotonic`, `sequence_step` |
| 35–36 | Field | `field_order`, `physical_type` |
| 37–54 | Unassigned | 18 spare positions for future pairs |
| 55–57 | Unbound | `group_count_bounds`, `group_key_order`, `group_sum_bounds` |
| 58 | Unbound | `duplicate_field` for repeated source columns without a declaration binding |
| 59–61 | Unbound | `invalid_row`, `extra_field`, `invalid_key` |
| 62–63 | Unbound | `predicate_failed`, `predicate_null` for row predicates |

**One word.** Ordinary findings use 32 field and five unbound positions. Check the assignment once for uniqueness, complete coverage of ordinary writers and disjoint owner ranges. Allocate field positions from the low end and unbound positions from the high end. For a single-root scope prepare `reachable = F | U`. All reachable field bits precede all unbound bits, so `popcount(reachable & (bit - 1))` gives the dense local saved-value index for either owner. Test reachability before mutation. Use the owner's own mask and base for the operation-wide counter. An item and row predicate with the same public code have distinct bits and saved values. Only allocate slots for pairs actually reachable in the scope. A payload's own `invalid_json` still belongs to its enclosing accumulator after rollback.

**Limits.** A single change word already costs eight bytes under the disjoint-mask plan. Fixed assignment removes its per-scope collision choice and permits one immutable reachability word. Check alignment and actual metadata before claiming further savings. Multiple top-level fields still require distinct bindings. Use unsigned 64-bit operations through bit 63. Reserve no high bit for a sentinel. Require an explicit registry update for any new pair. If the inventory outgrows one word, extend the internal layout before enabling the new writer. Never truncate a mask, reuse a live bit or cap public diagnostic coverage.

##### One registry for all summary counts

**Agreed direction.** Use the [same registry](#distinct-bit-positions-for-field-and-unbound-codes) for ordinary data, ordered dataset rules and schema mismatches. The 43 public code strings require 46 positions, comprising 37 field and nine unbound assignments. Only `predicate_failed`, `predicate_null` and `duplicate_field` have two owners in this inventory. Keep the field index outside the bit. Two fields can use the same bit while contributing to distinct counters. Keep stage, scope, path, source position and rule ID on the report or issue. They never split a summary group.

**Dataset rules.** Preserve the [0.12.2 ownership rules](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-core/src/dataset.rs). Count operand nulls, monotonicity and sequence failures against the operand field. Count a reversed group key and closed group count or sum failures under `None`, even when the sum has a named operand. Keep rule state across batches. Record each definitive finding once, including closures at the next group and at end of input. Multiple rules with the same owner, field and code add to the same counter. Reuse an exact rule-engine total where available. Never increment a packed copy as well.

**Schema checks.** The [0.12.2 Arrow matcher](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-core/src/schema_match.rs) has five mismatch codes. Reuse field `missing_field` and unbound `extra_field`. Add field `field_order` and `physical_type`. Repeated physical spellings use unbound `duplicate_field`. Each additional distinct accepted spelling for the same active field uses field-owned `duplicate_field`. Order duplicate findings by original source index, including duplicates of ignored names. Exclude ambiguous fields from type and relative order checks. A disabled spelling uses field-owned `forbidden_name`. Resolve precedence before counting. The issue's declaration binding and summary owner must agree.

Count from the final comparison independently of detail capacity. If an ordered-name shortcut abandons previously checked types on a later name mismatch, discard the shortcut's grouped counts, total and details together before general matching, or confirm all names before recording any type mismatches. A failing metadata stage returns zero examined rows and never starts the data scan. A successful metadata check contributes no counts to the subsequent data stage.

**Execution.** Plan separate reachable masks for metadata and data. Reuse scratch only where lifetimes permit. Shared registry entries do not force shared mutable state. Bind every writer to a checked field or unbound slot, or to its existing exact count owner. Preserve checked totals, bounded samples and declaration-then-code-name presentation independently of bit order. The extra registry positions require no additional saved values in checkpoints that cannot modify them. Exceptions and unsupported requests have no registry entries. At cap zero an enabled summary still reconciles to the exact total.

##### Diagnostic definitions and lazy formatting

**Agreed direction.** Author one private, version-controlled catalog of reportable findings, for example `diagnostics.toml`. Give each public code one definition. Within it, declare a bit once per owner and list the exact scope and owner combinations with their message policies. A scope says where the check ran. An owner says which summary group receives the count. Independent lists of scopes and owners would allow invalid combinations.

An illustrative entry for an ambiguous code follows. These are internal definitions, with no user registration API.

```toml
[diagnostics.duplicate_field]
bits = { field = 29, unbound = 58 }
uses = [
  { scope = "field",  owner = "field",   message = "More than one key identifies this field." },
  { scope = "schema", owner = "field",   message = "More than one column identifies this field." },
  { scope = "schema", owner = "unbound", message = "The source column name is repeated." },
]
```

**Registry coverage.** The following groups describe the initial audit of 43 codes, 46 owner/code pairs and 50 allowed uses. Generate the reference table from the catalog during implementation. Scope `schema` requires the `metadata` stage. Every other scope requires the data stage. A field owner requires a bound top-level declaration. For unbound findings retain any permitted containing path separately from the absent field identity.

| Code or family | Permitted scope → owner |
|---|---|
| Ordinary field bits 0–26 except `missing_field`, plus `invalid_json` | field → field |
| `missing_field`, `forbidden_name` | field → field, schema → field |
| `duplicate_field` | field → field, schema → field, schema → unbound |
| `extra_field` | row → unbound, schema → unbound |
| `invalid_key`, `invalid_row` | row → unbound |
| `predicate_failed`, `predicate_null` | item → field, row → unbound |
| `dataset_null`, `not_monotonic`, `sequence_step` | dataset → field |
| `group_count_bounds`, `group_key_order`, `group_sum_bounds` | dataset → unbound |
| `field_order`, `physical_type` | schema → field |

**Implementation boundary.** Generate checked-in Rust and Python data from the same catalog in a maintenance step. Generate native code identities, public names, allowed uses, bit mappings and presentation order. Generate Python validation metadata and lazy message recipes for the common report layer. Include generated sources in standalone package builds. Check regeneration in CI. No catalog file read, generator invocation, optional adapter import or Python callback is required during a scan. Keep wire tags separate from bit numbers. Validate compatible adapter metadata when binding. The independent oracle and hand-authored display examples must stay independent of the generator.

**Counting.** Select a legal use during preparation or through a generated typed constant for a dynamic finding. An adapter supplies the actual field binding and coordinates. The engine still decides rule precedence, eligibility, exact counts and execution order. Validate the selected use even at cap zero, when only counts survive. Preserve the existing packed counter planner and single-owner rule. No per-finding string lookup or template allocation in the scan. Raise `AdapterProtocolError`, a `LicaniusError`, on an unregistered native use, incompatible adapter or inconsistent adapter result. Exclude exceptions and unsupported reasons from the catalog.

**Display.** Each use selects fixed text or a closed, typed message recipe. Store the generic sentence, permitted variants and allowed arguments in the catalog. For example, `lower_bound` permits strict and inclusive numeric templates and a generic fallback. The [shared rule description](#constraint-specific-messages) selects the effective comparison. A code alone cannot distinguish `Gt(0)` from `Ge(0)`. Require a matching description before showing an operand. Forbid unrestricted expressions, attribute traversal, arbitrary substitutions, input values and user callbacks. Keep escaping, numeric formatting, pluralization, location and byte limits in the shared formatter. Resolve the recipe only on `issue.message` or `str(issue)`, with no extra public attributes or per-issue rendered cache. The generic unknown-code fallback applies only to displaying an already available issue. It cannot authorize an unregistered summary contribution.

##### Public diagnostic codes

**Agreed direction.** Expose one `lc.DiagnosticCode` class derived from Python 3.11’s [`StrEnum`](https://docs.python.org/3.11/library/enum.html#enum.StrEnum). Type both `ValidationIssue.code` and `FailureCount.code` as `DiagnosticCode`. Every reader returns members of the same class. Users can start with a string comparison and use named members when they want completion or static checks.

```python
import licanius as lc

def is_lower_bound(issue: lc.ValidationIssue) -> bool:
    return issue.code == "lower_bound"

def is_bound_failure(code: lc.DiagnosticCode) -> bool:
    return code in (lc.DiagnosticCode.LOWER_BOUND, lc.DiagnosticCode.UPPER_BOUND)
```

**Generation.** Generate and check in `class DiagnosticCode(StrEnum)` decorated with `@unique`. Use explicit assignments such as `LOWER_BOUND = "lower_bound"`. Use [class syntax recognized by type checkers](https://typing.python.org/en/latest/spec/enums.html#enum-definition). Define the class in one stable, importable module in the shared Python layer and re-export it from `licanius`. Derive uppercase names from the catalog keys and reject invalid identifiers or collisions. Review changes to both member names and string values as public API changes.

**Identity.** The catalog gives 43 members. For example, `DUPLICATE_FIELD` covers all three permitted uses of `duplicate_field`. Scope and field binding still distinguish them. Keep the 46 owner/code bits and 50 permitted uses private. Preserve ordering by code value. Exception codes and unsupported reasons remain separate.

**Python behavior.** A member compares and hashes like its string value and works in string-keyed dictionaries. `str(code)`, f-strings and ordinary JSON encoding use the value. `isinstance(code, str)` succeeds, while `type(code) is str` fails. Pass `code.value` where an exact string is required, including strict string inputs. `dataclasses.asdict()` can retain enum members. Use `lc.DiagnosticCode(text)` to parse a value from JSON or configuration. Unknown strings raise `ValueError`. Type checkers can reject a misspelled member and a raw string passed to a parameter typed as `DiagnosticCode`. Detection of misspellings in quoted comparisons depends on the checker and its settings.

**Report boundary.** Keep exact strings at existing string-based adapter boundaries. Check the wire type and permitted use before publishing a report, including count-only results. Reuse the generated members when constructing retained issues and emitted summary groups. No enum construction or Python lookup per scanned value or discarded finding. Unknown native findings remain execution errors. The display fallback does not introduce an `UNKNOWN` member.

##### Compact summary counters

**Agreed direction.** During operation preparation, enumerate the possible `(top-level field, diagnostic code)` groups for the selected reader and model. Reserve checked 64-bit counters only for groups that need separate storage before scanning. Use the same layout for estimates, execution and reduction. Share immutable lookup metadata across workers. Each call owns its counters. Reuse that storage across batches, with fresh totals for each pass.

For example, after a strict Arrow schema match, a plain required `Int64` field constrained by `Gt(0)` needs ordinary counters for `null_not_allowed` and `lower_bound`. A records reader must also consider missing keys, type mismatches, out-of-range integers and any other possible input findings. Bind aliases, conversion, nullability, field formats and extra policies before selecting codes. A `Range` can produce two codes. Several constraints can share one. Union descendant codes at their top-level field. Include schema, predicate, dataset and unbound groups in the plans that can emit them. Unknown input keys must never create new groups.

**Lookup and reduction.** Compare a shared bit mask and starting offset per group with a direct code-to-slot table. In the mask layout, counting set bits below the requested code gives its position in the packed slice. Resolve fixed counter positions once per column where possible. Skip zero increments. Use checked arithmetic for positive increments and merges across identical layouts. Emit only nonzero entries in declaration and code-name order. Use a conservative superset for uncertain routes or a dense layout when packing costs more. A positive count for an unplanned code is an internal error. Never discard a finding.

**Illustrative workspace.** For 1,024 flat fields, assume 16 bytes per field for one shared mask and offset table, 8 bytes per counter and one aggregate plus one local counter array per parallel worker. A serial plan uses only the aggregate. These calculations cover ordinary counters and lookup storage. Add any separate metadata, unbound and dataset storage, alignment and other reservations for the actual route.

| Ordinary codes per field | Serial | Eight-worker plan |
|---|---:|---:|
| 32, dense baseline without lookup | 256 KiB | 2,304 KiB |
| 2, packed | 32 KiB | 160 KiB |
| 4, packed | 48 KiB | 304 KiB |
| 8, packed | 80 KiB | 592 KiB |

##### Reusing exact kernel counts

**Agreed direction.** Assign one owner to each summary group for the whole operation. A kernel can supply an exact contribution without retaining a running total. Remove a packed counter only when another exact total covers the same group for the entire pass, survives until report construction and is already included in the workspace plan. Keep this choice private to the adapter.

| Information already available | Summary action |
|---|---|
| No possible findings for a group | Allocate no slot. |
| Exactly one possible group across the entire completed check | Use `error_count` directly. Emit nothing for zero. A single possible code per field is insufficient when multiple fields can fail. |
| Existing final total for one field and code | Read it once when producing the report. Avoid a second copy, including for dataset counters that already own their groups. |
| Exact counts for one tile, run, partition or batch | Add each nonzero contribution once to its packed destination. Reuse the count even when the detail sample is full. |
| Aggregate covering several possible codes | Require an exact breakdown before grouping. A combined total or a sample cannot identify the split. |

The [0.12.2 Arrow kernels](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-core/src/arrow_kernels.rs) already count required nulls in bulk. The range summary path produces disjoint lower, upper and non-finite counts for a block. The ordinary range path can return only the combined total. [Encoded runs](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-core/src/encoded.rs) contribute their visible logical length when the entire run has one failure code. Use the exact visible span, respecting slices and null parents. In row-oriented scans, accumulate the primary finding after precedence is resolved. Never use temporary row flags, dictionary cache entries or a physical value count as pass totals.

**Example.** Two batches contribute 3 lower and 1 upper violation, then 2 lower and 4 upper violations for `quantity`. The report must give 5 for each code and 10 overall, even at `max_errors=0`. Fold the four contributions into two running counts. If the kernel already added 10 to the global count, summary reduction must leave it unchanged. Reconstructing the ordered detail prefix must never charge the same failures again.

**Planning and workers.** Select reuse only from guarantees available in preparation. A stream's first batch may be its only batch, but the reader cannot assume that. Support serial and parallel batches in the same pass. Keep worker-local contributions race-free, check overflow and merge them before resetting local state. Include every live counter exactly once in workspace reservations. Preserve the global total, error order, grouped counts and source lifetime across all storage choices.

##### Initializing summary counters on demand

**Agreed direction.** Reserve the full planned counter capacity up front. Initialize each packed counter array only on its first positive contribution. This removes zero-filling and merging of unused counters on successful scans while keeping the same checked reservation for valid and invalid inputs.

1. **Prepare.** For a supported request with summaries enabled, compute the compact layout after kernel reuse. Check sizes, aggregate and worker reservations and workspace limits before automatic acquisition, or before scanning an explicitly opened source. Reserve the backing capacity fallibly and check actual capacity against the budget. Keep the existing checks for requirements discoverable only from source metadata. Disabled summaries and plans with no dedicated slots need no counter array.
2. **Scan.** Distinguish disabled summaries from enabled summaries with no contributions yet. Use a counting strategy that can recover the exact groups from the first row. Keep reserved storage logically empty, for example a safe Rust `Vec<u64>` with reserved capacity and length zero. Skip zero contributions. On the first positive count for a packed group, initialize its owner's vector to the planned length with zeros within reserved capacity and apply the count once. Subsequent contributions use checked addition. Never infer the breakdown from a combined total, rerun a source or rely on a retained issue to trigger initialization.
3. **Reduce.** Give each worker independent reserved storage. Skip empty local vectors. Initialize the aggregate only when a packed count reaches it. Merge before resetting a local vector to length zero while retaining its capacity. Never read stale slots. Keep aggregate totals across batches and reset for each pass. The last partial batch and group closures at end of input can supply the first failure.
4. **Finish.** A successful summarized check returns `failure_summary=()` without enumerating uninitialized slots. Include all counts owned by other kernels even if the packed vector stayed empty. Check exact reconciliation at every detail cap, including zero. Release capacity on every exit.

**Allocation tradeoff.** A budget check alone cannot guarantee later allocation. Deferring the backing allocation until the first failure would avoid that allocation on valid inputs but could introduce a new allocation failure on the last row of a one-pass source. Prefer early capacity reservation for 0.13. Charge reserved capacity in `report.workspace` even if unused. This optimization targets initialization and reduction work. It makes no promise about RSS, allocator zeroing or eliminating summary-aware classification.

**Illustration.** In the four-code, 1,024-field example each array holds 32 KiB. With eight active workers on each of 1,000 valid batches, clearing every local array once per batch would request 250 MiB of cumulative zero-filling. An untouched vector requires no such clears. The 304 KiB illustrative reservation including lookup and aggregate space remains the same. This is arithmetic, not measured memory traffic.

##### Classifying failures in bounded blocks

**Agreed direction.** Start with contiguous, stable Arrow numeric ranges where the existing fast kernel counts exactly the primary failures for a block. One source pass permits examining values in the current borrowed batch again before releasing it. It never permits requesting a batch twice, replaying an iterator, retaining earlier batches or repeating a conversion, parser or user callback.

1. **Select the route.** Reuse exact per-code counts directly. If a combined count maps to one possible group, add it to that group directly. Otherwise use the fast count only if classification can recover the exact split from the same visible values with identical precedence. Retain direct classification for other paths, including row iterators and JSON parsing.
2. **Count a bounded block.** For zero failures, advance without initializing counters or requesting diagnostic details. For a positive combined count, resolve the codes while the block is available. A count gives no positions. Reuse an available failure mask or recheck the bounded block, stopping once all counted failures have been classified. When practical collect eligible details in that same work.
3. **Account once.** Add the block total to `error_count` once. Add the per-code contributions only to their groups. Require the split to reconcile with the total. Treat a mismatch as an execution error. Respect validity masks, null parents, logical positions and non-finite precedence. Keep diagnostic reconstruction independent of counting. Later ordered detail collection never increments totals.
4. **Continue after the cap.** The [0.12.2 scan](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-core/src/arrow_kernels.rs) can count the remaining slice as one unit when sampling stops. For enabled summaries keep bounded blocks or switch to direct per-code aggregation for the remainder, including at `max_errors=0`. Preserve the existing total-only path when summaries are disabled.

For `Range(1, 10)` on integers, `[1, 10, 3]` needs no extra classification. A block `[0, 11, 4, 12]` gives three failures. The exact summary adds one `lower_bound` and two `upper_bound` findings even if no details can be retained.

**When it helps.** For independent failures with probability `p` per value and `B` values per block, the probability of additional classification is `1 - (1 - p) ** B`. At 0.1% failures this is about 23% of 256-value blocks and 64% of 1,024-value blocks. This estimates the fraction of blocks touched again, not elapsed time. Smaller blocks add dispatch overhead and can affect vectorization. Clustered failures behave differently. Compare both sizes with always classifying in one scan. For consistently failing blocks, evaluate a switch to direct per-code counting for subsequent blocks in the same partition. Keep the switch internal and require evidence before adding it.

This strategy requires no input-sized mask. Check any extra scratch and reserve it before use. Keep the batch owner alive through classification, ordered sampling and worker completion. Do not buffer streaming inputs to obtain this optimization.

##### Reusing SIMD failure masks

**Agreed scope for the [exact summaries phase](phases/exact-summaries.md).** Keep existing runtime dispatch and total-only reducers. Express classification with portable comparisons and local masks first. The vector strategies below describe opportunities for compiler vectorization and future tuning. New target-specific kernels require [benchmark evidence](#when-to-revisit-hardware-optimizations).

**Agreed direction.** Start with contiguous, fully valid Arrow `UInt64` slices whose only possible value failures are below or above a prepared inclusive range. The [0.12.2 SIMD reducers](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-core/src/simd.rs) compute an out-of-range mask for each vector and immediately fold it into counts. Their return value loses the positions. The [summary path](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-core/src/arrow_kernels.rs) currently uses a portable per-code scan. Where masks are available, consume them inside the summary kernel and keep the total-only reducer unchanged.

Keep masks local to the current vectors. OR across vectors can test whether a group is clean, but it loses positions and multiplicity. Preserve each vector's contribution separately. The simplest candidate visits only set bits of the combined mask in row order and compares each flagged value with the lower bound. A flagged value at or above that bound must exceed the upper bound. Compare this candidate with the vector alternatives below.

##### Separate lower and upper SIMD masks

**Agreed direction.** Prefer direct comparisons for eligible summary scans. The [integer range preparation](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-engine/src/prepared_range.rs) adjusts exclusive endpoints once and requires `lo <= hi`. For these ranges the lower and upper predicates are disjoint. Evaluate two ways to classify every lane without a scalar value comparison.

| Strategy | Vector operations | Trade-off |
|---|---|---|
| Direct comparisons | Compute `lower = x < lo` and `upper = x > hi` for every vector. | Predictable work. Accumulate both counts without testing each group for failures when no details are needed. |
| Split on demand | Keep the existing `bad = x.wrapping_sub(lo) > hi - lo` mask. Skip clean groups. For affected vectors compute `lower = x < lo` and `upper = bad ^ lower`. | Each lower failure is already in `bad`. The split saves classification work on clean groups but requires a group test and live inputs. |

Use unsigned comparisons, including the sign-bit transformation of both operands for signed AVX2 comparisons. For direct comparisons the transformed input can serve both bounds. Use runtime dispatch and preserve portable fallback for unsupported cases. Keep the conditional split as a future benchmark candidate. Verify parity and benefit on each backend before enabling the optimization.

**Counting.** Accumulate lower and upper counts independently. A vectorized implementation can use separate register accumulators. Reduce to checked counts and add their sum to the total once. Skip zero contributions to the reserved summary arrays. With `max_errors=0` or once no details can qualify, skip position extraction entirely. The vector accumulators still have a setup cost on valid inputs.

**Sampling.** With inclusive bounds `[1, 10]` and values `[11, 0, 5, 12]`, the lower mask is `0b0010` and the upper mask is `0b1001`, with bit zero representing the first lane. Visit their union in increasing row order. Determine each code from its mask without rereading the value. At cap one the first issue is upper at row zero, even though the lower group appears first in the summary. Counts remain one lower, two upper and three overall. Preserve global ordering across fields and workers. Separate parallel detail reconstruction must never change counts.

**Tails and scope.** Process remaining whole vectors after the unrolled loop. For the final partial vector, evaluate filling unused lanes with the valid endpoint `lo` in a bounded local vector. Read only actual input positions. Padding cannot fail or contribute rows. Compare with a scalar tail. Scalar work for dispatch, reduction and detail emission remains. Claim elimination of scalar value classification only for paths that also handle tails and any detail reconstruction without scalar range checks. Retain no mask buffer across groups and add no reader option.

##### Floating-point ranges and nullable fields

**Agreed direction.** Extend direct classification to strict Arrow `Float32` and `Float64` range checks. The [0.12.2 portable summary](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-core/src/arrow_kernels.rs) already separates non-finite, lower and upper counts. Preserve the [scalar precedence](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-engine/src/numeric.rs) and use finite inclusive bounds prepared at the field's width. Keep the existing fallback when the range cannot be prepared exactly or another rule participates.

**Logical masks.** Start with `visible` for real rows in the slice whose ancestors are present. Exclude tail padding. Let `valid` denote the field's Arrow validity bits, all set when absent. Only `present = visible & valid` lanes supply values. These masks describe the result and need no materialized column bitmap.

| Primary code | Eligible lanes |
|---|---|
| `null_not_allowed` | `visible & ~valid` for required fields, none for nullable fields |
| `non_finite` | Present lanes whose exponent bits are all ones, covering NaNs and both infinities |
| `lower_bound` | Present, finite lanes below the prepared lower bound |
| `upper_bound` | Present, finite lanes above the prepared upper bound |

Classify non-finite lanes from the raw exponent before floating-point comparisons. Substitute a valid finite endpoint in those lanes for the comparisons only, so signaling NaNs never enter the comparisons and infinities cannot also fail a bound. Leave source buffers untouched. Preserve signed-zero equality and subnormals. Without explicit bounds retain the finiteness check. Aggregate the disjoint counts once, extracting positions in logical order only for eligible details.

**Nullable execution.** Start with all-present slices and sufficiently long contiguous runs of visible, present values. Reuse the existing validity scan to skip allowed nulls and count required nulls separately in row order. An all-null slice needs no value loads. Keep the portable path for fragmented validity or unsupported nesting. Never load hidden or null payloads and mask them afterward. Keep bitmap offsets and sample positions relative to the correct slice. Benchmark against the existing portable summary before adding a specialized mixed-lane kernel.

**Example.** For inclusive bounds `[0, 10]`, the values `[null, NaN, -inf, -1, -0.0, 10, 11, +inf]` produce three `non_finite`, one `lower_bound` and one `upper_bound`. A nullable field has five failures. A required field adds one `null_not_allowed` at row zero. At cap one the first retained issue changes from row one to row zero. At cap zero the counts remain exact.

##### SIMD dispatch from validity words

**Agreed direction.** Reuse the [offset-aware 64-bit word iterator](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-core/src/arrow_kernels.rs) for fragmented primitive ranges. [Arrow permits arbitrary null payloads](https://arrow.apache.org/docs/format/Columnar.html#validity-bitmaps). Require each source value load to cover only present, visible positions. A full load followed by a blend violates that rule. This concerns value loads by the scanner. It gives no guarantee about cache-line fetches or speculative hardware activity.

Align each bitmap to the same logical rows using its own offset. Clip the last word to the slice and intersect with any applicable ancestor visibility. For each word compute `present = visible & valid` and, for required fields, `nulls = visible & ~valid`. Count required nulls once. A hidden child contributes neither a payload access nor a child null error. Use established fallback traversal wherever ancestor rows cannot be aligned directly.

Consider each vector-width group of bits in row order. More than one group may use the same word.

| Present bits | Source access and classification |
|---|---|
| None | Skip all payload loads. |
| Every lane of a complete vector | Direct contiguous SIMD load and classification. |
| Mixed or partial | Baseline visits only set bits. Compare with a fixed local vector initialized to the prepared finite lower endpoint. Copy only set-bit values into their original lanes, then classify the local vector. |

A partial group with every real row present still cannot use a full-width source load. For lanes 0 through 3 with presence `[1, 0, 1, 0]`, the local vector is `[x0, lo, x2, lo]`. The original lane positions give the row offsets directly. Restrict value findings to present lanes. Combine their positions with required null positions in logical order before sampling. At cap zero omit detail work and continue counting. Apply the same load restrictions to detail reconstruction. Keep temporary storage bounded per worker and account for any managed scratch.

Keep direct loads for long contiguous runs. For fragmented words use the portable selected-load path below. Preserve validity checks during any separate detail pass.

##### Compacting present values within a word

**Agreed direction.** Preserve ascending row order when compacting. When a fragmented word takes the packed path, each real lane loads exactly one selected value. Keep full words and long contiguous runs on the direct path. Never load a mixed source vector and compress it afterward.

##### One lookup table for loading and diagnostics

**Agreed direction.** Store one immutable `[[u8; 8]; 256]` in the native library, shared across fields and workers. For each byte `m`, the first `popcount(m)` entries of `positions[m]` are the set-bit numbers in increasing order. Bit zero is the earliest logical row, independent of native byte order. Ignore all padding. The 2 KiB table is static data. Account separately for bounded worker scratch.

**Agreed rule.** Use the active load offsets as the only mapping from packed lanes to original positions. Keep the offsets for one pack, with no inverse table, saved mask history or per-row index array.

1. **Load.** Visit each byte of the clipped `present` word. Add the byte's offset within the word to the selected positions. Fill a bounded pack in order across byte boundaries. For a pack of eight lanes the offsets occupy eight bytes, each in 0–63. Load only those source values. Finish a partial pack within the word and exclude padding from every mask.
2. **Count.** Classify the real lanes once. Update exact totals independently of sampling. Count required nulls in their original positions. Even with `max_errors=0` loading can require the table. Skip all diagnostic mapping when no issue can qualify or no packed values failed.
3. **Locate.** For each failing lane `j` selected by the same table on the failure mask, use `word_base + offsets[j]` with checked arithmetic. The logical word base includes the batch and partition position exactly once. Read the code from the lane's category mask. The original Arrow bitmap offset only locates validity bits. It never contributes a second row displacement.
4. **Sample.** Interleave the mapped failures with required nulls in original row order before truncation. Pass logical positions to the bounded sampler, preserving row and field ordering across workers. Discard offsets as soon as this pack is complete. A full sample can still admit earlier findings from other fields.

For inclusive bounds `[1, 10]`, the word `[7, null, 0, 9, null, null, 11, null]` has `present = 0b01001101`. The table gives offsets `[0, 2, 3, 6]`. Packed failures `0b1010` select lanes 1 and 3, hence offsets 2 and 6. At word base 128 these are rows 130 and 134. For a required field and a cap of two, retain row 129 (null) and 130 (lower) out of six failures. A nullable field retains rows 130 and 134 out of two.

**Delayed parallel details.** The [0.12.2 prefix collector](https://github.com/eddiethedean/licanius/blob/v0.12.2/crates/licanius-core/src/report_prefix.rs) visits selected regions of the still-borrowed batch after counting. It can use original row coordinates directly. If it packs values again, generate fresh offsets with the same table and consume them immediately. Keep no worker offset history. This detail-only work must never increment totals, reacquire a batch or repeat a parser, conversion or user callback. Preserve the native coordinates of contiguous scans, encoded runs and nested inputs. No packed mapping is needed for positions already known.

##### When to revisit hardware optimizations

**Agreed deferral.** Keep PDEP, PEXT, indexed gathers, hardware masked loads and new architecture-specific classification kernels outside the 0.13 and exact-summaries baselines and release gates. Preserve existing NEON and AVX2 dispatch and portable fallbacks. Add no new public setting. Profile portable loading, classification and sampling separately. If installed workloads show a material bottleneck, compare an isolated candidate on affected hardware against this baseline. PEXT or gathers address index generation or loading. PDEP addresses restoration only when diagnostics qualify. Require reproducible end-to-end benefit, checked workspace, exact ordered parity, runtime feature detection, portable fallback and verified access to present payloads only before adoption.

##### Cost of the summary default

**Why aim for default-on.** After a one-pass check with `error_count=244` and 100 retained issues, the caller can still learn which fields and codes account for all 244 failures. The same information is available with no retained issues. A disabled summary cannot be recovered from the sample.

**Why require evidence.** Lazy counters save initialization work but still reserve capacity. Different kernels can change the cost of a successful scan, even with no issues to render. The [historical 0.3 measurements](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/releases/phase-0.3-candidate.md#scheduling-summaries-and-memory) show small additional reservations alongside substantial latency differences for some Arrow workloads. The [0.12.2 JSON API](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/API.md) provides no grouped summaries. Measure the installed candidate against itself with summaries disabled and enabled. The [decision criteria](phases/exact-summaries.md#decision-on-exact-summaries-by-default) govern any default change. Evidence is pending.

##### Execution statistics

`report.execution` is always available. These fields describe the scan. `rows_examined` stays on the report so callers can distinguish the number of examined rows from the number of findings.

| `ExecutionStats` attribute | Meaning |
|---|---|
| `requested_workers: int` | Configured worker ceiling. Use 1 for serial-only readers. |
| `effective_workers: int` | Maximum planned scan partitions across batches. Use 1 for a nonempty serial scan and 0 when no rows ran. This is not a measurement of simultaneous CPU threads. |
| `simd_backends: tuple[str, ...]` | Distinct selected scan backends in stable order. Use `()` when no such kernel ran. |

A schema failure, explicit metadata check, empty scan and unsupported request all have zero effective workers and no scan backends. Use `stage` and `status` to distinguish them. Keep elapsed time, throughput and RSS in benchmark evidence.

##### Workspace usage

`report.workspace` is always available. Keep the result separate from `reader.estimate_workspace(...)`, which returns a `WorkspaceEstimate` for supported requests before execution. Compare the estimate with the report only under the stated input and worker assumptions.

| `WorkspaceUsage` attribute | Meaning |
|---|---|
| `managed_bytes: int` | Peak simultaneously reserved managed scratch capacity for this call |
| `limit_bytes: int` | Effective `ValidationOptions.max_workspace_bytes` |
| `categories: tuple[tuple[str, int], ...]` | Immutable, deterministic breakdown of the reservation at that peak, using the estimate's category names |

Record one peak reservation breakdown. Do not add separate category maxima from different batches or stages. Require `sum(size for _, size in categories) == managed_bytes <= limit_bytes`. A metadata check can reserve workspace even when no row ran. When an Arrow scan stops at metadata, the breakdown groups the simultaneously reserved scan workspace under `concurrent_workspace`. A request rejected before reservation has `managed_bytes=0` and `categories=()`. Retain the configured limit in either case. Exclude source and producer memory, compiled plans, retained Python diagnostics, normalized output and process RSS. A failed reservation raises without a partial report.

#### Validation issues

**Agreed direction.** Give every `ValidationIssue` the same typed, read-only attributes. Callers can inspect an issue from any reader without testing its class or looking up dictionary keys.

**0.13 fields.** Keep all fourteen attributes directly accessible. Omit a public `details` object. The fields below serve independent purposes and can occur together. For example, a schema mismatch can carry both a type comparison and the spelling and position of an aliased column. Optional fields use `None` when unavailable or inapplicable. Use `()` and `False` as the defaults for `path` and `path_truncated`.

| Attribute | Type | Meaning |
|---|---|---|
| `scope` | [`DiagnosticScope`](#report-enums) | Kind of check that found the issue. |
| `code` | [`DiagnosticCode`](#public-diagnostic-codes) | Stable string enum. Use with `scope` for programmatic handling. |
| `row` | `int \| None` | Global zero-based row for data findings, including 0 for a single record. `None` for schema findings. |
| `field` | `str \| None` | Top-level Python field name when attributable. |
| `field_index` | `int \| None` | Zero-based position of that field among active top-level model fields, independent of input order. |
| `path` | `tuple[str \| int, ...]` | Bounded logical path from the root, including a flat field's name. Use Python field names and zero-based list indices. Use `()` at the root. |
| `path_truncated` | `bool` | Whether any path segment was shortened or omitted. `render_path()` escapes literal punctuation. |
| `rule_id` | `str \| None` | Declared identifier of a predicate or dataset rule. |
| `component` | `str \| None` | Failing interval component, such as `"months"`. |
| `expected_type` | `str \| None` | Expected logical or physical type label for a type mismatch. |
| `actual_type` | `str \| None` | Observed representation when known. Preserve physical distinctions such as `Int64` versus `Utf8`. |
| `source_name` | `str \| None` | Bounded spelling of the offending input key or column when identifiable. A missing field has no source spelling. |
| `source_index` | `int \| None` | Zero-based Arrow column position within the containing schema or struct for a metadata finding. A missing column has no position. |
| `annotation_alias` | `str \| None` | Original Python type shorthand, such as `"int"` for `Int64`, when available for a physical mismatch. Field aliases belong in `source_name`. |

Keep source spelling separate from the model path. For an unexpected key use its bounded spelling when safe. Keep the path to the containing object when the key cannot be represented safely. Never capture cell values, input objects, arbitrary object representations or a free-form metadata mapping. Operation, stage, counts and execution statistics stay on the report.

| `scope` | Examples |
|---|---|
| `"schema"` | Missing Arrow column, duplicate column, wrong order or physical type. |
| `"row"` | Invalid record shape or failed row predicate. |
| `"field"` | Missing key, invalid scalar, failed constraint or malformed embedded JSON. A field inside a list remains a field. |
| `"item"` | Failed list-item predicate, with a path to the item. |
| `"dataset"` | Sequence and group rules. Attach a group closure to the group's last row. |

For example, a field failure inside a record has `path=("items", 2, "quantity")` and `field="items"`. An item predicate on the same element has `path=("items", 2)`. A missing `quantity` column and a missing key in a record can both use `missing_field`. Their scopes and row coordinates distinguish them.

For a model declaring `quantity: Annotated[int, lc.Alias("qty")]` as its first field, an Arrow `Utf8` column named `qty` at position 0 gives these attributes.

```python
issue = report.errors[0]
assert (issue.scope, issue.code, issue.row) == ("schema", "physical_type", None)
assert (issue.field, issue.field_index, issue.path) == ("quantity", 0, ("quantity",))
assert (issue.source_name, issue.source_index) == ("qty", 0)
assert (issue.expected_type, issue.actual_type) == ("Int64", "Utf8")
assert issue.annotation_alias == "int"
assert issue.rule_id is None and issue.component is None
```

**Storage.** Direct access is a Python interface guarantee. Keep native sampling bounded by the detail cap. Materialize Python issues only for retained findings. Use frozen, slotted report, issue, summary and statistics values. Measure the cost of empty optional fields and bounded strings. Keep a private optional reference to the shared message description. Keep each fact accessible in one place.

#### Human-readable issue messages

**Agreed direction.** Give `ValidationIssue` a lazy, read-only `message: str` property and a single-line `__str__()`. Both use the same private formatter. Keep the fourteen public data attributes unchanged.

| Expression | Use | Example |
|---|---|---|
| `issue.message` | Explain what failed in a form or table that already shows the location. | `Expected Int64, received str.` |
| `issue.render_path()` | Show the escaped logical path on its own. | `items[2].quantity` |
| `str(issue)` | Show the location and explanation together in a log or console. | `Row 0 · items[2].quantity — Expected Int64, received str.` |
| `issue.code` | Match a stable identifier in application code. | `type_mismatch` |

**Wording.** Select the [registered message](#diagnostic-definitions-and-lazy-formatting) by code, scope and field binding. Interpolate bounded type labels when available. Use `Expected Int64.` if only the expected type is known and `Value has the wrong type.` if neither label is available for `type_mismatch`. Use `Column has an incompatible physical type.` for `physical_type` without usable labels. Unknown codes fall back to `Validation failed.` Keep the code accessible even when no template exists. Wording and punctuation are display choices. Callers should branch on the structured fields.

**Location.** Start with `Schema` for metadata or `Row N` for data, using the global zero-based row even for a single record. Add the nonempty `render_path()` once, then any applicable `rule ID` or `component NAME`, separated by ` · `. Join the location and message with ` — `. Skip unavailable parts and the associated separators. Use the message alone if there is no location. Use the logical path even when the input matches an alias. Do not append raw source names, values or the diagnostic code by default.

| Scope and code | Example `str(issue)` |
|---|---|
| Schema, `physical_type` | `Schema · quantity — Expected Int64, received Utf8.` |
| Row, `invalid_row` | `Row 3 — Expected a record.` |
| Field, `lower_bound` | `Row 12 · items[2].quantity — Value does not meet the lower bound.` |
| Item, `predicate_failed` | `Row 4 · items[1] · rule valid_discount — Predicate failed.` |
| Dataset, `sequence_step` | `Row 8 · order_id · rule next_order — Sequence step is incorrect.` |

**Lazy evaluation.** Format on access without caching per issue. Reading `message` never renders a path. Creating, counting, comparing, hashing or serializing issues, rendering the report summary and raising from a report never format individual messages. Keep `repr(issue)` for structured debugging. Do not store the formatted text, retain the model or reopen a reader. Use generic wording when the issue has no [constraint information](#constraint-specific-messages). Never infer a threshold from the error code, inspect a cell or call a user formatter.

**Bounds.** Follow the [diagnostic limits](CONTRACT.md#01-semantics). Respect the 256-byte UTF-8 path limit and the 1 KiB limit for each complete rendered detail, including separators and truncation markers. Escape controls for single-line output. Bound interpolation before concatenation, shorten long labels at UTF-8 boundaries and preserve readable failure text. Formatting never changes stored paths, truncation flags, counts or ordering.

#### Constraint-specific messages

**Agreed direction.** A retained issue can hold one private reference to a shared, immutable description of a failed rule. For `Gt(0)` the description needs only the comparison and the integer zero. Render the sentence only when requested. The stored code remains `lower_bound` for both `Gt(0)` and `Ge(0)`.

**Parameterized messages.** A retained issue can share a bounded rule description with other issues in the same report. The message includes a parameter when the effective rule identifies a permitted numeric operand and the explanation can use it without revealing an input value. Ambiguous or sensitive constraints keep generic wording.

**Show the effective limit.** Resolve aliases, inheritance and intersections first. For example, `Ge(0)` and `Gt(5)` yield “Value must be greater than 5.” Use the strictest comparison on a tie. For `Range` the diagnostic code identifies the failed endpoint. Named integer interval components use the compiled inclusive endpoints, with `component` supplying the location in `str(issue)`.

| Effective rule | Example `issue.message` |
|---|---|
| `Gt(0)`, `PositiveInt` | Value must be greater than 0. |
| `Ge(0)`, `Min(0)`, `NonNegativeInt` | Value must be at least 0. |
| `Lt(1.5)` | Value must be less than 1.5. |
| `Le(10)`, `Max(10)`, upper failure of `Range(1, 10)` | Value must be at most 10. |
| `MultipleOf(5)` on an integer | Value must be a multiple of 5. |
| `MinLength(3)` on text | Text must contain at least 3 Unicode code points. |
| `ExactByteLength(4)` on text | UTF-8 length must be exactly 4 bytes. |
| `MaxLength(16)` on binary | Binary length must be at most 16 bytes. |
| `MinLength(1)` on a list | List must contain at least 1 item. |
| `SequenceStep` with step `-2` | The difference from the previous value must be -2. |
| `GroupCount` with only `lower=2` | Group must contain at least 2 rows. |

- For integer and finite float comparisons, use the compiled endpoint. Render integers in decimal without passing through a float. For Float32 and Float64 use a locale-independent round-trip representation of the exact Python float endpoint. Preserve its type when sharing descriptions. Normalize signed zero for display. Avoid fixed decimal rounding. Keep float divisibility generic because displaying a short decimal divisor can suggest decimal arithmetic.
- For `MinLength`, `MaxLength` and `ExactLength` use Unicode code points, bytes or list items as declared. For `MinByteLength`, `MaxByteLength` and `ExactByteLength` use UTF-8 bytes. Equal effective length limits give “exactly” for both failure codes. Handle singular and plural, including zero. `NonEmptyStr` can use “Text must not be empty.” Whitespace still counts toward length.
- For `SequenceStep` retain the signed difference without narrowing to the field width. Zero and negative steps are valid. For `GroupCount` show a sole lower or upper limit, or an exact count when both limits agree. Distinct bounds share one code, so keep the two-sided case generic under the single-operand policy.

**Explain the rule without printing its parameters.** Use code-specific text without retaining literal values, member lists, regexes, predicate expressions, ticks or coefficients. Preserve existing scope, component and rule identifiers in the structured issue.

| Rule or condition | Example `issue.message` |
|---|---|
| `NotBlank()` | Text must contain a non-whitespace character. |
| `Email()`, `Url()`, `Uuid()` | Invalid email address. / Invalid URL. / Invalid UUID. |
| `Eq`, `Ne`, including numbers and Booleans | Value does not match the required value. / This value is forbidden. |
| `OneOf`, including enum membership | Value is outside the allowed set. |
| `StartsWith`, `EndsWith`, `Contains` | Text must start with the required prefix. / Text must end with the required suffix. / Required text is missing. |
| `Pattern` mismatch or input too long | Text does not satisfy the pattern. / Text is too long for pattern matching. |
| Floating-point or exact-domain `MultipleOf` | Value does not meet the divisibility requirement. |
| Temporal or decimal bounds | Value does not meet the lower bound. / Value does not meet the upper bound. |
| Row or list-item predicates | Predicate failed. / Predicate result is unknown. |
| `Monotonic` | Values must be strictly increasing. / Values must be nondecreasing. |
| Dataset null or decreasing group key | This rule does not allow nulls. / Group keys must be in ascending order. |
| Two-sided `GroupCount`, `GroupSum` | Group size is outside the permitted range. / Group total is outside the permitted range. |

Use the strictness flag for `Monotonic` only when available. A null, type mismatch, conversion failure or physical overflow keeps its own explanation even on a constrained field. Never infer a failed bound from the field declaration alone. When a rule cannot be resolved safely, use the code-specific fallback. For example, `lower_bound` becomes “Value does not meet the lower bound.” Reserve “Validation failed.” for unknown codes.

##### Model information in diagnostics

**Disclosure policy.** Choose what to display by the purpose of the failed rule. Use the bounded numeric limits, units and strictness flags listed above. Keep equality operands, membership choices and literal text out of diagnostics regardless of length, type or apparent sensitivity. Use the same policy for every reader, including embedded fields. Do not add a disclosure switch in 0.13.

| Failed rule | Explain | Omit |
|---|---|---|
| `Eq` or `Ne` | Whether a required value failed to match or a forbidden value matched | The operand, including numbers and Booleans. A failed `Ne` identifies the rejected value if its operand is printed. |
| `OneOf` or `OneOf.from_enum` | Membership is required | Members, previews, set size, enum names and labels, including singleton sets. |
| `StartsWith`, `EndsWith` or `Contains` | Which part of the text failed the requirement | The literal, its length and any escaped, shortened or hashed fragment. |
| `Pattern` | Failure to match or excessive input length, as indicated by the code | Pattern source, captures and fragments of the input. |

**Select at issue construction.** Only copy permitted parameters into the shared description. A literal-based failure needs no description. Keep excluded operands out of private issue state, public attributes, `repr`, serialized reports and report-based exception text as well as `message` and `str(issue)`. Do not use `expected_type`, `source_name` or `rule_id` to carry a constraint value. Never include observed cell values, previous values, computed differences or actual group totals.

**Equivalent declarations.** An optimized singleton `OneOf` must retain membership wording. Never infer a displayable prefix, length or bound from a hidden operand. For a numeric `Range(7, 7)` or intersected inclusive bounds with the same endpoint, use generic bound wording on either failure to avoid printing an equality target. Keep exact lengths and exact row counts visible. If the origin of a parameter is ambiguous, omit it. Keep the original diagnostic code and ordering.

**What remains visible.** This policy governs what the formatter copies from a rule. Independently declared numeric limits, field paths, bounded source spellings, rule identifiers, type information and the outcome itself can still convey information about a model. For example, a separately declared `Ge(7)` may display 7 even when a membership list contains 7. Treat those names and limits as visible to report recipients. Applications that own public choice labels can present them using the model path and issue code. Licanius does not inspect the model again to generate suggestions.

##### Description storage and lifetime

**Construction and lifetime.** Resolve only the final retained sample after deterministic merging and before discarding internal field coordinates. Use the compiled node, code and component, independent of row and list position. Never reconstruct a rule from a displayed or truncated path. If a route lacks an unambiguous match, keep the generic wording. Preserve the compact native finding layout. No extra work per discarded finding or description allocation at cap zero.

**Agreed limit.** Use `max_errors` as the only count limit. Each retained issue refers to at most one description, so `distinct_descriptions <= len(report.errors) <= max_errors`. With a zero cap, allocate no descriptions or lookup table. Ten million failures of the same `Gt(0)` rule with a cap of 100 need at most 100 references and one description. With 100 different eligible bounds in that sample, keep all 100 specific explanations. Adding an unrelated earlier error must never make a retained message less specific.

Share identical descriptions by operation, operand type, exact operand and unit within the final report. Exclude row, path, field name and list position from the sharing key. Grow the lookup only for descriptions actually used. Discard it after constructing the issues. An extracted issue holds only its own description and can render after the report, reader and compiled plan are gone. Use generic wording for rules without safe, unambiguous parameters. Never change wording in response to lookup occupancy or memory pressure.

**Memory boundary.** The cap bounds counts. Bound each description separately with fixed operator and unit tags and at most one bounded numeric parameter. Cover the full signed step range for 64-bit fields. Keep variable-length literals out. In the worst case every retained issue has a unique description and the temporary lookup also grows with the retained count. Do not preallocate for the requested cap or duplicate lookup tables per worker. Account for managed scratch before allocation. Python issue and description allocations remain separate from managed scratch and normalized output. An allocation failure must propagate without a partial report.

**Cost to verify.** Compare one optional Python reference per retained issue plus bounded shared descriptions with the same issue layout without descriptions. Measure temporary lookup storage, retained Python bytes, native reservations and rendering separately. Keep the existing diagnostic caps and exact summaries. Description availability never changes which findings survive, their codes or their order.

#### Schema checks and raising errors

Compare the same metadata with the same binding rules, counts and ordered details in all three operations. Stop on schema failure before requesting a stream batch. Count each mismatch once, even on an empty table. A matching empty table completes a data scan with zero rows. A consuming call that acquires a one-pass stream for schema comparison uses its pass. Checking separately supplied metadata leaves the reader untouched.

```python
options = lc.ValidationOptions(max_errors=0)
reader = lc.arrow.read(pa.table({"order_id": [1]}))  # Order also requires quantity
metadata = pa.schema([("order_id", pa.int64())])
check = reader.check_schema(Order, metadata, options=options)
report, output = reader.normalize(Order, options=options)
assert check.operation == "check_schema" and report.operation == "normalize"
assert check.stage == report.stage == "metadata"
assert check.status == report.status == "invalid"
assert check.error_count == report.error_count == 1
assert report.rows_examined == 0 and report.errors == () and report.truncated
assert output is None
```

Keep `raise_for_errors()` explicit. Return `None` on success. Raise `ValidationError` for invalid data, its subclass `SchemaMismatchError` for invalid metadata and `UnsupportedOperationError` for unsupported requests. Each carries the original report. Choose from `status` and `stage` without retained details or rescanning. Unreadable buffers, a producer violating its stream schema, malformed top-level documents, bad configuration and resource failures raise directly. Never return a partial report or output for an execution failure.

### Resource limits

**Agreed direction.** Each call owns fresh budgets. Bind input ceilings on the reader and validation options on the method. Use a finite output ceiling for every normalization call. The following are the selected 0.13 defaults. They are policy choices to verify on installed artifacts.

| Where to set it | Settings | Scope |
|---|---|---|
| Reader constructor | `max_rows` for records and JSON, `max_batches` for Arrow | Input consumed per pass. Use `workers=1` (exact integers 1–64) for Arrow and `large_string_cache=False` for nested JSON output. |
| `lc.ValidationOptions` | `max_workspace_bytes`, `max_errors`, `summarize` | Managed scratch and diagnostics for all three report operations. Reuse the immutable options across readers. |
| `normalize()` | `max_output_bytes` | Accounted output allocations for this call only. Applies equally to strict and converted output. |

```python
options = lc.ValidationOptions(max_workspace_bytes=8 * 1024**2, max_errors=10)
reader = lc.records.read(cursor, max_rows=100_000)
report, orders = reader.normalize(
    Order, coerce=True, options=options, max_output_bytes=32 * 1024**2
)
```

- Bind constructor keywords to immutable reader settings. Custom readers inherit format defaults without a base constructor or an additional capability flag. Reset counters on every pass. Embedded formats share the outer call's budgets.
- An explicit reader ceiling applies to both operations. When omitted, validation keeps its existing input behavior. Normalization supplies a finite fallback for formats accepting potentially unbounded input, including custom readers. Count invalid rows and empty batches. Keep the documented end probe to distinguish exact fit from overflow. Never silently return a prefix.
- Omit `options` to use shared defaults. A zero error cap retains no details and still counts every finding. The workspace ceiling covers managed scratch. Measure producer memory, output and process RSS separately.
- Omit `max_output_bytes` to use a finite default. Require an exact nonnegative integer for an override. Zero permits no charged allocation and `None` cannot disable the limit. Check known costs before automatic acquisition and incremental charges before allocation. Apply the [output accounting rules](#default-budgets-and-output-accounting) for Python containers, values, Arrow buffers and shared storage.
- Support checks and workspace estimates use the model, operation, reader settings and options without probing the source. Neither predicts the final output size. The output ceiling is enforced by `normalize()` alone.
- On the first invalid finding, discard provisional output and continue counting within input and workspace limits. A limit failure raises, discards output and leaves any started one-pass source consumed. A retry needs a fresh pass. Reaching an input or allocation limit must never produce a successful truncated result.

### Default budgets and output accounting

| Parameter | Default | Explicit override |
|---|---|---|
| `ValidationOptions.max_errors` | 100 | Zero keeps counts only, plus any enabled summary |
| `ValidationOptions.max_workspace_bytes` | 64 MiB | Exact byte ceiling for managed scratch |
| `ValidationOptions.summarize` | `False` | Exact Boolean. The [exact summaries phase](phases/exact-summaries.md#decision-on-exact-summaries-by-default) decides any later default change |
| `max_rows` | `None` means no validation ceiling and 1,000,000 rows for normalization | A finite value replaces the normalization fallback and applies to validation too |
| `max_batches` | `None` means no validation ceiling and 65,536 Arrow batches for normalization | Count empty batches, including on custom streams |
| `max_output_bytes` | `DEFAULT_MAX_OUTPUT_BYTES = 256 * 1024**2` | Exact finite byte ceiling for normalization only |

Factories accept keyword-only format settings. `lc.records.read_one()` accepts `formats`, `lc.records.read()` accepts `formats` and `max_rows`, `lc.json.read()` accepts `formats`, `max_rows` and `large_string_cache`, and `lc.arrow.read()` accepts `max_batches`, `workers`, [`max_logical_visits`](guide/RESOURCES.md#logical-visits), `text_sources` and `formats`. Absence of mappings is the default. JSON and Arrow accept `formats={name: None}` for model defaults that do not establish a required JSON-family boundary. Explicit decoders remain limited to records. Retain the [0.12.2 cache behavior](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/API.md#coerce_json) for nested JSON output. Use the larger cache only when requested on a nested JSON normalization. Other calls use their ordinary cache policy.

**Which ceiling applies first.** For most models the output ceiling stops normalization before the row fallback. Under the charges below, the two-field `Order` costs 248 bytes per row in a records list, so 256 MiB holds about 1.08 million rows. An order with an ID and a `products` list of four products, each with `sku` and `quantity` integers, costs 1,252 bytes, so 256 MiB holds about 214,000 orders. The row and batch fallbacks exist to bound all-invalid and empty-batch inputs after output construction stops, not to size output. On a one-pass source either failure arrives after the pass is spent. Set `max_output_bytes` and `max_rows` explicitly for large normalizations, and document this with a sizing example in the user guide.

The single-record factory always checks one row. Count top-level records and JSON array elements, including invalid elements, against `max_rows`. Apply the Arrow ceiling to both strict and text paths. All finite sizes are exact integers in `[0, sys.maxsize]`, excluding booleans. Use checked arithmetic. Apply the [one-extra-pull rule](CONTRACT.md#02-streaming-limits) only when exhaustion is unknown. Raise `LimitExceededError` for input or output ceilings and `MemoryBudgetError` for managed scratch. Report the name and ceiling without data values. Do not retry with relaxed limits.

**Output accounting.** Use a deterministic logical size budget. It measures what the call produces or keeps alive. It is independent of the Python allocator, managed scratch and sampled RSS. Use these fixed charges on every platform. Charge before each output allocation or growth step. Where length is unknown, count incrementally as the builder grows. Apply a single checked running total to the entire operation.

| Output component | Charge in bytes |
|---|---|
| Python list | 64 plus 8 per item, including the outer records list |
| Python dict | 64 plus 48 per emitted field and its output key's UTF-8 length |
| Scalar occurrence | 32 for null, Boolean, integer or float, 64 for temporal and interval values, 128 for decimal |
| Python text or binary value | 64 plus UTF-8 or binary length |
| Arrow result | 64 for the table, 64 per retained batch and 64 per array node including children and dictionaries, plus each emitted field name's UTF-8 length per schema occurrence |
| Arrow buffer | New buffer capacity, including validity and offset buffers, or the complete exposed byte span retained by a shared view, including the slice prefix. Charge each reference, even for repeated storage |

Count each logical Python occurrence even if immutable objects are reused. Build fresh mutable containers. Count decoded fields recursively. Exclude dropped fields, raw text replaced by decoding, reports and temporary validation storage. For Arrow include the full visible backing buffer where the producer gives its length. For C Data with no allocation length use the span through the last required byte from the exported base pointer, including offsets. Reject unsupported layouts whose required extent cannot be established safely. Hidden producer allocations are outside this measure. Release retained owners when discarding provisional output. Never copy or scan null payloads to compute charges.

For example, `lc.records.read_one({"x": 1})` normalized to that single integer field costs `64 + 48 + 1 + 32 = 145` bytes. A records list containing it costs 217 bytes. Test exact fit and one byte less. An empty list costs 64 bytes. For a one-pass source, validate the current row or batch before charging its output. If that charge exceeds the ceiling, raise before the next pull. In-memory inputs can finish validation before reporting an output ceiling failure. After the first definitive invalid finding, discard provisional output and continue validation, input limits and diagnostic accounting.

## Reader settings

The base install exports `lc.BaseSettings` and `@lc.settings_check`. Each adapter extends this shared foundation with its own immutable options. Use a typed constructor or `dataclasses.replace()`. Both run inherited checks once. Keep one identity for these public types across imports. Constrained adapter settings use their adapter's scalar helper. A constrained direct subclass of `lc.BaseSettings` uses the first installed adapter helper in the fixed order records, JSON, Arrow. All three link the same pinned `licanius-engine` scalar checks, so the result does not depend on which one binds. With no adapter installed, preparing a constrained class raises `ImportError` on first construction. Unconstrained settings need no helper.

[Application configuration](phases/application-settings.md) has a separate proposal for nested settings, collection snapshots, custom object fields, dictionary input and output, aliases and conversion. In 0.13, use Python names and strict values for settings. The model's `lc.Alias` and `normalize(names=...)` apply to data.

### Automatic dataclasses for settings

**Agreed direction.** Inherit from `lc.BaseSettings` or an adapter settings class and annotate the fields. Licanius supplies the equivalent of `@dataclass(frozen=True, kw_only=True)` for each subclass. The author can use ordinary defaults, `field(default_factory=...)` and `field(repr=False)`. Keep explicit dataclass decoration available on unrelated classes and on reader classes, whose constructors remain under the author's control.

| Behavior | Guarantee |
|---|---|
| Construction | Keyword-only arguments, inherited fields, required fields after defaults, per-instance factories and automatic validation through the inherited `__post_init__`. |
| Dataclass tools | `is_dataclass()`, `fields()`, introspectable signatures, generated representation and equality, and `replace()` with fresh validation. Hashing depends on the field values. |
| Static typing | Both checkers should infer the constructor, field types, frozen attributes and the concrete return type of `replace()`. Check replacement arguments at runtime even when the checker accepts them. |
| Scope | Keep standard dataclass storage. No automatic slots or second `@dataclass` decoration on settings. |

Use `typing.dataclass_transform(kw_only_default=True, frozen_default=True, field_specifiers=(field,))` on `BaseSettings` for type checkers. At runtime, its `__init_subclass__` applies `dataclasses.dataclass(cls, frozen=True, kw_only=True)` in place. Process each subclass once, including subclasses that inherit a dataclass marker. An inherited `is_dataclass()` result alone cannot tell whether the child's new fields have been processed. Preserve lazy annotation resolution for the validation plan.

Reserve the settings constructor and lifecycle hooks so authors cannot accidentally skip validation. Reject incompatible declarations such as positional fields and custom constructors with a clear class-definition error. Use `@lc.settings_check` for additional rules. Keep `slots=True` out of this hook because it returns a replacement class that the hook cannot install. A slotted design would need separate class creation and inheritance tests.

## Writing a reader

Subclass `lc.records.Reader`, `lc.json.Reader` or `lc.arrow.Reader` for the format you produce. Supply one context manager, `open_source()`, which yields one source for an open session. No registration, separate adapter class, validation loop or call to `super().__init__()` is required.

```python
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
import licanius.records as records
import licanius.json as json

@dataclass(frozen=True, slots=True)
class Snapshot(records.Reader):
    rows: list[dict[str, object]]
    reusable = True
    reopenable = True

    def open_source(self) -> AbstractContextManager[list[dict[str, object]]]:
        return nullcontext(self.rows)

@dataclass(frozen=True, slots=True)
class LockedOrders(json.Reader):
    path: Path
    lock: AbstractContextManager[object]
    reusable = True
    reopenable = True

    @contextmanager
    def open_source(self) -> Iterator[bytes]:
        with self.lock, self.path.open("rb") as stream:
            yield stream.read()  # One bounded file snapshot per session

def inspect_orders(path: Path, lock: AbstractContextManager[object]) -> None:
    with LockedOrders(path, lock) as orders:
        first = orders.validate(Order)
        second, rows = orders.normalize(Order)
        assert first.valid == second.valid
```

The second reader holds the lock and file for both calls. Use a reusable lock such as a threading lock when reopening. Bound the file size upstream for this in-memory example. A database reader could instead yield a cursor producing dicts, declare `reusable = False` and close the cursor in `finally`. A new query requires a fresh session. Borrowed resources stay with the caller unless the source manager explicitly takes ownership.

### Custom reader settings

**Agreed direction.** Each standard format reader provides one typed attribute named `settings` with an immutable default. A plain subclass of `lc.records.Reader` inherits a `lc.records.Settings()` value even when it defines its own constructor. The subclass can supply a different class or instance value.

The `Snapshot` example above already inherits the records defaults. To give all instances of a subclass a different default, assign one value in the class body.

```python
class SmallSnapshot(Snapshot):
    settings = records.Settings(max_rows=1_000)
```

To let the caller choose settings, declare a field on the dataclass. The generated constructor handles it. The source hook and lifecycle flags here come from `Snapshot`.

```python
@dataclass(frozen=True, slots=True, kw_only=True)
class ConfigurableSnapshot(Snapshot):
    settings: records.Settings = records.Settings()

rows: list[dict[str, object]] = [{"order_id": 7, "quantity": 2}]
reader = ConfigurableSnapshot(
    rows, settings=records.Settings(max_rows=500)
)
assert reader.settings.max_rows == 500
```

An ordinary class can expose only the arguments relevant to its users. It can assign `self.settings` directly during construction.

```python
class CursorReader(records.Reader):
    def __init__(self, cursor: Iterator[dict[str, object]], *, max_rows: int):
        self.cursor = cursor
        self.settings = records.Settings(max_rows=max_rows)

    def open_source(self) -> AbstractContextManager[Iterator[dict[str, object]]]:
        return nullcontext(self.cursor)  # The caller owns this iterator.
```

The same pattern applies to `arrow.Settings` and `json.Settings`. Built-in factories turn their typed keywords into these same values. A custom constructor chooses whether to accept a settings object or selected keywords. No constructor inspection, registration, or additional hook is required.

- A supplied value replaces the entire inherited default. To change one setting while retaining the others, use `dataclasses.replace(SmallSnapshot.settings, max_rows=500)`. Keep connection handles, locks and other source state on the instance. Keep `reusable` and `reopenable` on the reader and `options` on the operation.
- Validate values at settings construction. Snapshot caller-owned mappings such as `formats` and `text_sources` into immutable entries. Shared defaults contain no counters, handles or mutable nested values.
- Reading `reader.settings` performs no I/O. At first preparation or explicit opening, whichever comes first, check the settings family and bind the value to the reader's private state. Reject `None` and wrong-family values before acquisition. Validate model-dependent combinations during preparation.
- Keep settings fixed across inspection, execution, close and reopen. An ordinary Python class may allow attribute reassignment. If the value changes after binding, reject the next preparation or opening before consuming input. Cleanup must always remain possible. Construct a new reader to change the configuration.

### Extending the settings type

**Agreed single-class direction.** Use `lc.records.Reader` when changing values such as `max_rows`. When adding new fields, extend the frozen settings dataclass and write `lc.records.Reader[PostgresSettings]`. The following example takes a factory that opens a managed cursor yielding dicts. Its argument is the number of records to fetch at a time.

<!-- typecheck -->
```python
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Annotated
import licanius as lc
import licanius.records as records

Cursor = AbstractContextManager[Iterator[dict[str, object]]]

class PostgresSettings(records.Settings):
    fetch_size: Annotated[int, lc.Gt(0)] = 1_000

@dataclass(frozen=True, slots=True, kw_only=True)
class PostgresReader(records.Reader[PostgresSettings]):
    open_cursor: Callable[[int], Cursor]
    settings: PostgresSettings = PostgresSettings()
    reopenable = True

    def open_source(self) -> Cursor:
        return self.open_cursor(self.settings.fetch_size)
```

With `PostgresSettings(max_rows=50_000, fetch_size=500)`, the records adapter enforces the total row ceiling and the cursor factory uses 500 as its fetch size. The format needs no knowledge of the additional field. Keep the inherited source and output types, pass accounting and validation options unchanged.

| Reader declaration | Static type of `reader.settings` | Runtime value |
|---|---|---|
| `class Snapshot(lc.records.Reader)` | `lc.records.Settings` | Shared immutable records default unless overridden |
| `class PostgresReader(lc.records.Reader[PostgresSettings])` | `PostgresSettings` | Matching class default, dataclass field or constructor assignment supplied by the author |
| `class AuditReader(PostgresReader)` | `PostgresSettings` | Inherits the parent's setting or constructor requirement |

The default type parameter tells the checker what type to expect. The reader supplies the value independently. A specialized reader must never fall back to a plain `lc.records.Settings()`. If the extended settings require an argument, declare a required field such as `settings: TenantSettings` on the reader dataclass. Its constructor then requires the caller to supply that value. Licanius never calls an arbitrary settings constructor.

#### Typing and runtime checks

- Use an invariant settings parameter with both its bound and default set to the format's settings class, for example `S = TypeVar("S", bound=lc.records.Settings, default=lc.records.Settings)`. Declare `settings: S` on the generic reader. Apply the same pattern to `lc.arrow.Reader` and `lc.json.Reader`. Use `typing.TypeVar` on Python 3.13+ and `typing_extensions.TypeVar` on 3.11–3.12. Require `typing_extensions>=4.15,<5` only on those two minors. Keep the native source and output parameters on `BaseReader`.
- A plain `lc.records.Reader` parameter in a function means `lc.records.Reader[lc.records.Settings]`. Such a function could replace the attribute with a base value. To accept batch readers with different settings types, use `lc.records.Reader[S]` with a bounded type variable. Use the common reader interface for validation across source types.
- The single-record factory returns a `lc.records.SingleReader` with a mapping source and a dictionary output. `lc.records.Reader` has an iterable-of-mappings source and a list-of-dictionaries output. Use `lc.records.SingleReader[S]` and `lc.records.Reader[S]` to specialize settings while keeping each source and output shape paired.
- Both readers derive from `BaseReader`. An `isinstance(reader, lc.records.Reader)` check selects batch readers. Implement `open_source()` before instantiating a custom reader.
- Format settings accept string and tuple paths. Reading `settings.formats` gives an immutable mapping with tuple paths. Arrow's `settings.text_sources` exposes the canonical text descriptor classes.
- At subclass creation, record the expected concrete settings class from the declared reader base. Supply the standard immutable default only for the standard specialization. Descendants inherit the resolved requirement. Reject ambiguous or unresolved reader specializations explicitly. Avoid relying on instance `__orig_class__` or evaluating string annotations. Preserve required fields and factories through dataclass processing, including `slots=True`.
- Check the actual value against the expected class before preparation or explicit acquisition, including for untyped callers. Both type checkers can accept an ordinary subclass that forgets to initialize its attribute. Missing or mismatched settings must fail before `open_source()` runs. Preserve the existing settings binding and cleanup rules.

### Validating custom settings

**Agreed direction.** Use existing scalar constraints in `Annotated` for a single field, as in `PostgresSettings.fetch_size` above. For a relationship between settings, add a synchronous instance method marked with `@lc.settings_check`. A subclass adds checks automatically. The author never calls a parent validator.

```python
from dataclasses import replace

class BufferedSettings(PostgresSettings):
    buffer_rows: Annotated[int, lc.Gt(0)] = 5_000

    @lc.settings_check
    def check_buffer(self) -> None:
        if self.fetch_size > self.buffer_rows:
            raise ValueError("buffer_rows must hold at least one fetch")

settings = BufferedSettings(max_rows=50_000, fetch_size=500)
larger = replace(settings, buffer_rows=10_000)
```

| Construction | First failure |
|---|---|
| `BufferedSettings(max_rows=-1)` | Inherited records input limit |
| `BufferedSettings(fetch_size=0)` | Inherited positive fetch size |
| `BufferedSettings(buffer_rows=0)` | Local positive buffer size |
| `replace(settings, buffer_rows=100)` | Buffer cannot hold one fetch. The original settings stay valid. |

**Construction contract**

1. Licanius owns a final `__post_init__` on the common settings base. Reserve it at runtime as well as in the type hints. An override is a class definition error. Use the generated frozen dataclass constructor for settings. Readers remain free to define their own constructors.
2. Check [ordinary annotations](#runtime-types-for-settings) and snapshot built-in mapping options before running scalar constraints. Include defaults and factory results. For example, `True` and `"500"` both fail an integer setting. Reuse scalar rule semantics without opening a reader or compiling a data model. Reject incompatible Licanius constraint metadata explicitly. Preserve unrelated annotation metadata.
3. After field checks, run marked methods. Each takes only `self`, returns `None` on success and raises `ValueError` for a failed condition. Checks read the completed settings and perform no mutations or I/O. Reserve model-dependent compatibility for operation preparation.
4. Within each stage, visit each declaring class once in reverse Python MRO, preserving local declaration order. Collect local field rules and marked functions from each class. Invoke each function directly with the instance. Looking up methods by name on the child could skip a parent or run the child twice. Redefining a default or reusing a method name never removes inherited checks.
5. Fail fast with `InvalidOptionError` for an invalid value. Identify the settings class and field or check by name. Chain a check's `ValueError` without embedding raw option values in the public message. Let unrelated programming errors propagate. A check returning a value is a declaration error. Never produce a validation report for a configuration mistake.

Run checks once per construction, including `dataclasses.replace()`. Reusing a validated settings value across readers or passes must not repeat callbacks. Before binding, reject settings that bypassed construction validation, including a handwritten settings constructor that skipped the framework hook. Type checkers can check method signatures, field types and frozen assignments. Numeric bounds and relationships require runtime checks.

#### Settings field syntax

**Agreed direction.** Keep the standard dataclass syntax for settings. Use plain Python annotations for values, `Annotated` for constraints and the right-hand side for an actual default or `dataclasses.field(...)`. An annotation without a default declares a required constructor argument. Reuse a constrained annotation through a type alias.

```python
PositiveCount = Annotated[int, lc.Gt(0)]

class ImportSettings(records.Settings):
    tenant: str
    fetch_size: PositiveCount = 1_000
    workers: PositiveCount = 4

config = ImportSettings(tenant="north", workers=2)
assert config.fetch_size == 1_000
```

Keep `.where()` on validation model declarations. With ordinary dataclass processing, `fetch_size = lc.Int64().where(lc.Gt(0))` defines a class attribute outside the generated constructor. Adding `: int` would put a declaration object in the default value slot. Reject model declarations and `lc.Field` used as settings fields with a targeted error showing the `Annotated` equivalent. Detect unannotated model declarations too, so a typo cannot silently remove a constructor argument.

To change a default in a subclass, redeclare the field with its Python type, for example `fetch_size: int = 500`. Inherited checks still apply. To tighten a bound, add metadata such as `fetch_size: Annotated[int, lc.Le(500)] = 500`. The inherited positive bound and the new upper bound both apply. This differs from the full replacement rule for validation model fields.

#### Runtime types for settings

**Agreed direction.** Check supported Python annotations even when there is no Licanius metadata. Validate the shape once at construction, before scalar constraints and custom checks. The reader's `coerce` flag applies only to source data.

| Annotation | Construction behavior |
|---|---|
| `bool`, `int`, `float`, `str`, `bytes` | Require the exact built-in type and the scalar domains below. Reject `True` for `int`, integers for `float`, and bytes for `str`. |
| `T \| None`, `Optional[T]` | Accept `None` or check `T`. A field with no default is still required. Both `Annotated[T \| None, rule]` and `Annotated[T, rule] \| None` apply the rule to non-null values. |

Resolve actual fields once per class, including inherited and deferred annotations. Ignore ordinary `ClassVar` declarations. Reject attempts to hide a built-in option or a constrained inherited field with a class variable. Reject unsupported declarations even for null defaults. Custom settings fields support only the scalar and optional forms above. Built-in mapping options such as `formats` and `text_sources` retain their own validation and immutable snapshots. Keep live objects on the reader.

Invalid settings declarations raise `TypeError`. Invalid values raise `InvalidOptionError`. Missing required constructor arguments retain the generated dataclass `TypeError`.

#### Settings constraint support

**Agreed direction.** Share the scalar rules that apply to one Python value without a data source or regex search workspace. Keep the same exact input types, literal checks and comparison semantics as a strict record field.

| Custom setting | Supported Licanius metadata |
|---|---|
| `int` and finite `float` | `Gt`, `Ge`, `Lt`, `Le`, `Min`, `Max`, inclusive `Range`, `Eq`, `Ne`, positive `MultipleOf`, `OneOf` |
| `bool` | `Eq`, `Ne`, `OneOf` with exact Boolean literals |
| `str` | `MinLength`, `MaxLength`, `ExactLength` in code points, `MinByteLength`, `MaxByteLength`, `ExactByteLength` in UTF-8 bytes, `NotBlank`, `StartsWith`, `EndsWith`, `Contains`, `OneOf`, bounded offline `Email`, `Url`, `Uuid` |
| `bytes` | `MinLength`, `MaxLength`, `ExactLength` in octets and `OneOf` |
| `T \| None` for the above | Apply the rules for `T` to non-null values. A missing constructor argument still requires a default. |

```python
class ConnectionSettings(records.Settings):
    host: Annotated[str, lc.NotBlank(), lc.MaxByteLength(255)]
    port: Annotated[int, lc.Range(1, 65_535)] = 5432
    mode: Annotated[str, lc.OneOf("read", "write")] = "read"
    timeout: Annotated[float | None, lc.Gt(0.0)] = None
```

Use the model aliases Int64 and Float64 for custom numeric settings. Keep built-in capacity options such as `max_rows` in their existing checked size domains. Preserve exact float divisibility, Unicode scalar handling and canonical membership, including `OneOf.from_enum` on stored scalar values. No parsing, whitespace trimming or coercion. A Python `bool` cannot satisfy an integer field.

Defer `Pattern` because it needs compiled regex state and search workspace. Keep model-only type aliases such as `NonEmptyStr`, storage and format markers, temporal and decimal representations, nested schema rules, predicates and dataset rules outside the settings vocabulary. Use `@lc.settings_check` for relationships between supported options. Reject unsupported Licanius metadata even when the current value is `None`.

#### Sharing scalar checks with the engine

Keep rule semantics in Rust and dataclass handling in Python. The agreed design has three stages.

1. **Prepare once per concrete settings class.** On first construction, resolve local annotations with metadata, preserve inherited checks and collect marked methods. Reuse the model compiler's scalar declaration and literal checks. For constrained fields, prepare an immutable scalar plan in the owning adapter using a shared `licanius-pyo3` helper and `licanius-engine`. Retain distinct parent and child checks for the same field. Check the aggregate declaration budget, including all inherited literals and membership sets. Cache on the class without retaining instance values, source handles or a process-wide list of classes.
2. **Validate once per instance.** Keep simple built-in option checks and plain Python type checks direct. Skip native plan creation when no scalar rules need it. For a prepared plan, pass all constrained values in one call, check exact Python representations and stop at the first failure. Use the engine's complete numeric and Boolean field checks, plus its text and binary checks. Return only the failing field position and code. Python translates the failure to a bounded `InvalidOptionError` or runs the marked methods after success. `replace()` reuses the class plan and checks the new instance.
3. **Reuse without rescanning.** Binding checks the expected settings type and construction status. Opening, reopening and validating data do not rerun settings checks. Keep native handles local to each adapter. Direct adapter installs must work without loading unrelated adapters. No synthetic row, model compilation, validation report, worker pool or per-row callback is needed.

Apply existing scalar literal, membership and retained-rule limits before allocation. Use borrowed text or a code point iterator where possible. Bound temporary text staging by the selected format and check its byte limit before copying. Account for settings preparation and temporary storage independently of a later operation's workspace options. Verify the costs in [P08](phases/0.13.md#p08--resource-and-performance-evidence).

### Session rules

`lc.BaseReader[Source, Output]` owns preparation, session management, pass accounting, report construction and cleanup. Standard readers inherit immutable format defaults. Readers with specialized settings supply their own value. A private execution strategy binds the prepared plan to each pass, adapts input and builds output. The Rust engine owns shared semantics. Subclasses override only `open_source()` for a new source using an existing format.

| `reusable` | `reopenable` | Second operation in the same session | Operation after closing |
|---|---|---|---|
| False | False | Exhausted | Exhausted, as for a borrowed iterator |
| False | True | Exhausted | Open a fresh pass, as for a query factory |
| True | False | Start at the beginning | Exhausted, as for a single lease on a snapshot |
| True | True | Start at the beginning | Open again, as for an in-memory list |

- Default both flags to false for a custom source. Built-in single dicts, exact lists and tuples of records, JSON bytes, PyArrow tables and batches support both. Default unclassified iterables, cursors, streams and arbitrary protocol producers to neither. A custom reader may promise stronger behavior explicitly. Never infer replay by trying a second read.
- Outside a context each supported consuming call opens and closes one session, including on failure. `with reader as r` opens once and returns the reader. `open()` returns the reader for manual use and `close()` is idempotent when already closed. The owner closes the session. Reject nested entry, double open, overlapping calls and manual close inside a managed block. Never silently reopen inside a block.
- Initialize private per-instance state on first use in a base slot, independent of subclass initialization, equality and hashing. Guard first installation and transitions against races, including frozen slotted dataclasses. Never hold the state lock while calling user code or executing native work. Use `ReaderStateError` for overlapping calls, ownership violations and a poisoned session. Use its subclass `ReaderExhaustedError` for a spent pass or a closed, non-reopenable reader. Both derive from `LicaniusError`. A poisoned session reports `exhausted=True` until closed. Non-consuming inspection still works.
- Track closed, opening, open, busy and closing, plus whether a session was acquired and a pass started. `is_open` indicates a live session. `exhausted` means no pass can start in the current session or, when closed, no session can be opened. A failed entry leaves no acquired session. An unused successful entry still counts as an opening.
- Prepare before automatic acquisition. Explicit entry acquires immediately, but preparation precedes any scan. Invalid declarations and unsupported requests do not consume a pass. Inspection works even after exhaustion. Once execution starts, charge the pass even for an empty source, invalid report, early abort or failure. A second pass on a one-pass source raises `ReaderExhaustedError` before touching the source, even when switching models or operations.
- Reusable readers must supply a complete fresh traversal on every pass, including after an invalid report. Implement rewind internally, for example with an iterable whose `__iter__` seeks to the start. No reset mode, implicit buffering or public reset method. A read or rewind exception poisons the session until closed. Cleanup must run once even on exceptions. Restore closed state even if exit raises, preserve the original failure via exception chaining and never suppress validation exceptions. A poisoned session rejects further passes even if the reader is reusable.

## Models, types and rules

Every conforming reader accepts a plain `lc.ValidationModel` for strict validation, including nested fields and shared predicates. Ordered dataset rules run on Arrow in 0.13. Each format documents an exact representation for each logical domain or identifies the absence of a matching token. A JSON string cannot satisfy a strict binary field just because it looks encoded. A mismatched value produces a type finding, an incompatible Arrow column a schema finding. Nullability still applies. Missing scalar, nested, row or item rule support on a base model is a release blocker. Records and JSON report ordered dataset rules as unsupported before acquisition, as [P02](phases/0.13.md#p02--ordered-rule-and-summary-boundaries) verifies. The [follow-up phase](phases/record-dataset-rules.md) adds them. Format overrides and adapter-specific declarations have their own support checks. A custom source must meet its chosen format's input contract.

| Namespace | Declarations |
|---|---|
| `lc.ValidationModel` | Python aliases, signed and unsigned integers, Bool, finite floats, String, Binary, exact decimal precision and scale, dates, times, timestamps, durations, intervals, lists and nested models. Use the canonical layouts below. |
| Shared constraints | Compatible exact comparisons, bounds, multiples, membership, length and text rules, list sizes, exact decimal coefficients and temporal ticks, row predicates and ordered dataset rules. |
| `lc.arrow.Model` | Base declarations plus explicit physical alternatives such as LargeUtf8, large binary, decimal storage widths, dictionary indices and run-end layouts within released support. Physical constraints belong here. |
| `lc.json.Model` | Base declarations and the JSON adapter family. |
| `lc.records.Model` | Base declarations and the records adapter family. |

Expose the existing adapter capabilities through the new declarations. Apply these family checks to the [planned reader field types](#adapter-specific-field-types) and [additional proposals](phases/adapter-extensions.md).

Each reader namespace exports its reader classes, settings, model subclass and relevant declarations. Keep package import order irrelevant. Use an immutable family identifier on declarations, checked recursively at compile time even when a specialized type subclasses a base type. Allow one adapter family plus base declarations in a model hierarchy. Reject cross-family inheritance and misplaced constraints. Nested models use the enclosing declaration family. A field with `lc.json.JsonFormat()` can contain a child from the enclosing family or the JSON family. Neutral models and TypedDicts carry both choices through to the first adapter-specific child on each path. Declare the format on the model field if its child requires a JSON family boundary. A reader settings override cannot clear a required boundary. Declare a list decoder on the containing field so it receives the encoded array. Check actual required capabilities when preparing an adapter model that uses only base fields.

```python
import licanius.arrow as arrow

class Export(arrow.Model):
    label = arrow.LargeUtf8().where(lc.MinLength(1))
    amount = lc.Decimal(precision=12, scale=2).where(lc.Ge(lc.Coefficient(0)))
```

Use real type inheritance where semantics agree, for example `arrow.LargeUtf8` inherits `lc.String` and its length constraints. Reuse a base type unchanged when there is no extra meaning. Type constructors take structural parameters only. `.where(*constraints)` appends rules in order and returns a new declaration preserving the concrete type. Use `.nullable()` for a required key that may hold null and `.alias("external")` for a field name at the data boundary.

### Canonical layouts and adapter boundaries

Use one physical target per base declaration. Preserve the [0.12.2 exact Python and Arrow domains](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/guide/SCHEMAS.md#supported-types) with the following placement.

| Base declaration | Arrow target |
|---|---|
| `bool`, `int`, `float` | Bit-packed Bool, Int64, Float64 respectively |
| Explicit signed, unsigned and floating widths | Exact matching width and signedness. Preserve the underlying alias for constrained types |
| `str` or `lc.String`, `bytes` or `lc.Binary` | Utf8 and Binary with 32-bit offsets. Keep `lc.Utf8` as the annotation spelling for the same layout |
| `list[T]`, nested model or required-key `TypedDict` | Standard List with signed 32-bit offsets and the declared item type, or Struct in active field order |
| `date`, `Date32`, `Date64` | Date32 by default. Explicit Date64 uses whole-day milliseconds |
| Time, timestamp and duration | Require unit declarations. Time32 for seconds or milliseconds and Time64 for microseconds or nanoseconds. Timestamp and Duration preserve the specified unit. Timestamp preserves the exact zone label or absence |
| Year-month, day-time and month-day-nanosecond intervals | Corresponding interval layout, with the declared component order |
| `lc.Decimal(precision=p, scale=s)` | Decimal128 for precision 1–38 and Decimal256 for 39–76. Preserve signed 32-bit scale. Require precision and scale for a Decimal annotation |

The [0.17 layout matrix](phases/0.17.md#proposed-declarations-and-scope) adds Arrow-only Null, Float16, fixed-size binary and binary and UTF-8 views. Check the physical layout even for zero rows. Skip null view slots before reading lengths or references. Explicit text conversion accepts UTF-8 views on the same flat target schemas as offset text. The new layouts cannot be output fields.

Use the Arrow adapter for `LargeUtf8`, `LargeBinary`, explicit `Decimal32/64/128/256` storage, `Dictionary` and `RunEndEncoded`. Preserve released width, nesting and rule restrictions. Keep only the existing flat encoded numeric and Boolean layouts. Reject undeclared width substitutions. Use `lc.Utf8`, `arrow.LargeUtf8` or `arrow.Utf8View` as exact source descriptors in `text_sources`. Do not infer widths, time units or scale from data.

An adapter model with only shared fields works on any reader that supports those fields. An explicit foreign physical requirement yields an unsupported reason during preparation. A misplaced type in the model declaration raises `SchemaError` earlier. Keep strict records exact, including finite lossless Float32, required keys and exact list and dict objects. In strict JSON use integer tokens for integer targets, fraction or exponent tokens for floats, and matching Boolean, string, array and object tokens. Enforce declared nullability for every reader. Strict JSON has no non-null binary, decimal, interval or temporal token. Explicit conversion only adds the [documented cases](#operation-support).

### Aliases across readers

**Agreed direction.** Replace `lc.Column` with `lc.Alias` on validation models. A field has one Python name, at most one primary alias and optional input-only alternatives. Put the marker on the field's outer `Annotated` or use the equivalent immutable `.alias(name, *, accept=(), allow_name=False)` on a declaration. Chaining `.where()` before or after `.alias()` preserves the type and rules. An aliased field accepts only its declared spellings by default, as `Column` did. Accepting the Python name as well is [opt-in](#external-only-fields).

```python
from typing import Annotated
import licanius as lc

class Purchase(lc.ValidationModel):
    order_id: Annotated[int, lc.Alias("orderId", accept=("ORDER_ID",))]
    quantity: lc.Field = lc.Int64().alias("itemCount").where(lc.Gt(0))

rows = [{"ORDER_ID": 7, "itemCount": 2}, {"orderId": 8, "itemCount": 3}]
report, internal = lc.records.read(rows).normalize(Purchase)
assert internal == [{"order_id": 7, "quantity": 2}, {"order_id": 8, "quantity": 3}]

report, external = lc.records.read(rows).normalize(Purchase, names="alias")
assert external == [{"orderId": 7, "itemCount": 2}, {"orderId": 8, "itemCount": 3}]
```

**Input.** Match the primary alias or an alternative exactly, even in strict mode, plus the Python name when the field sets `allow_name=True`. An unaliased field matches its Python name. No spelling takes priority. Changing `coerce` affects values only. Require nonempty, distinct string spellings. Reserve every name at each model scope during compilation, including inherited and excluded fields and Python names that input cannot use. Reject collisions across fields. Reject multiple markers on a field and aliases on collection items. Keep literal punctuation, including dots. Preserve exact declared keys for identity-preserving `TypedDict` APIs.

| Boundary | When names resolve | Two spellings of one active field |
|---|---|---|
| `lc.records.read_one()` and `lc.records.read()` | Independently for each dict, including each nested dict. Rows may differ. | Report `duplicate_field` at that row and field. |
| JSON, including embedded JSON | Per object after decoding key escapes | Distinct keys resolving to one field give `duplicate_field`. A repeated identical decoded key remains a `JsonDocumentError` at the document boundary or `invalid_json` for an embedded payload. |
| Arrow | Once per supplied schema, recursively for struct fields. Use the same binding for `check_schema` and execution. | Reject the ambiguous schema before scanning values. Preserve exact physical checks and the relative order of active fields. |

For records and JSON, report one duplicate per affected active field in model order, even with equal values or `extra="ignore"`. For dictionaries resolve names before decoding or conversion. In a forward JSON parse an earlier spelling may already have been checked. Discard its provisional results on conflict and skip subsequent value validation and dependent checks for that field. Do not also count it as missing. Apply [projection policies](#inheritance-and-projection) to unknown and excluded names. An Arrow stream binds to its declared schema for the pass. Reject observable schema changes across batches. A separate source can use another accepted spelling.

**Model references.** Use Python names in `FieldRef`, predicates, dataset rules, `formats` and Arrow `text_sources`. Use literal segments for nested paths. Reject unknown references during compilation or preparation. Changing the external spelling alone leaves rules intact. Report known fields and nested paths by Python name, keeping row and list indices. Where available, show the matched source spelling as bounded diagnostic context. Keep input-specific bindings out of the model cache.

**Output.** Use the [selected naming mode](#output-names-and-round-trips). Preserve model order, output limits and atomic failure. `validate()` has no naming flag and never renames source data.

### External-only fields

**Agreed direction.** An aliased field is external-only by default: input must use the primary alias or a declared alternative. Put one keyword-only switch on `lc.Alias(name, *, accept=(), allow_name=False)` and its fluent equivalent. Set `allow_name=True` to also accept the Python field name as an **input key**. Leave unaliased fields alone.

```python
class PartnerOrder(lc.ValidationModel, extra="ignore"):
    order_id: Annotated[int, lc.Alias("orderId")]
    quantity: lc.Field = lc.Int64().alias("itemCount", allow_name=True).where(lc.Gt(0))
```

A partner can require exactly `orderId` while accepting either `quantity` or `itemCount`. Keep this choice on the field across readers. Compile it with the alias and preserve it through `extend`, ancestor selection and nested model reuse. There is no model or reader override.

| Input for the field | Default, as `order_id` | With `allow_name=True`, as `quantity` |
|---|---|---|
| Primary alias | Accepted | Accepted |
| Python name | `forbidden_name` | Accepted |
| Both spellings | `forbidden_name` in either order | `duplicate_field` |
| Neither spelling | Missing required field | Missing required field |

- Keep alternatives in `accept` valid in either mode. For a single permitted spelling, leave `accept` empty. Require a real Boolean. Reject a primary alias or alternative equal to the field's own Python name. To accept the Python name, set `allow_name=True`. To emit it, use `names="python"` or drop the alias. Reserve that name against collisions with other fields.
- A rejected Python name on an active field is a known violation even with `extra="ignore"` or `coerce=True`. In records and JSON, report one `forbidden_name` for that field ahead of logical duplicate or missing checks. Skip its value and dependent checks. Preserve JSON syntax and repeated decoded key errors. Arrow rejects the name at schema binding: the native schema matcher reports it in place of the field's missing finding for every producer, so the count and summary never depend on retained findings. Use the Python path and identify the expected alias within diagnostic limits.
- For an excluded field, apply `if_present` or the effective extra policy to every reserved spelling, including a rejected Python name. Restoring the original field restores its input restriction.
- Keep Python names for rule references and diagnostic paths. The output mode never changes which names the input accepts.

### Output names and round trips

**Agreed direction.** Give `normalize()` the keyword-only option `names: Literal["python", "alias"] = "python"`. By default emit Python field names, the same names that rules, `formats` and diagnostic paths use. With `names="alias"` emit each field's primary alias where it has one. Never echo an input-only alternative from `accept`. Unaliased fields always use the Python name.

| Call on `PartnerOrder` above | `order_id` | `quantity` | Unaliased fields |
|---|---|---|---|
| `names="python"` (default) | `order_id` | `quantity` | Python name |
| `names="alias"` | `orderId` | `itemCount` | Python name |

```python
row = {"orderId": 7, "itemCount": 2}
report, result = lc.records.read_one(row).normalize(PartnerOrder)
assert result == {"order_id": 7, "quantity": 2}

report, external = lc.records.read_one(row).normalize(PartnerOrder, names="alias")
assert external == {"orderId": 7, "itemCount": 2}
assert lc.records.read_one(external).validate(PartnerOrder).valid
```

**Call scope.** Reject unknown modes, including Booleans and `None`, with `InvalidOptionError` before automatic source acquisition. Keep the choice local to the call. It leaves input matching, coercion, validation rules, diagnostic paths and the cached model unchanged. `validate()` has no output naming option.

**Round trips.** `"alias"` always emits accepted names, so its output revalidates against the same model. The default `"python"` output suits application code. Reimporting it reports `forbidden_name` for each aliased field that does not set `allow_name=True`. Use a compatible reader for the output representation. For example, `lc.json.read(...).normalize(...)` returns records.

### Nested output names

**Agreed direction.** Pass the same mode through the entire result. At each object, its own model chooses the key for each declared field. A parent chooses the key containing a child. A child chooses the keys inside it. Keep a single call option without per-path overrides or format-specific defaults.

```python
from typing import Annotated
import licanius as lc
import licanius.json as json

class Item(lc.ValidationModel):
    product_id: Annotated[int, lc.Alias("productId")]
    unit_price: Annotated[int, lc.Alias("unitPrice", accept=("PRICE",))]

class Basket(lc.ValidationModel):
    line_items: Annotated[list[Item], lc.Alias("lineItems")]

row = {"lineItems": '[{"productId":7,"PRICE":12}]'}
reader = lc.records.read_one(row, formats={"line_items": json.JsonFormat()})
report, output = reader.normalize(Basket)
assert output == {"line_items": [{"product_id": 7, "unit_price": 12}]}
report, external = reader.normalize(Basket, names="alias")
assert lc.records.read_one(external).validate(Basket).valid
```

| Mode | Result for the basket |
|---|---|
| `"python"` | `{"line_items": [{"product_id": 7, "unit_price": 12}]}` |
| `"alias"` | `{"lineItems": [{"productId": 7, "unitPrice": 12}]}` |

**Models and collections.** Emit active fields in declaration order at each level. Preserve nulls, empty collections, element order and list positions. Apply the mode independently to every occurrence of a reused model. Exclusions and ignored extras stay out of the output. For Arrow select column and struct field names from the plan, even with zero rows or all-null parents. Preserve the selected physical layout and list structure.

**Embedded formats.** Address `formats` by Python path in every mode. Decode the declared payload, then name the logical fields exactly as for native nested input. The example returns a list of dicts under the [embedded output policy](#normalized-embedded-values). To revalidate, use a records reader on the normalized value. A declared decoder passes an already structured value through and must stay declared when it establishes a required JSON-family boundary. An error at `line_items[0].unit_price` keeps that Python path in every mode.

### Field order and typing

```python
from typing import Annotated, ClassVar

class Line(lc.ValidationModel):
    sku: str
    quantity: lc.Field = lc.Int64().where(lc.Gt(0))
    discount: Annotated[int, lc.Ge(0)]
    note: lc.Field = lc.String().nullable().alias("comment")
    version: ClassVar[int] = 1
```

Use ordinary annotations, including `Annotated`, or assign declarations directly. In an assignment-only class the marker is unnecessary. When interleaving new annotated and assigned fields in one class, mark every new assignment with `: lc.Field` so one annotation order determines the result. An inherited slot already has a position. Reject ambiguous mixes, a marker without a declaration and competing annotation and declaration types. Never sort by name or inspect source text. Check deferred annotations across supported Python versions.

### Static typing

Each wheel ships inline annotations and a `py.typed` marker. The installed-wheel checks run strict mypy and Pyright against declarations, readers, settings and reports across the supported Python minors.

Fluent methods such as `.where()`, `.nullable()` and `.alias()` preserve the concrete declaration type. For example, `String().where(MinLength(1))` is accepted and `Int64().where(MinLength(1))` is diagnosed. Operand annotations also distinguish temporal ticks, decimal coefficients and primitive numbers. Use `JsonFormat()` with a list or struct field. Report objects expose read-only attributes and come from a reader.

Static checks cover declared types and fixed choices such as temporal units and null policies. The compiler still verifies exact runtime types, numeric bounds, enum membership values, field references, adapter support and rules inside `Annotated` metadata. A field annotated only as `lc.Field` loses its specific rule domain. Use the `project=` class keyword to extend or exclude inherited fields in typed code. Both checkers validate the projection arguments. Compilation checks field names, ancestor relationships and compatibility with the inherited field. Class-body assignments using `extend()` and `exclude()` remain supported and can produce attribute override errors in type checkers.

`lc.arrow.Reader.normalize()` exposes successful output through the `lc.arrow.ArrowTable` protocol. Arrow sources retain a broad input type because the reader also accepts C Data and C Stream producers and allows schema checks without acquiring a source.

### Inheritance and projection

Use Python field names as keys in the `project=` mapping. Licanius copies each key and operation into the class snapshot at creation. A class can project inherited fields and declare new fields. A name may have only one declaration in the same class. Annotate reusable mappings as `Mapping[str, lc.Projection]` when an explicit type is needed.

```python
class Small(Order, project={"quantity": lc.extend(lc.Le(10))}):
    pass

class Bulk(Order, project={"quantity": lc.extend(lc.Ge(100))}):
    pass

class Combined(Small, Bulk, project={"quantity": lc.extend(lc.Le(500), from_=Bulk)}):
    pass

class Public(Combined, extra="ignore", project={"quantity": lc.exclude(if_present="forbid")}):
    pass

class Restored(Public, project={"quantity": lc.extend(from_=Combined)}):
    pass
```

1. Reserve slots by walking declarations in reverse Python MRO, visiting each class once. Replacing, excluding or restoring a field keeps its slot. Append new fields in class order. Resolve the winning explicit declaration by normal Python MRO, including exclusions and `ClassVar` masks. Never union sibling constraints implicitly.
2. A fresh annotation or declaration replaces the entire field, including aliases and rules. `lc.extend(*rules)` appends to the winning active field. `lc.extend(from_=Parent)` copies that ancestor's effective active field exactly. `lc.extend(*rules, from_=Parent)` selects and appends. All three work on either declaration style. In the example, 100 through 500 pass. The upper bound of 10 is absent.
3. Reject an empty `extend()`, unknown names, unrelated or inactive selected parents, incompatible rules, and any accepted spelling shared by two fields, including excluded fields. Reject dangling predicates, dataset rules and format selectors. Never modify parent snapshots.
4. `lc.exclude()` masks an inherited field, retaining all reserved spellings and its slot. Repeated exclusion of a known mask is safe. Restore with explicit ancestor selection or a fresh declaration. Bare extension of a mask fails. An exclusion on a higher-priority branch wins until explicitly replaced.
5. `extra="forbid"` is the default. Allow `extra="ignore"` per model. Inherit the policy and require an explicit choice when parents disagree. `exclude(if_present="ignore")` or `exclude(if_present="forbid")` overrides the policy for every reserved spelling of that excluded field. Omission follows the effective model policy. A missing excluded field always passes.

Validate only active fields. Report forbidden keys or columns as extras once per input occurrence at the usual row or schema scope. For Arrow, compare the active columns in their original relative order after skipping permitted extras. Require exact physical layouts and reject duplicate names. Ignore permitted extras and exclusions without applying their old rules, conversions or decoders. Always enforce structural safety, JSON syntax and duplicate-key checks, input limits and Arrow ownership. Normalize active fields in model order using the [selected output names](#output-names-and-round-trips). Drop ignored and excluded data even in nested lists. Each nested model controls its own policy. A late failure discards the entire output.

## Shared formats and embedded data

```python
class Details(lc.ValidationModel):
    units: int

class Event(lc.ValidationModel):
    data: Details

source = [{"data": '{"units":2}'}]
reader = lc.records.read(source, formats={"data": json.JsonFormat()})
report, output = reader.normalize(Event)  # [{"data": {"units": 2}}]
```

A format is an immutable description of how to interpret a value. Its private binding takes the source or field representation, target schema and operation settings and returns a prepared decoder or a bounded unsupported reason. The decoder reads within the current validation budget and writes findings into the current report. The same JSON format backs the top-level JSON reader and a field decoder in records. Only the outer reader owns a session. An explicit format decodes even in strict mode. `coerce` separately controls logical conversion after decoding. Never guess JSON from a string or fall back to a different decoder on failure.

- Allow an immutable model default such as `lc.Struct(Details).format(json.JsonFormat())`. Resolve explicit reader overrides first, then the model default, then native values. An explicit `None` clears a default unless the decoder establishes a required JSON-family boundary. Address a field by its Python name and use a tuple of Python names for a nested path. Reject unknown, excluded, overlapping and incompatible targets before scanning. Bind overrides per call without changing the cached model.
- Target embedded JSON objects and arrays in Python `str` or `bytes` fields of `lc.records.read_one()` and `lc.records.read()`. A query yielding dicts uses the records path. Decode only the declared field, retain the outer row and prefix inner paths and list indices. Native nested Arrow values remain supported. An explicit JSON decoder on an Arrow field is an unsupported route in 0.13. Clear an optional model default with `None` to validate native nested values. To use JSON or Arrow with a model that requires a decoder boundary, use a separate model for its native input.
- Keep malformed top-level JSON as a source exception. A malformed embedded payload produces one field-local `invalid_json` finding and suppresses dependent checks for that subtree. Share the outer error cap, exact count and workspace budget. Apply the standalone scanner’s depth, string-token, number-token and member limits to each embedded value. Limit the complete encoded payload to 1 MiB. Reserve parser capacity before acquiring the source and reuse it across the pass. The public estimate is unknown because decoded containers and UTF-8 copies add input-dependent workspace. Charge them while they are live, including partial values from malformed payloads until they are discarded. Apply the [commit and rollback rules](#exact-summaries-for-json) to totals and details. Reject `summarize=True` with an embedded decoder as unsupported in 0.13, until the [exact summaries phase](phases/exact-summaries.md) adds groups. Merge findings in deterministic logical order. Reject unsupported output combinations before acquisition. No independent report per cell or unbounded intermediate tree.

### Normalized embedded values

**Agreed direction.** When a field declares a decoder, `normalize()` returns its logical value on success. Use the same output shape for equivalent native and encoded inputs. For embedded JSON in records this means dicts and lists. Keep ordinary text and bytes opaque when their declared type accepts them and no decoder applies. Clearing a decoder on a structured target requires an already structured input.

| Caller needs | Suggested operation |
|---|---|
| Inspect embedded values and keep the original spelling, whitespace and bytes | Run `validate()` and keep the caller-owned input. Validation returns a report and consumes a pass. |
| Work with validated, projected data | Run `normalize()`. Apply recursive naming and projection in strict and coercing calls. |
| Write the cleaned payload to a JSON text column | Encode the normalized field for the destination after a successful call. This creates new text. |

```python
import json as std_json
from typing import Annotated
import licanius as lc
import licanius.json as json

class Counts(lc.ValidationModel, extra="ignore"):
    item_count: Annotated[int, lc.Alias("itemCount", accept=("qty",))]

class Receipt(lc.ValidationModel):
    data: Counts

row = {"data": '{ "qty": "2", "internal": true }'}
reader = lc.records.read_one(row, formats={"data": json.JsonFormat()})
report, result = reader.normalize(Receipt, coerce=True, names="alias")
assert report.valid and result == {"data": {"itemCount": 2}}

# Application code for a destination that requires JSON text.
stored = {**result, "data": std_json.dumps(result["data"], separators=(",", ":"))}
assert stored == {"data": '{"itemCount":2}'}
assert row["data"] == '{ "qty": "2", "internal": true }'
```

Returning the original text here would restore the ignored field, the input-only key and the string value. Even without coercion, projection and naming can change a payload. Avoid a `preserve` flag or a shortcut that returns text only for unchanged rows. A field must have a predictable type across rows. If a destination needs a different encoding, its encoder must support the normalized types. Application encoding costs fall outside `max_output_bytes`.

A one-pass source is consumed even when only validating. Callers needing exact originals must retain them as they arrive. Do not buffer a second raw copy for replay. Charge decoded output to the existing output limit and decoder scratch to the shared workspace. If the reader cannot produce the requested logical layout, return unsupported during preparation. Never fall back to raw input on malformed data, limit failure or an unsupported layout.

### Reader format binding

Accept a supported adapter description with a private binding for the model, source representation, budgets and diagnostics. A custom reader supplying an existing format through `open_source()` reuses that binding. Reject an unrelated object with a `decode` method before automatic acquisition. Never call it to discover support. A recognized format on an unsupported route follows the [preparation rules](CONTRACT.md#reader-first-python-api-013).

[Additional format combinations](phases/format-composition.md), [standalone encoding and decoding](phases/standalone-formats.md) and [user-defined field decoders](phases/custom-decoders.md) have separate proposals.

## Distribution and migration

Use five coordinated Python distributions. Pin all dependencies between them to the same release, ship `py.typed` with each, and retain the three shared Rust crates from 0.12.2.

| Distribution | Required Licanius dependencies | Responsibilities |
|---|---|---|
| `licanius-api` | None | Pure Python `licanius_api` with the shared interface and the `records`, `json` and `arrow` modules |
| `licanius-records` | `licanius-api` | Native records implementation |
| `licanius-json` | `licanius-api` | Native JSON implementation |
| `licanius-arrow` | `licanius-api` | Native Arrow implementation |
| `licanius` | `licanius-api` and `licanius-records` | Pure Python facade with the same types and reader factories as `licanius_api` |

`licanius[json]` adds `licanius-json`. `licanius[arrow]` adds `licanius-arrow` and PyArrow. For a direct adapter install, import `licanius_api as lc` and use the corresponding reader module. The modules are always importable and construct lazy readers. Native providers load when an operation needs them. Each adapter binds its own native scalar helpers. A constrained direct `lc.BaseSettings` subclass binds the first installed adapter helper in the order records, JSON, Arrow, so a direct JSON or Arrow install needs no other adapter. Bind models to immutable descriptions and prepare executable native plans in the consuming wheel. Never exchange native pointers between wheels.

The shared API supplies `lc.json.JsonFormat()`, and the records adapter supplies the parser for embedded JSON. The JSON extra supports standalone JSON documents. Both wheels link the shared Rust scanner. The records operation accounts for parser storage and temporary decoded values. The records decoder uses its own native provider and shares the outer report. Reject mismatched packages before acquisition. See the [coordinated distribution gates](RELEASING.md#013-reader-distribution-gates).

| 0.12 usage | 0.13 replacement |
|---|---|
| `report.requested_workers`, `report.effective_workers`, `report.simd_backends` | Read the same names under [`report.execution`](#execution-statistics). |
| `report.managed_bytes`, `report.capacities` | Use [`report.workspace.managed_bytes` and `report.workspace.categories`](#workspace-usage). `report.failure_summary` remains direct. |
| Exact string checks on issue and summary codes | Compare directly with strings or [`lc.DiagnosticCode`](#public-diagnostic-codes) members. Pass `code.value` to APIs requiring exact `str`. |
| `SchemaReport.issue_count`, `SchemaReport.issues` and `SchemaIssue` | Use `ValidationReport.error_count`, `ValidationReport.errors` and `ValidationIssue`. Use `stage` to identify metadata results and `scope` for individual findings. |
| Catch `SchemaMismatchError` during Arrow validation | Inspect the invalid report or call `report.raise_for_errors()` to raise explicitly. |
| `lc.Column("orderId")` on `order_id` | `lc.Alias("orderId")` keeps the exact key requirement. Add `allow_name=True` to also accept `order_id`. `normalize()` emits `order_id` by default and `orderId` with `names="alias"`. |
| External names in `FieldRef` and Arrow `text_sources` | Use Python field names, including each nested field segment. Audit references when a spelling changes meaning. |
| Per-operation `memory_budget`, `max_errors` and `summarize` | Pass `lc.ValidationOptions(max_workspace_bytes=..., max_errors=..., summarize=...)` as `options` |
| `schema.records.validate_one(row)`, `schema.validate_rows(rows)` | `lc.records.read_one(row).validate(schema)`, `lc.records.read(rows).validate(schema)` |
| `schema.arrow.validate(table)`, `schema.validate_many(table)` | `lc.arrow.read(table).validate(schema)` |
| `schema.json.coerce(data)`, `schema.coerce_rows(rows)` | Select the reader and call `normalize(schema, coerce=True)` |
| `schema.arrow.validate_text`, `schema.arrow.coerce_text` | Declare source layouts on `lc.arrow.read` and pass `coerce=True` to `validate` or `normalize` |
| `schema.check_support(adapter=..., operation=...)` | `reader.check_support(schema, operation=...)` with the same settings as execution |

When migrating calls on a compiled schema, recompile under 0.13 with any original predicates or dataset rules and pass that snapshot to the reader.

**Migration tradeoff.** A mechanical `Column` to `Alias` replacement accepts exactly the same input keys. Opt in to the Python name per field with `allow_name=True`. Code that reads normalized output by external key needs `names="alias"`. See [output naming](#output-names-and-round-trips).

Remove redundant schema execution routes and compatibility delegates together. Preserve the useful annotation syntax and optional compiler as first-class features. No compatibility guarantee for old entry points, signatures, pickles or serialized plans. Publish migration examples and an explicit support matrix. Portable schema export and runtime descriptors start in 0.14. Node.js, new Arrow layouts and dedicated database packages are outside this phase.
