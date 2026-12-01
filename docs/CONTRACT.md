# Proposed validation contract

Status: proposed for 0.1; not an implemented API. Confirm against tests and ADR before publishing. Changes after release require migration notes.

## API shape

```python
from typing import Annotated
from licanius import ValidationModel, UInt64, UInt8, Float64, Range, Nullable

class Employee(ValidationModel):
    id: Annotated[UInt64, Range(1, 1_000_000_000)]
    age: Annotated[UInt8, Range(18, 120)]
    salary: Annotated[Float64, Range(0.0, 1e9)]

schema = Employee.compile()
report = schema.validate_many(table, max_errors=100, memory_budget=64 * 1024**2)
assert report.valid == (report.error_count == 0)
```

Illustrative only. Final names/defaults are gate 1A decisions. `Nullable()` or an explicitly supported optional type permits a null, never a missing field. Proposed later: `validate_rows`, `workers`, `Encoded`. Avoid calling a constructor that validates and reconstructs data; compile schema once, validate an existing object.

## Python annotation mappings

Users may mix familiar Python types and explicit Licanius descriptors within a `ValidationModel`. The compiler normalizes supported aliases into the same canonical descriptor as the explicit annotation before applying rules, compiling schemas or selecting kernels. The mapping is deterministic, independent of the input, platform, value range or producer. The following defaults are planned; each alias becomes available only when its underlying type ships.

| Python annotation | Canonical Licanius type / Arrow physical type | Phase |
|---|---|---|
| `float` | `Float64` / float64 | 0.1 |
| `int` | `Int64` / int64 (signed, fixed 64-bit) | 0.2 |
| `bool` | `Bool` / boolean | 0.2 |
| `str` | UTF-8 / utf8 (32-bit offsets) | 0.5 |
| `bytes` | Binary / binary (32-bit offsets) | 0.5 |
| `list[T]` | Supported standard list of recursively normalized `T` (32-bit offsets) | 0.5 |
| `datetime.date` | Date32 / date32 | 0.6 |

The canonical descriptor names for later types are finalized in their introduction phase. Use explicit descriptors for alternative integer widths/signedness, Float32, large-offset strings/binary/lists, and representation-specific types. Python `int` is not arbitrary precision in this schema: values outside the signed 64-bit domain fail. In strict mode, `float` does not accept integer values as floats; `bool` never substitutes for `int`. Explicit opt-in coercion follows the later conversion contract. Aliases do not authorize Arrow casts, decoding, inference, object reconstruction, or coercion of values/subclasses. Strict Python value rules apply wherever the row path supports the canonical type. Bare `list`, arbitrary `dict`/`Any`/unions, user-defined types, and ambiguous `datetime.datetime`, `datetime.timedelta` or `decimal.Decimal` annotations without required representation parameters fail at schema compilation until explicitly supported. Parameterized type names/metadata are defined when those features ship.

`Annotated[float, Range(0, 100)]` is identical to `Annotated[Float64, Range(0, 100)]`; supported `T | None` / `Optional[T]` or `Nullable()` preserves required-field nullability. Compiler tests must verify equivalent descriptors, report/count/managed-budget behavior, and rejection for each alias and its explicit counterpart. Unsupported aliases fail explicitly before consuming input.

Illustrative future schema (requires 0.5):

```python
class Employee(ValidationModel):
    id: UInt64               # explicit unsigned 64-bit
    age: Annotated[int, Range(18, 120)]  # signed Int64
    salary: float            # Float64
    name: str                # UTF-8
    active: bool             # Bool
    tags: list[str]          # standard list of UTF-8
```

## Basic constraints and reusable types

Public names are proposed and will be finalized with the corresponding release gate. Constraints are declarative metadata on `Annotated[T, ...]` and are compiled once. Combine compatible constraints into one predicate/kernel pass where possible, reject contradictory or unsupported rules at schema compilation, and preserve stable primary error attribution and exact counts. Rules apply to converted target values only when coercion is explicitly enabled.

