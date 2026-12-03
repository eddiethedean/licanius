# API reference

This reference covers Licanius 0.4.0. Versions 0.4.0 and 0.3.0 share method signatures. Where 0.2.0 differs, use the synchronized version tabs to see its signature. PyArrow is optional and is only needed when you use it as an Arrow producer.

| Task | Method |
|---|---|
| Validate a CPU Arrow table, batch, or stream | [validate_many](#validate_many) |
| Validate one Python record or an iterable | [validate_row](#validate_row) or [validate_rows](#validate_rows) |
| Return normalized Python records | [coerce_rows](#coerce_rows) |
| Check Arrow metadata without scanning values | [check_schema](#check_schema) |
| Estimate native capacity before validation | [estimate_workspace](#estimate_workspace) |

Start with the [schema guide](guide/SCHEMAS.md), [Arrow guide](guide/ARROW.md), or [Python record guide](guide/ROWS.md). See the [0.4.0 release record](releases/0.4.0.md) for compatibility and measurements.

## Models and descriptors

| Name | Purpose |
|---|---|
| `ValidationModel` | Base of a direct declarative schema subclass; not a data-model constructor |
| `Model.compile() -> CompiledSchema` | Resolve annotations, compile and cache an immutable schema per class |
| `Model.clear_schema_cache() -> None` | Forget this class's compiled snapshot; existing compiled objects remain valid |
| `UInt8`, `UInt16`, `UInt32`, `UInt64` | Unsigned fixed-width integers |
| `Int8`, `Int16`, `Int32`, `Int64` | Signed fixed-width integers |
| `Float32`, `Float64`, `Bool` | Floating-point and Boolean representations |
| `PositiveInt`, `NegativeInt`, `NonNegativeInt`, `NonPositiveInt` | Int64 with a zero comparison |
| `PositiveFloat`, `NegativeFloat`, `NonNegativeFloat`, `NonPositiveFloat` | Float64 with a zero comparison |
| `Gt(value)`, `Ge(value)`, `Lt(value)`, `Le(value)` | Exclusive and inclusive bounds |
| `Range(lower, upper)`, `Min(value)`, `Max(value)` | Inclusive range and bound aliases |
| `Eq(value)`, `Ne(value)`, `MultipleOf(value)` | Exact equality, inequality, and divisibility |
| `Nullable()`, `Column(name)` | Present-null permission and external source name |
| `Dictionary(index_type)`, `RunEndEncoded(run_end_type)` | Require dictionary or run-end encoding for an Arrow scalar field |

Built-in aliases and constraint restrictions are documented under [supported types and constraints](guide/SCHEMAS.md). Model annotations and `Annotated` metadata must be resolvable when compiled. Compilation can raise `SchemaError`; model instantiation is unsupported.

Attach storage markers to scalar fields through `Annotated`. Dictionary keys support the eight explicit integer descriptors. Run ends support `Int16`, `Int32`, and `Int64`. The marker fixes the Arrow storage and structural width. Python record calls use the declared logical scalar directly. See [the encoded Arrow example](guide/ARROW.md#encoded-columns).

## CompiledSchema

Construct using `Model.compile()`. `fields` is the tuple of declared Python field names in declaration order, and `model_name` is the declared class name. The object is immutable.

### validate_many

=== "0.4.0 / 0.3.0"

    ``` { .text .lc-api-signature }
    validate_many(
        source,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        max_batches=None,
        workers=1,
        summarize=False,
    ) -> ValidationReport
    ```

=== "0.2.0"

    ``` { .text .lc-api-signature }
    validate_many(
        source,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        max_batches=None,
    ) -> ValidationReport
    ```

Strict CPU Arrow validation of matching existing data. Returns a frozen report on completion. Structural mismatch raises rather than yielding a data report. Consumes a one-pass stream to exhaustion subject to `max_batches` (includes empty batches). See [Arrow validation](guide/ARROW.md).

### validate_row

=== "0.4.0 / 0.3.0"

    ``` { .text .lc-api-signature }
    validate_row(
        row,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        coerce=False,
        summarize=False,
    ) -> ValidationReport
    ```

=== "0.2.0"

    ``` { .text .lc-api-signature }
    validate_row(
        row,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        coerce=False,
    ) -> ValidationReport
    ```

Validate one record with the same shape and value semantics as a one-item row batch. Zero-based row index is 0. An individual malformed record yields an invalid report.

### validate_rows

=== "0.4.0 / 0.3.0"

    ``` { .text .lc-api-signature }
    validate_rows(
        rows,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        max_rows=None,
        coerce=False,
        summarize=False,
    ) -> ValidationReport
    ```

=== "0.2.0"

    ``` { .text .lc-api-signature }
    validate_rows(
        rows,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        max_rows=None,
        coerce=False,
    ) -> ValidationReport
    ```

Validate a finite iterable of records without collecting or reconstructing it. `coerce=True` checks converted native values without returning converted Python objects. An unsupported top-level collection raises; malformed items and key/field errors are reported. See [Python records](guide/ROWS.md).

### coerce_rows

=== "0.4.0 / 0.3.0"

    ``` { .text .lc-api-signature }
    coerce_rows(
        rows,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        max_rows=None,
        summarize=False,
    ) -> tuple[
        ValidationReport,
        list[
            dict[str, object]
        ] | None,
    ]
    ```

=== "0.2.0"

    ``` { .text .lc-api-signature }
    coerce_rows(
        rows,
        *,
        max_errors=100,
        memory_budget=64 * 1024**2,
        max_rows=None,
    ) -> tuple[
        ValidationReport,
        list[
            dict[str, object]
        ] | None,
    ]
    ```

Require an exact list, validate with explicit coercion, and return canonical dictionaries on success. Return the input list by identity if no conversions are needed; otherwise copy only changed dictionaries into a new list. Invalid input returns `(report, None)`; unsupported top-level inputs and resource failures raise. See [coercion](guide/COERCION.md).

### check_schema

``` { .text .lc-api-signature }
check_schema(
    metadata,
    *,
    max_errors=100,
    memory_budget=64 * 1024**2,
) -> SchemaReport
```

Metadata-only Arrow compatibility, using an available schema exporter such as `table.schema`. Does not export data, pull a batch or scan values. Readable incompatible metadata yields a `SchemaReport`; unsupported or failed metadata export raises.

### estimate_workspace

=== "0.4.0 / 0.3.0"

    ``` { .text .lc-api-signature }
    estimate_workspace(
        *,
        max_errors=100,
        mode="arrow",
        workers=1,
        summarize=False,
    ) -> WorkspaceEstimate
    ```

=== "0.2.0"

    ``` { .text .lc-api-signature }
    estimate_workspace(
        *,
        max_errors=100,
        mode="arrow",
    ) -> WorkspaceEstimate
    ```

Estimate native capacity through the same checked planner as validation; modes are `arrow`, `rows`, `rows_coerce`, and `rows_output`. Pass the same cap, worker ceiling and summary setting as validation. Estimates are exact for known serial reservations and conservative for adaptive worker requests. The estimate covers reserved capacity in bytes.

### Options and limits

All error caps, byte budgets and finite limits require exact nonnegative Python integers within the native size range. `max_rows` and `max_batches` also accept `None`. `coerce` and `summarize` require exact bools. Arrow worker requests require exact ints from 1 through 64. Estimates for Python row modes require `workers=1`. Arrow detail caps above 1,024 use a single call-wide sample buffer and support adaptive partitioning up to the requested worker ceiling. `max_errors=0` retains no details and counts every issue. For generic sources a limit can consume one extra item without validating it. See [memory and limits](guide/RESOURCES.md).

## Reports and issues

Reports, issues and estimates are frozen dataclasses. Tuples are immutable; no report retains the source data or includes cell values.

| `ValidationReport` field | Meaning |
|---|---|
| `rows_examined: int` | Number of rows examined across the full completed input |
| `error_count: int` | Exact total issues, not just the retained detail count |
| `errors: tuple[ValidationIssue, ...]` | Deterministic prefix of retained details |
| `valid: bool` | True if `error_count == 0` |
| `truncated: bool` | True if `error_count > len(errors)` |
| `managed_bytes: int` | Accounted native workspace capacity in bytes |
| `capacities: tuple[tuple[str, int], ...]` | Itemized managed byte categories |

`ValidationReport.raise_for_errors() -> None` returns normally on a valid report; otherwise raises `ValidationError` containing that report. No rescan occurs.

| `ValidationIssue` field | Meaning |
|---|---|
| `row: int` | Global zero-based row index |
| `field_index: int \| None` | Zero-based declaration index; absent for shape-only issues without a declaration |
| `field: str \| None` | Bounded external source name, if available |
| `code: str` | Stable primary diagnostic code |

For a declared field with a `Column` mapping, use `schema.fields[issue.field_index]` to obtain its Python declaration name. Field display names may be truncated; use indices for unambiguous declared-field identity.

| `SchemaReport` field | Meaning |
|---|---|
| `issue_count: int` | Exact metadata mismatches |
| `issues: tuple[SchemaIssue, ...]` | Bounded ordered mismatch details |
| `valid: bool` | True if `issue_count == 0` |
| `truncated: bool` | True if `issue_count > len(issues)` |
| `managed_bytes: int` | Managed metadata-check workspace in bytes |
| `capacities: tuple[tuple[str, int], ...]` | Itemized managed byte categories |

A `SchemaIssue` has `code: str`, `name: str`, `declaration_index: int | None`, `source_index: int | None`, `expected_type: str | None`, and `actual_type: str | None`. Optional fields are populated when applicable. Indices are zero-based.

| `WorkspaceEstimate` field | Meaning |
|---|---|
| `required_bytes: int` | Calculated native workspace capacity |
| `categories: tuple[tuple[str, int], ...]` | Itemized capacity in bytes |
| `estimate: str` | Estimate status from the reservation planner |

### Arrow execution and failure summaries

| `ValidationReport` field | Meaning |
|---|---|
| `requested_workers: int` | Accepted worker ceiling, always 1 for row operations |
| `effective_workers: int \| None` | Largest partition count planned in any nonempty batch. Empty inputs report 0. Legacy manually constructed reports can omit it. |
| `simd_backends: tuple[str, ...]` | Distinct selected Arrow kernels, in the order `portable`, `neon`, `avx2`. An empty tuple means no Arrow kernel ran. |
| `failure_summary: tuple[FailureCount, ...] \| None` | Grouped counts, enabled with `summarize=True`. Disabled reports carry `None`. |

Phase 0.3 appends the new fields after the existing positional fields. Report representation includes them. Worker and backend metadata are excluded from dataclass equality. Equality still includes managed capacity and the optional summary.

Pickled reports and workspace estimates from 0.2.0 load with their original fields and the defaults for the new fields.

A `FailureCount` has `field_index: int | None`, `field: str | None`, `code: str`, and `count: int`. Entries contain only nonzero counts, ordered by declaration index and then code. Non-field issues use `None` for both index and name and appear last, ordered by code. The sum of the group counts equals `error_count` at every cap. A valid summary-enabled report carries an empty tuple. Use [memory, limits and diagnostics](guide/RESOURCES.md#exact-failure-summaries) for examples.

| `WorkspaceEstimate` field | Meaning |
|---|---|
| `requested_workers: int` | Accepted worker ceiling |
| `effective_workers_upper_bound: int` | Maximum partition count covered by the reservation |
| `worker_assumptions: tuple[str, ...]` | Conditions used to derive the bound |

## Diagnostic codes

Declared-field issues are emitted in declaration order for each row, then unexpected-key issues in dictionary insertion order. Rows are ordered globally. A failing field receives at most one primary code; shape issues count separately. A valid present nullable null bypasses scalar rules.

| Validation code | Condition |
|---|---|
| `invalid_row` | Record is not an exact dictionary (no field checks) |
| `missing_field` | Declared key absent, including a nullable key |
| `null_not_allowed` | Present null in non-nullable field |
| `type_mismatch` | Wrong exact type or unsupported conversion route |
| `out_of_range` | Value outside the target physical domain |
| `invalid_token` | Text length, characters or grammar rejected |
| `non_finite` | NaN or infinity; includes float-text parsed overflow |
| `precision_loss` | In-domain conversion cannot represent the source as required |
| `lower_bound` | Declared lower comparison fails |
| `upper_bound` | Declared upper comparison fails |
| `not_equal` | Declared `Eq` fails |
| `forbidden_value` | Declared `Ne` fails |
| `not_multiple_of` | Declared `MultipleOf` fails |
| `extra_field` | Unexpected exact string key |
| `invalid_key` | Key is not an exact string; no user-derived key representation |

Coercion validates token grammar before interpreting numeric value, then finite/range/precision rules before declared constraints. For overlapping declared constraints, lower and upper bounds precede equality, inequality, then divisibility. Arrow physical-type mismatches are schema issues, not cell `type_mismatch` reports.

| Schema code | Condition |
|---|---|
| `duplicate_field` | Repeated source name |
| `missing_field` | Declared source name absent |
| `extra_field` | Unexpected source name |
| `field_order` | Relative ordering of unique common fields differs |
| `physical_type` | Source child's physical type differs or is unsupported |

Metadata issues appear in the table's order: duplicates by source index, missing fields by declaration index, extras by source index, then order and type mismatches by declaration index. Reports may contain independent issues for the same field.

## Exceptions

All package-defined exceptions derive from `LicaniusError`. Ordinary invalid values return reports; exceptions indicate a failed operation or an explicit raising request.

| Exception | Meaning and attributes |
|---|---|
| `SchemaError` (also `ValueError`) | Unsupported or inconsistent schema declaration |
| `InvalidOptionError` (also `ValueError`) | Invalid option or checked size calculation |
| `UnsupportedInputError` | Unsupported source or representation |
| `SchemaMismatchError` (subclass of `UnsupportedInputError`) | Readable incompatible Arrow data schema; `report: SchemaReport` |
| `MemoryBudgetError` (also `MemoryError`) | Managed reservation exceeds budget; `required_bytes: int \| None`, `budget_bytes: int` |
| `CountOverflowError` (also `OverflowError`) | Exact count exceeded its supported native range |
| `ProducerError` | Export, iterator or stream callback failure; inspect the chained cause when available |
| `LimitExceededError` | Source has more items than allowed; `limit_name: str`, `limit: int` |
| `ValidationError` | Explicit raising helper; `report: ValidationReport` |

Native allocation failures and interpreter interruptions may propagate standard Python exceptions. No partial success report is returned for failed operations.

In 0.3.0, `SchemaMismatchError`, `MemoryBudgetError`, `LimitExceededError`, and `ValidationError` preserve their structured attributes when serialized through Python process pools.

## Release scope

Licanius 0.3.0 supports flat fixed-width numeric and Boolean data, native Arrow scheduling, exact optional summaries, and explicit Python scalar coercion. See the [roadmap](../ROADMAP.md) and [engineering contract](CONTRACT.md) for later phases.