| Phase | Proposed constraint | Meaning |
|---|---|---|
| 0.1 | `Gt(x)`, `Ge(x)`, `Lt(x)`, `Le(x)` | Exclusive/inclusive numeric comparisons, respectively `>`, `>=`, `<`, `<=`. |
| 0.1 | `Range(lo, hi)`, `Min(x)`, `Max(x)` | Inclusive range and inclusive lower/upper aliases for `Ge`/`Le`. |
| 0.1 | `PositiveFloat`, `NonNegativeFloat`, `NegativeFloat`, `NonPositiveFloat` | Canonical Float64 plus the corresponding zero comparison. Finite policy still applies. |
| 0.2 | `Eq(x)`, `Ne(x)`, `MultipleOf(x)` | Exact numeric equality/inequality and documented divisibility; available on supported fixed-width numeric types. |
| 0.2 | `PositiveInt`, `NonNegativeInt`, `NegativeInt`, `NonPositiveInt` | Canonical signed Int64 plus the corresponding zero comparison. |
| 0.5 | `MinLength(n)`, `MaxLength(n)`, `ExactLength(n)` | Inclusive lower/upper length or exact length, for supported strings, binary values and lists. |
| 0.5 | `StartsWith(s)`, `EndsWith(s)`, `Contains(s)`, `Pattern(p)` | Explicit string content constraints and bounded compiled regular expressions. |
| 0.5 | `NonEmptyStr`, `NotBlank()` | UTF-8 with at least one code point; an explicit whitespace-only rejection rule, respectively. |
| 0.6 | `OneOf(...)`, enum declarations | Exact membership in a finite declared set with immutable prepared rules. |
| 0.6 | `Email()`, `Url()`, `Uuid()` | Documented, bounded offline string format checks. |
| 0.7 | Field comparisons and aggregate/uniqueness rules | Explicit cross-field, row and dataset constraints under the scoped report and memory policy. |

- Numeric comparison parameters must be representable in the canonical type and valid for the rule. Exclusive endpoints are handled exactly (including signed zero, integer extrema and adjacent floats) without overflowing/narrowing bounds or introducing a hidden tolerance. `MultipleOf` requires a finite, strictly positive divisor; integer modulus semantics are exact. A floating-point divisibility policy must explicitly define its interpretation of represented values and any opt-in tolerance before release 0.2, including cases such as `0.3` and `0.1`; do not silently approximate. Decimal divisibility uses the declared fixed-point representation.
- Length limits are nonnegative integers. String length counts Unicode code points, binary length counts bytes, and list length counts elements, including nullable elements. Provide separately named byte-length constraints for strings. No implicit Unicode normalization, whitespace stripping, or grapheme-cluster interpretation. Supported parent-null behavior follows field nullability; present empty values are distinct from null. `NonEmptyStr` allows whitespace-only text; `NotBlank()` uses a documented whitespace definition.
- String content matching is case-sensitive by default and operates on the declared original string. `Pattern` defines its default search vs full-match behavior and any explicit options, supported syntax and pattern/input resource limits. Compile once using a bounded-complexity engine. Reject unsupported constructs instead of silently changing regex semantics.
- Membership and enum rules compare exact canonical values under the existing null/type rules. Format checks validate syntax according to documented version/variant policies; they do not perform DNS, HTTP requests, email delivery checks, normalization or parsing to a different type. Extents such as accepted URL schemes/UUID spellings/email syntax are documented before release. Unsupported representations fail explicitly.
- Reusable aliases compose canonical types with constraints exactly like `Annotated`, preserve the physical width and user-specified additional constraints, and incur no per-row alias dispatch. Alias normalization and all applicable constraints have identical acceptance and diagnostics to the explicit schema.

Illustrative future schema (requires 0.6):

```python
class Employee(ValidationModel):
    id: PositiveInt
    age: Annotated[int, Ge(18), Le(120)]
    salary: Annotated[float, Gt(0)]
    name: Annotated[str, MinLength(1), MaxLength(100)]
    email: Annotated[str, Email()]
    department: Annotated[str, OneOf("HR", "IT", "Finance")]
    skills: Annotated[list[str], MaxLength(20)]
```

## 0.1 semantics

- Exact Arrow names, order, width/signedness and physical type; duplicates, extra/missing fields or unexpected storage reject. Schema nullability governs values; required fields must contain no null. Distinguish metadata-nullable but no observed nulls from actual null slots; decide and document exact structural metadata policy (proposed: allow declaration nullable if no actual prohibited nulls).
- Inclusive and exclusive finite bounds with bound types and range validated at schema compile; contradictory or nonrepresentable bounds reject, not silently narrowed. Float NaN and ±infinity reject unless a future explicit policy changes it. Nullable nulls bypass numerical inspection. Empty input is valid only if structural requirements match.
- No coercion, mutation, filtering, reconstruction, implicit casts, or schema inference. Accept only supported existing CPU buffers. Flags are not promises about producer allocations.
- An ordinary invalid cell gets at most one deterministic primary error; initial precedence is forbidden null, nonfinite, range. If multiple overlapping rules are introduced, compile into a combined predicate or document explicit rule ordering; do not inflate counts.
- Report rows examined, exact total invalid cells, valid, truncated, bounded immutable ordered errors, managed workspace reservation. Errors carry row, field/path, stable code (not cell values). Row index is zero-based global across batches. Ordering by row then declared field order, independent of worker schedule. Cap 0 still counts every failure.
- Structural mismatch, unsupported type/device/encoding, invalid schema, invalid options, budget exhaustion, failed producer/export and unexpected iterator exceptions are distinct exceptions; no partial result presented as success. Unsupported rules fail at compilation, not after skipping.
- Memory budget is engine-managed capacity, not process RAM. Use checked arithmetic, fallible allocation, cap validation and preflight when schema/options known. Explicit future streamed metadata and bounded scratch policies are documented separately. Fail before exporting/consuming when a known reservation won't fit; streaming metadata may only be known after a batch is pulled. Document this exception.
- Worker requests (0.3) are maxima, not promised effective concurrency. Exact output is independent of worker count; report both where possible. Python exceptions and native panics never cross the FFI unsafely; no blanket swallowing.

## Optional coercion

Strict validation is the default on every input path. Coercion is a separate, explicit operation and does not mutate data or infer a target type from values. The target schema remains canonical; Python annotations are aliases at compile time independent of conversion settings. API names below are proposed for their respective phases.

### 0.2 basic scalar coercion

- `validate_rows(rows, coerce=True, ...)` checks coercibility and validates converted native scalars, returning the standard report without reconstructing rows. The strict default rejects mismatched types. `coerce_rows(rows, ...)` returns `(report, normalized_rows)` for an exact list of dictionaries; invalid data returns the report and `None`, or the existing structural/producer exception. Never return partial normalized output. An unchanged list and rows are reused by identity; changed rows are created separately with original field order and unchanged values shared. Accept an iterable on the report-only path; materialized output requirements are explicit.
- First-class text input is exact Python `str`, with a bounded token length (prototype 128 characters, finalize at gate 2F) and ASCII surrounding whitespace for numeric/boolean coercion. Integer target: optional sign and ASCII decimal digits, with target width/signedness/ranges enforced. Float target: documented decimal/exponent syntax and correctly rounded binary64 conversion, then finite/range checks and exact Float32 representability where declared. Bool target: `true`/`false` (ASCII case-insensitive), `0`/`1`, or exact integer 0/1. Integral finite float-to-integer and precisely representable fixed-width integer-to-float are explicit supported conversions. Bool never substitutes for integer/float, fractional/lossy numeric conversions reject, arbitrary subclasses/custom conversion callbacks reject, and unsupported formats fail. Define underflow and signed-zero behavior from the scalar policy; no locale guessing or silent truncation.
- Nullability, missing/extra fields, exact key type and bounds remain enforced. Empty strings or the text `null` are not null by default. The input is untouched and ordinary strings are not normalized implicitly. Use existing deterministic error taxonomy for type/range/nonfinite/precision/null, with checked count and bounded detail for failed conversions.
- Managed budget covers native validation scratch and diagnostics. Explicit converted output (Python rows/scalars, Arrow buffers or serialized bytes), external producer/parser allocations and process RSS are accounted separately. Provide explicit output size/row limits where supported and document any output sizing uncertainty. No input mutation or partially successful normalized result.

### 0.3 text coercion optimization

- Compile target-specific scalar parser and field lookup once, then reuse them across rows. Native-width integer parsing/boxing with full-token lexical fallback preserves error precedence. Schema-order lookup must verify every key and fall back for reordered keys. Construct changed rows once using verified keys without invoking arbitrary input callbacks.
- Optional per-call text/cache mode (`cache=True`) stores bounded token contents, parsed scalars and optionally immutable boxed values keyed by field and exact token. Reserve capacity against managed budget before use, with an uncached fallback when insufficient or low hit-rate. No retained user values after the call; no unbounded interning or cache. Keep caching off by default until repeatable release evidence supports enabling it. Measure correctly rounded float alternatives against the scalar reference; no lossy fast math.

### 0.5 raw text and Arrow string adapters

- Raw JSON and CSV adapters accept caller-owned bytes with explicit record/token/depth limits. JSON validation remains strict unless `coerce=True`; `coerce_json` explicitly requests canonical rows. CSV fields are text and calling `validate_csv`/`coerce_csv` explicitly selects text conversion. Report-only adapters avoid intermediate Python row trees; output adapters produce canonical rows once and return no partial output on invalid input. JSON must validate the entire input, distinguish actual number/string/bool/null tokens, reject duplicate/extra keys and document escaped strings and malformed syntax. CSV defines supported dialect, header mapping/order, quoting/blank lines, UTF-8, ragged row and explicit `empty_is_null` policy; the default treats empty text as text, not null. Reusable bounded record buffers; report separate parser scratch and source bytes. Any supported streaming mode declares limits and batch output/partial delivery semantics.
- Arrow text coercion explicitly validates the declared text source representation against scalar target rules, using existing string offsets/values, null bitmaps and supported native worker/budget policies. Strict `validate_many` still requires matching physical types. An explicit Arrow normalization API may emit new typed buffers or batches; invalid tokens never silently become null, and converted output is not claimed zero-copy. Support dictionary/repeated text efficiently only with logical-count/error-prefix parity.

### 0.6 and 0.8 extensions

- Temporal and decimal text parsers in 0.6 use explicit supported representations, timezone/units and target precision/scale; define any requested rounding policy. They share scalar semantics with available text sources.
- FastAPI in 0.8 supports explicit per-batch coercion and canonical output schemas, direct raw JSON request handling and fused validation/coercion/JSON response serialization. Keep strict-mode row identity where applicable. Validate complete non-streaming responses before sending; never leak invalid partial response data. Bounded diagnostics, request/response limits, output buffering and optional dependencies are documented. Streaming responses are distinct when earlier data can already have been sent.

## User-facing validation helpers

API names below are proposed and finalized in their respective phases.

### Schema explanations and preflight (0.1)

- `schema.check_schema(metadata, max_errors=...)` checks declared structural compatibility against available schema metadata, with bounded ordered mismatch details. It is distinct from row validation and does not certify values, physical buffers or ownership. Accept explicit schema metadata or an already-available producer schema; do not pull a batch or consume a one-pass source to get metadata. Reject unsupported metadata access explicitly.
- Explain a mismatch using field name, expected canonical physical type, actual physical type, and the original annotation when relevant. For example, `Employee.salary expects Float64 (from float); the supplied column is Float32`. Suggest the explicit descriptor only if supported and consistent with the schema intent; never alter the declaration or data automatically. Include missing/extra fields, order, duplicates, nullability policy and unexpected storage as applicable. Keep ordinary validation's structural exception contract and use the same underlying comparison logic.
- `schema.estimate_workspace(...)` uses the same checked reservation planner as validation. Report bytes by category, assumptions, and whether the estimate is exact, a conservative bound, or unavailable because metadata/effective scheduling is unknown. Known insufficient-budget errors provide required and supplied bytes. Include requested/effective worker assumptions once parallelism arrives in 0.3. No RSS prediction or hidden data materialization.
- `str(report)` and stable report summary fields show rows examined, exact failure count, retained detail count, truncation, and managed workspace. `report.raise_for_errors()` returns normally for a valid report and raises a documented validation exception with bounded diagnostics for an invalid report. These helpers require no input rescan or retained input values.

### Row and source-name conveniences (0.2)

- `schema.validate_row(row, ...)` accepts one exact Python dictionary and returns a report equivalent to validating a one-row batch with the same options. Enforce the same structural/value semantics, zero-based row numbering, exceptions, and workspace budget; avoid reconstructing the row.
- `Annotated[UInt64, Column("Account ID")]` explicitly maps a declared Python field to an external source name. Validate that exact column/key, preserve schema order and missing/extra policies, and use the source name in diagnostics with the declared name available to identify the model field. Reject duplicate or conflicting mappings during compilation. Mapping does not rename, copy, or reorder input data.

### Breakdown of failures (0.3)

- An opt-in report mode provides exact counts grouped by field and stable error code. These are independent of the retained error detail cap, including cap zero; group totals reconcile with the existing count and primary-error policy. Use bounded schema/rule-sized counters with checked worker reduction, deterministic field/code order and explicit workspace reservation. No input values, unbounded user-derived grouping keys, or per-failure allocation. Extend later types with explicit grouped-path and failure-scope semantics.

### Schema evolution and typed FastAPI declarations (0.8)

- `OldModel.diff(NewModel)` compares compiled canonical schema metadata without inspecting input data. Include added/removed/reordered fields, source-name/type/nullability/bounds and other rule changes, nested paths and cross-field rules. Explain directional acceptance impact where provable (for example, a narrowed range rejects some previously accepted values). Distinguish equivalent, breaking, compatible/widening and unknown cases according to documented comparison semantics. Do not promise compatibility for rules whose implications cannot be determined.
- Support a TypedDict-based declaration or adapter for the optional FastAPI integration that preserves the user's row type through bulk request and response annotations. The same declared keys, Python field types and supported Licanius constraints drive compiled validation and OpenAPI. Define explicit physical-width metadata where necessary and reject unsupported TypedDict shapes, optional-key semantics or annotations clearly. Verify editor/static checker inference, strict-mode no-reconstruction behavior, and canonical output under explicit coercion. Avoid maintaining parallel runtime and static schema declarations.

## Later explicit extensions

Python rows (0.2): strict mode accepts only exact dict/int/float/bool values for declared types, no subclass or bool/int substitution; exact Float32 representation; missing/extra distinguish shape from value errors. Stream/iterator is consumed, keep no retained row copies in report-only mode. Explicit opt-in coercion is defined above. Decide deterministic row-shape coding and counting before 0.2. Encoded storage (0.4): explicit physical descriptor, key and referenced logical values, correct logical rows and null semantics. A future nested or cross-field error model requires scoped counts and stable ordering (0.5–0.7); reserve extension points without prematurely implementing them.

## 0.2 streaming limits

- A full-input report requires observing end of input. Without a limit, the caller is responsible for supplying a terminating reader or iterable. The engine cannot determine in advance whether a generic source is infinite.
- Optional `max_batches` limits the number of Arrow batches validated, including empty batches. Optional `max_rows` limits the number of Python iterable rows validated. Each accepts `None` (no limit) or a nonnegative integer; invalid options are rejected before consumption. The limits are separate from the managed memory budget and error-detail cap.
- When the limit is reached, make at most one additional pull to distinguish exact-limit exhaustion from excess input. If that pull observes end of input, return the complete report. If it returns an additional item, do not validate it; release any acquired Arrow batch exactly once and raise a distinct limit-exceeded exception (proposed name `LimitExceededError`). This applies even to an extra empty batch and to a zero limit. No partial validation report is returned as success. Document that the probe may consume one extra item.
- A producer error during that probe remains a producer error. Follow the source's ownership and cleanup policy when exiting; never drain the remaining input to enforce the limit. Limits bound validated items and pull counts, not wall-clock time; an individual producer pull may block.

## Non-goals

Implicit parsing or conversion, automatic repair/filtering, per-row model materialization, unrestricted file/format parsing, framework-level quality monitoring, storage/query engine, global process RAM limit, accepting arbitrary native pointers, guaranteeing perfect behavior from nonconforming native libraries.
