---
tags:
  - Engineering design
search:
  boost: 0.5
---

# Validation contract

This is the engineering contract and forward design for Licanius. The [API reference](API.md) covers the shipped interface. See the [roadmap](../ROADMAP.md) for scheduled phases. Changes after release require migration notes. [Published input matrix](guide/INPUTS.md) · [Release records](releases/index.md)

Stable 1.0 consideration requires shipped, verified strict native validation for the Arrow types and layouts listed in the [full Arrow type coverage gate](../ROADMAP.md#full-arrow-type-coverage-before-10).

The [0.12 compatibility review](ADAPTERS.md#compatibility-decisions) weighs design and portability gains against migration costs. In 0.12, validation and normalization report `status="unsupported"` by default when an installed adapter cannot execute a valid request. This outcome has `valid=False`, no error count and no normalized output. Missing packages, malformed inputs and execution failures remain exceptions. See the [migration table](ADAPTERS.md#migrating-from-011).

The [0.12 adapter design](ADAPTERS.md) records the schema-first interface. The [0.13 reader contract](#reader-first-python-api-013) replaces its public execution methods. Earlier examples below describe the API of their respective phases.

## API shape

```python
from typing import Annotated
from licanius import ValidationModel, UInt64, UInt8, Float64, Range, Nullable

class Employee(ValidationModel):
    id: Annotated[UInt64, Range(1, 1_000_000_000)]
    age: Annotated[UInt8, Range(18, 120)]
    salary: Annotated[Float64, Range(0.0, 1e9)]

schema = Employee.compile()
report = schema.validate_row({"id": 1, "age": 30, "salary": 1000.0}, max_errors=100, memory_budget=64 * 1024**2)
assert report.valid == (report.error_count == 0)
```

The [0.1 implementation plan](phases/0.1.md#2-definition-of-the-public-api) specifies the initial API/defaults, report fields and stable error codes. `Nullable()` or an explicitly supported optional type permits a null, never a missing field. 0.2 adds `validate_row`, `validate_rows`, `coerce_rows`, and explicit limits. The Phase 0.3 repository build adds Arrow `workers` and optional `summarize` on Arrow and Python record calls. Phase 0.6 adds native `validate_json` and `coerce_json` for flat JSON arrays. Phase 0.7 extends those routes to fixed-schema structs and homogeneous lists. Avoid calling a constructor that validates and reconstructs data; compile schema once, validate an existing Arrow object.

### Model inheritance (0.11)

The compiler resolves inherited annotations into one ordered schema before binding rules. [Gate 11C](phases/0.11.md#model-inheritance) covers qualification. [Field resolution](phases/0.11.md#field-resolution) reserves positions in reverse Python method resolution order. An annotated override replaces the entire declaration in its original position. For multiple bases, the nearest explicit annotation determines `ClassVar` exclusion. Surviving fields without a local override take the declaration that normal Python MRO finds first (0.13; 0.11 and 0.12 used the first direct base exposing them).

Each ancestor's annotations must resolve in their original scope, even for overridden fields. Check source-name collisions and layout compatibility on the final fields. A child can resolve a collision between bases by replacing an alias.

The effective schema determines required fields, source names, Arrow layout and diagnostic order at every nesting level. `CompiledSchema.fields` retains Python names. The current records, columns, CSV and JSON readers normalize in effective schema order. Selecting alias output names preserves field positions. Each concrete class owns its default snapshot. Predicates and dataset rules belong to the compilation that supplied them.

Inheritance preserves the behavior of an equivalent direct declaration, including strict validation, explicit conversion, resource limits and Arrow ownership. Model classes describe fixed schemas for existing data.

## Python annotation mappings

Users may mix familiar Python types and explicit Licanius descriptors within a `ValidationModel`. In 0.2.0, `float` maps to `Float64`, `int` to `Int64`, and `bool` to `Bool`. Version 0.5.0 adds strings and binary. Phase 0.7 adds the supported nested structs and lists. Version 0.8.0 adds the date alias and explicit temporal and decimal storage declarations. The compiler normalizes supported aliases into the same canonical descriptor as the explicit annotation before applying rules. The mapping is deterministic, independent of the input, platform, value range or producer. Later mappings remain plans until their underlying type ships.

| Python annotation | Canonical Licanius type / Arrow physical type | Phase |
|---|---|---|
| `float` | `Float64` / float64 | 0.1 |
| `int` | `Int64` / int64 (signed, fixed 64-bit) | 0.2 |
| `bool` | `Bool` / boolean | 0.2 |
| `str` | `Utf8` / utf8 (32-bit offsets) | 0.5 |
| `bytes` | `Binary` / binary (32-bit offsets) | 0.5 |
| `list[T]` | Supported standard list of recursively normalized `T` (32-bit offsets), including nested lists and declared models | 0.7 |
| Nested `ValidationModel` / supported TypedDict | Fixed-schema struct with recursively compiled fields | 0.7 |
| `datetime.date` | Date32 / date32 | 0.8 |

The canonical descriptor names for later types are finalized in their introduction phase. Use explicit descriptors for alternative integer widths/signedness, Float32, large-offset strings/binary/lists, and representation-specific types. Python `int` is not arbitrary precision in this schema: values outside the signed 64-bit domain fail. In strict mode, `float` does not accept integer values as floats; `bool` never substitutes for `int`. Explicit opt-in coercion follows the later conversion contract. Aliases do not authorize Arrow casts, decoding, inference, object reconstruction, or coercion of values/subclasses. Strict Python value rules apply wherever the row path supports the canonical type. Bare `list`, arbitrary `dict`/`Any`/unions, unsupported user-defined types, and ambiguous `datetime.datetime`, `datetime.timedelta` or `decimal.Decimal` annotations without required representation parameters fail at schema compilation until explicitly supported. Parameterized type names/metadata are defined when those features ship.

`Annotated[float, Range(0, 100)]` and `Annotated[Float64, Range(0, 100)]` use the same validation rules; supported `T | None` / `Optional[T]` or `Nullable()` preserves required-field nullability. Compiler tests must verify equivalent descriptors, report/count/managed-budget behavior, and rejection for each alias and its explicit counterpart. Unsupported aliases fail explicitly before consuming input.

Example schema for 0.7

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

Version 0.5.0 adds the string, binary and membership rules below. Later names are proposals. Constraints are declarative metadata on `Annotated[T, ...]` and are compiled once. Combine compatible constraints into one predicate/kernel pass where possible, reject unsupported rules and the [specified rule conflicts](phases/0.2.md#3-scalar-representation-and-constraints) at schema compilation, and preserve stable primary error attribution and exact counts. Compilation checks empty representable intervals, equality conflicts and excluded singleton intervals. Other combinations can compile and reject every value during validation. Rules apply to converted target values only when coercion is explicitly enabled.

| Phase | Constraint | Meaning |
|---|---|---|
| 0.1 | `Gt(x)`, `Ge(x)`, `Lt(x)`, `Le(x)` | Exclusive/inclusive numeric comparisons, respectively `>`, `>=`, `<`, `<=`. |
| 0.1 | `Range(lo, hi)`, `Min(x)`, `Max(x)` | Inclusive range and inclusive lower/upper aliases for `Ge`/`Le`. |
| 0.1 | `PositiveFloat`, `NonNegativeFloat`, `NegativeFloat`, `NonPositiveFloat` | Canonical Float64 plus the corresponding zero comparison. Finite policy still applies. |
| 0.2 | `Eq(x)`, `Ne(x)`, `MultipleOf(x)` | Exact numeric equality/inequality and documented divisibility; available on supported fixed-width numeric types. |
| 0.2 | `PositiveInt`, `NonNegativeInt`, `NegativeInt`, `NonPositiveInt` | Canonical signed Int64 plus the corresponding zero comparison. |
| 0.5 | `MinLength(n)`, `MaxLength(n)`, `ExactLength(n)` | Inclusive lower/upper length or exact length for strings and binary values. |
| 0.5 | `MinByteLength(n)`, `MaxByteLength(n)`, `ExactByteLength(n)` | Inclusive minimum, inclusive maximum, or exact length in UTF-8 bytes on string fields. |
| 0.7 | List length constraints | Extend min/max/exact length to supported lists. |
| 0.5 | `StartsWith(s)`, `EndsWith(s)`, `Contains(s)`, `Pattern(p)` | Explicit string content constraints and bounded compiled regular expressions. |
| 0.5 | `NonEmptyStr`, `NotBlank()` | UTF-8 with at least one code point; an explicit whitespace-only rejection rule, respectively. |
| 0.5 | `OneOf(...)`, `OneOf.from_enum(EnumType)` | Exact membership in a finite set of canonical values using immutable prepared rules. Enum declarations use the stored scalar values. |
| 0.5 | `Email()`, `Url()`, `Uuid()` | Documented, bounded offline string format checks. |
| 0.10 | Typed field comparisons and compound predicates | Top-level fields, nested struct paths and explicit list-item scopes with deterministic counts and ordering. |
| 0.11 | Ordered dataset checks | Monotonicity, sequence gaps, and exact grouped count and sum bounds over verified ordered keys. |

- Numeric comparison parameters must be representable in the canonical type and valid for the rule. Exclusive endpoints are handled exactly (including signed zero, integer extrema and adjacent floats) without overflowing/narrowing bounds or introducing a hidden tolerance. `MultipleOf` requires a finite, strictly positive divisor; integer modulus semantics are exact. In 0.2, floating-point divisibility is exact on represented binary values: the exact quotient must be integral, so Float64 `0.3` is not a multiple of `0.1`. No tolerance or rounded division. See the [0.2 scalar rules](phases/0.2.md#3-scalar-representation-and-constraints) for supported repeated constraints, Bool rules and compile-time rejection. Decimal divisibility uses the declared fixed-point representation.
- Length limits are nonnegative integers. String length counts Unicode code points, binary length counts bytes, and list length counts elements, including nullable elements. Use the byte-length constraints to count UTF-8 bytes on strings. No implicit Unicode normalization, whitespace stripping, or grapheme-cluster interpretation. Supported parent-null behavior follows field nullability; present empty values are distinct from null. `NonEmptyStr` allows whitespace-only text; `NotBlank()` uses a documented whitespace definition.
- String content matching is case-sensitive by default and operates on the declared original string. `Pattern` defines its default search vs full-match behavior and any explicit options, supported syntax and pattern/input resource limits. Compile once using a bounded-complexity engine. Reject unsupported constructs instead of silently changing regex semantics.
- Membership and enum rules compare exact canonical values under the existing null/type rules. Format checks validate syntax according to documented version/variant policies; they do not perform DNS, HTTP requests, email delivery checks, normalization or parsing to a different type. Extents such as accepted URL schemes/UUID spellings/email syntax are documented before release. Unsupported representations fail explicitly.
- Reusable aliases compose canonical types with constraints exactly like `Annotated`, preserve the physical width and user-specified additional constraints, and incur no per-row alias dispatch. Alias normalization and all applicable constraints have identical acceptance and diagnostics to the explicit schema.

Example schema for 0.7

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

## Nested models (0.7)

Reusable model annotations and equivalent required-key TypedDict declarations compile to a fixed-schema struct descriptor. Acyclic forward references to a supported declaration resolve at compile time; model lookup must not execute arbitrary per-value callbacks. Reuse compiled submodel definitions across references; rules, aliases and nullability applied at a particular use site remain local to that use site. Reject cyclic schema declarations, unresolved annotations, incompatible layouts or unsupported optional-key semantics before input consumption. The [0.7 phase plan](phases/0.7.md) specifies supported routes, finding precedence and installed acceptance fixtures.

Illustrative required acceptance example (public names are finalized in the phase):

```python
from typing import Annotated
from licanius import ValidationModel, UInt64, PositiveFloat, PositiveInt, MinLength, Column, Ge

class Address(ValidationModel):
    street: str
    city: str
    postal_code: Annotated[str, Column("postalCode")]

class Product(ValidationModel):
    name: Annotated[str, MinLength(1)]
    price: PositiveFloat
    quantity: PositiveInt

class Order(ValidationModel):
    id: UInt64
    shipping_address: Address
    billing_address: Address | None
    products: Annotated[list[Product], MinLength(1)]
    tags: list[str]
    quantities: list[list[Annotated[int, Ge(0)]]]
```

The quantities annotation applies a scalar comparison to each integer at the innermost dimension. An equivalent required-key TypedDict declaration must compile to the same source-facing struct layout, constraints and nullability, yielding identical acceptance and source error paths; declared-model name metadata may differ. For example:

```python
from typing import TypedDict

class AddressDict(TypedDict):
    street: str
    city: str
    postalCode: str

class ProductDict(TypedDict):
    name: Annotated[str, MinLength(1)]
    price: PositiveFloat
    quantity: PositiveInt

class OrderDict(TypedDict):
    id: UInt64
    shipping_address: AddressDict
    billing_address: AddressDict | None
    products: Annotated[list[ProductDict], MinLength(1)]
    tags: list[str]
    quantities: list[list[Annotated[int, Ge(0)]]]
```

TypedDict keys must describe the keys actually present in the preserved source dictionaries (use functional TypedDict syntax for non-identifier keys). A TypedDict alias that would make its declared static key disagree with the returned key is unsupported in the typed identity-preserving API; the ValidationModel form supports distinct declared and external names. No source renaming occurs. Verify `Order` and `OrderDict` as equivalent nested annotations under the same `ValidationModel` wrapper.

- Core APIs validate an exact Python dictionary, a batch/iterable of dictionaries, and equivalent CPU Arrow struct/list columns using one canonical schema; nested input records are exact dicts and nested lists exact lists. Arrow struct field order and names and unencoded physical types are checked recursively, including metadata-only schema preflight. List item wrapper names are producer metadata. Phase 0.7 accepts standard 32-bit-offset `List` and rejects alternative collection layouts and encodings inside or around nested layouts. Fixed schema fields are required unless a later explicit optional-key policy ships. No default insertion, object reconstruction, arbitrary mapping/subclass acceptance or automatic container conversion.
- Distinguish `Address | None`, `list[Address] | None`, `list[Address | None]`, and `list[list[int]]`. A present null parent is checked once against its nullability and child values are not visited. Empty lists differ from null; length applies to the declared dimension including nullable elements. Per-element `Annotated` rules and nested leaf constraints apply independently at each declared level. Missing/extra keys and wrong container types follow the explicit row shape policy, with nested paths and deterministic codes.
- Errors include the zero-based top-level row plus typed field and zero-based index path segments (for example row 42, `products[3].price`). Use unambiguous escaping/rendering for unusual external names. Traverse fields in declaration order and lists in index order; visit a present container's own rules before its children. Invalid container shape/type or null suppresses inaccessible descendants; a length-rule failure on an otherwise valid container does not suppress independent child failures. Count each primary node failure once with exact checked totals and deterministic capped prefix across workers/batches. Store bounded segments and apply the diagnostic byte limits without truncating the underlying count or selecting a different prefix.
- Use a schema-depth bound and bounded traversal stack/metadata per worker. Detect cyclic Python object paths that would be traversed (active ancestors only), reject unsupported depth/cycles explicitly and allow shared acyclic subobjects. Visit shared subobjects per logical occurrence, preserving counts and paths without dataset-sized visited sets. Check raw Arrow parent and child layouts recursively, including slice offsets and validity, before FFI import or typed array construction relies on them. Bound resource usage by schema, depth, workers and cap, not overall element count; input/output memory remains separate.
- In strict and coercibility-report modes, preserve all container identities and never materialize nested model instances. In explicit normalization, convert only supported scalar leaves, reuse unchanged containers/subtrees by identity, copy only necessary ancestor paths and return no output on any invalid input; account for output allocations separately. No promised de-duplication of changed shared subtrees. No arbitrary callbacks. Verify equivalent strict results across supported Python and Arrow paths and opt-in Python normalization. Document source-specific policies.

### Native JSON for nested models

- The 0.7 JSON APIs accept the supported fixed-schema objects and homogeneous lists, including multidimensional lists, under the same declaration used for Python and Arrow. Apply local aliases, required keys, nullability, list length and item rules. Preserve raw numeric lexemes and distinguish token kinds. Require object keys to decode to Unicode scalar values. An unpaired surrogate in a key causes a document error at its first occurrence, before lookup or duplicate comparison. Reject duplicate decoded keys at every object depth. Both checks apply inside unknown keys and wrong-shaped values whose descendants are skipped for value findings.
- Reuse the JSON record, token and depth limits and deterministic path and diagnostic rules. Report-only checks avoid decoded Python row trees. Explicit normalization constructs canonical rows and returns a result only after the entire input validates. Immutable text and float values may share instances within one normalized JSON result. Attribute parser, traversal and output-builder scratch separately from input bytes and retained output.
- Nested normalization accepts the optional exact bool `large_string_cache`. It selects 64 short-string cache entries instead of the default eight for a single call. Match it on `estimate_workspace(mode="json_output")`. The larger reservation counts against `memory_budget`. Validation rules and finding order are the same with either cache size. Other modes and flat schemas reject `True`.

### Native CSV (0.21)

[CSV](guide/CSV_RECORDS.md) treats present cells as text unless an unquoted cell matches an explicit null token. Compare tokens before conversion. Only explicit conversion enables numeric, Boolean, date, timestamp and decimal text checks. Bind supplied names before automatic acquisition and source names before processing data rows. Validate syntax even in ignored columns. Header mismatches produce zero-row metadata reports for validation and normalization. Both byte filters require a source header. Row streams accept supplied names. All streams fail before delivering output on a header mismatch. Apply [explicit import rules](guide/CSV_RECORDS.md#dialect-and-limits) before checking the model. Retain unmodified bytes for forwarding. Comments and skipped rows after the header retain source positions and consume the row limit.

Normalize to owned rows only on whole-input success. Use the same row decision for accepted and rejected streams, ordered events and batches, independent of global or local diagnostic caps. [Events](guide/CSV_RECORDS.md#route-accepted-and-rejected-orders) use half-open byte spans, own their output and omit original bytes unless requested. Enforce both per-row and per-batch output ceilings. Positional reads, previews and dialect suggestions never certify a file. Publish final totals only after clean exhaustion and delivery. A fatal error leaves previously delivered bytes with the caller. [Parsing and error precedence](phases/csv-reader.md#parsing-rules) · [Inspection](READERS.md#filtered-read-preflight)

### Planned NDJSON reader (0.22)

The [JSON Lines reader](phases/ndjson-reader.md#line-rules) applies existing JSON value rules per line. Count original lines from zero. A recoverable syntax error replaces that line’s provisional findings with one unbound `invalid_json`. Fatal source and limit errors discard the report. Keep the JSON array reader’s document errors unchanged.

Use the [shared streaming state](phases/csv-reader.md#shared-streaming-validation) for exact counts, bounded details and opt-in summaries. Normalization remains atomic. Filtered reads preserve original accepted line bytes, including terminators, and publish final counts only after clean exhaustion.

### Future nested-model extensions

Host-language mappings and discriminated unions require dedicated decisions and gates. Use an explicit discriminator and literal-to-compiled-variant mapping for host unions. Reject missing, unknown and ambiguous tags and verify variant-specific paths and any OpenAPI mapping. Typed mappings require explicit key and value descriptors, duplicate and null-key policies, defined ordering and bounded traversal. Recursive model declarations require explicit schema reference resolution, checked maximum data depth and active-path cycle detection. Generic models require fully resolved type parameters at compilation, stable canonical descriptor identity and static rule dispatch. Each supported source requires a defined representation and independent correctness, ownership, managed-budget and benchmark evidence.

<a name="planned-arrow-collections-and-encodings-018019"></a>

### Arrow collections and planned encodings (0.18–0.19)

- Extend the 0.7 traversal to each reachable logical occurrence. A shared physical slot can contribute one primary failure at each reachable logical path. Keep global row and declared field order, then traverse list positions and map entries in their stored logical order. Within a map entry, visit the key before the value. A union visits its active variant. Dictionary indices, physical child offsets and run indices are storage coordinates. Render diagnostics using the logical position and typed path segments.
- Check structural metadata required for safe traversal under the producer trust contract before using it. An invalid live reference, inconsistent child layout or overflowing coordinate is a structural failure at any cap. User rules visit values reachable through present parents and active variants. A null parent follows its own nullability rule and suppresses descendant rule failures. Apply the [physical checks](phases/0.18.md#physical-checks) independently of which user rules are present.
- Count every reachable failure with checked arithmetic and retain the same capped prefix across batches, slices and supported workers. Reserve bounded traversal state and diagnostics. Treat any separately budgeted rule state and producer or normalized output allocations according to their own contracts. Measure reuse and amplification from overlapping views, repeated dictionary references and clipped runs without materializing their logical expansion.

The [0.18 implementation](phases/0.18.md#findings-and-rules) uses an entry index followed by `key` or `value` for map paths and the selected variant name for union paths. Reject nullable and direct Null key declarations during compilation and contract loading. An actual null key, including a logically null union selection, is a structural error. Explicit uniqueness counts each later duplicate in entry order and reserves [separate per-map workspace](phases/0.18.md#map-uniqueness-and-limits).

Check [dense offset ordering](phases/0.18.md#dense-union-compatibility) per ID in physical array order for selected unions. Preserve the 0.17 tag and bounds checks on ignored unions. Apply the [logical visit limit](phases/0.18.md#logical-visit-limit) across the entire strict scan. Selecting a new layout enables a finite default. Exhaustion raises a limit error and discards all findings, even at detail cap zero.

The [0.19 storage declaration](guide/ARROW.md#composed-storage) binds storage to a specific field or item. A dictionary of lists differs from a list of dictionary values. Resolve each layer before applying the occurrence’s null policy and rules. Storage adds no path segments. Repeated references and clipped runs preserve [logical visit charges](phases/0.19.md#work-and-limits), counts and row-major order. For [runs with zero logical visits](phases/0.19.md#runs-with-zero-logical-visits), weight repeated outcomes by the clipped span length and enumerate only retained details. The [transport checks](phases/0.19.md#transport-observations) remain open.

### Canonical Arrow extensions (0.20)

The [seven declarations](phases/0.20.md#declarations-and-exchange) preserve extension identity and exact storage in Arrow-family contracts. Inspect the reserved keys at their declared field. Compare decoded parameters so equivalent producer serializations match. Preserve [dictionary and extension placement](phases/0.20.md#dictionary-and-extension-placement) in the contract. Reject ambiguous plans on IPC and JS tables before acquisition and require a lossless public input on both bindings. Keep the plain record root and explicit rejection of unsupported operations before acquisition.

**Timestamp With Offset exception.** The [0.1 rule](#01-semantics) normally ignores Arrow nullable flags for schema matching. For `arrow.timestamp_with_offset` alone, the [canonical storage definition](https://github.com/apache/arrow/blob/apache-arrow-26.0.1/docs/source/format/CanonicalExtensions.rst) requires both immediate children, `timestamp` and `offset_minutes`, to declare `nullable=false`. Either nullable flag gives one `physical_type` at the extension field with zero rows examined, even on empty input. With matching flags, a present parent and an actual null component give `null_not_allowed` at that component. The parent still follows its declared nullability. Ordinary structs retain the existing behavior.

Apply the [failure boundaries](phases/0.20.md#failure-boundaries) to schema checks and strict scans. For example, a different declared tensor height fails at metadata with zero rows. A row with too few elements for its own shape contributes a data finding at its logical path. Check physical integrity independently of reachability. Preserve repeated findings and visit charges through encodings. [Arrow JSON](phases/0.20.md#json-values) checks syntax without invoking a model decoder.

## 0.1 semantics

- Exact Arrow names, order, width/signedness and physical type; duplicates, extra/missing fields or unexpected storage reject. Schema nullability governs values; required fields must contain no null. Arrow nullable metadata flags are ignored for structural compatibility; check actual null slots against the declared rule. A flat record struct root must contain no null rows and must have no Arrow extension name marker. Encoded and extension children reject. Extension checks use the name marker and leave binary metadata payloads uninterpreted. No requested conversion schema, implicit producer conversions or fallback after a failed export.
- Inclusive and exclusive finite bounds with bound types and range validated at schema compile; contradictory or nonrepresentable bounds reject, not silently narrowed. Float NaN and ±infinity reject unless a future explicit policy changes it. Nullable nulls bypass numerical inspection. Empty input is valid only if structural requirements match. Finite one-pass Arrow streams are consumed to observed exhaustion in 0.1, including empty batches; an unbounded stream requires caller-controlled termination (0.2 adds explicit limits). On producer failure, release acquired resources and raise with no partial success.
- No coercion, mutation, filtering, reconstruction, implicit casts, or schema inference. Accept only supported existing CPU buffers. Flags are not promises about producer allocations. Callers and producers must keep value, validity, offset and child buffers stable from export through return, including all writable aliases; lifetime ownership alone cannot prove stability. Licanius does not synchronize external writers.
- An ordinary invalid cell gets at most one deterministic primary error; initial precedence is null_not_allowed, non_finite, lower_bound, upper_bound. Bounds combine by intersection; integer endpoints require exact in-domain ints, Float64 endpoints require finite floats or losslessly representable ints. Reject intervals with no representable finite value. If multiple overlapping rules are introduced, compile into a combined predicate or document explicit rule ordering; do not inflate counts.
- ValidationReport exposes rows_examined, error_count, valid, truncated, immutable errors, managed_bytes and managed capacity categories; errors include global row, field index, display name and code. Errors carry row, field/path, stable code (not cell values). Row index is zero-based global across batches. Ordering by row then declared field order, independent of worker schedule. Cap 0 still counts every failure. Bound individually rendered source names and paths to 256 UTF-8 bytes, including a stable truncation marker; render at UTF-8 boundaries. Use stable field indices and bounded structural issue codes for exact identification when names are shortened. Apply this to reports, schema checks, exceptions and HTTP responses, including unexpected names; bound each rendered detail to 1 KiB before transport escaping, with any escaping expansion bounded separately. Use compact field indices in native samples and account for rendered Python/HTTP output separately; never build an unbounded intermediate rendering or forward arbitrary producer exception text into default diagnostics. Count/order is determined before display truncation.
- Structural mismatch, unsupported type/device/encoding, invalid schema, invalid options, budget exhaustion, count overflow and failed producer/export are distinct exceptions using the [0.1 error baseline](phases/0.1.md#exceptional-outcomes); no partial result presented as success. Unsupported rules fail at compilation, not after skipping.
- Default max_errors is 100 and memory_budget is 64 * 1024**2 bytes; both accept exact nonnegative integers excluding bool. Memory budget is engine-managed capacity, not process RAM. Use checked arithmetic, fallible allocation, cap validation and preflight when schema/options known. Explicit future streamed metadata and bounded scratch policies are documented separately. Fail before exporting/consuming when a known reservation won't fit; streaming metadata may only be known after a batch is pulled. Document this exception.
- Worker requests (Phase 0.3 repository build): `validate_many(..., workers=1)` accepts exact ints 1–64 as maxima, not promised concurrency. `requested_workers`, `effective_workers` (maximum active partitions over a call) and `simd_backends` are additive metadata; existing semantic report fields are worker-independent. Python rows remain serial and cannot request native workers. Python exceptions and native panics never cross the FFI unsafely; no blanket swallowing. See [the execution contract](phases/0.3.md#3-additive-api).

## Optional coercion

Strict validation is the default on every input path. Coercion is a separate, explicit operation and does not mutate data or infer a target type from values. The target schema remains canonical; Python annotations are aliases at compile time independent of conversion settings. API names for 0.2 are implemented; later phases are proposals.

### 0.2 basic scalar coercion

- `validate_rows(rows, coerce=True, ...)` checks coercibility and validates converted native scalars, returning the standard report without reconstructing rows. The strict default rejects mismatched types. `coerce_rows(rows, ...)` returns `(report, normalized_rows)` for an exact list of dictionaries; invalid data returns the report and `None`, or the existing structural/producer exception. Never return partial normalized output. An unchanged list and rows are reused by identity; changed rows are created separately with original field order and unchanged values shared. Accept an iterable on the report-only path; materialized output requirements are explicit.
- First-class text input is exact Python `str`, with a 128-character limit before trimming and ASCII surrounding whitespace for numeric/boolean coercion. Integer target: optional sign and ASCII decimal digits, with target width/signedness/ranges enforced. Float target: documented decimal/exponent syntax and correctly rounded binary64 conversion, then finite/range checks and exact Float32 representability where declared. Bool target: `true`/`false` (ASCII case-insensitive), `0`/`1`, or exact integer 0/1. Integral finite float-to-integer and precisely representable fixed-width integer-to-float are explicit supported conversions. Bool never substitutes for integer/float, fractional/lossy numeric conversions reject, arbitrary subclasses/custom conversion callbacks reject, and unsupported formats fail. Correctly rounded binary64 decimal text may underflow to signed zero; preserve its sign and apply target bounds to the rounded value. Nonzero binary64 text results that narrow to zero in Float32 are precision loss; no locale guessing or silent truncation. The [0.2 coercion plan](phases/0.2.md#5-optional-coercion) freezes the grammar, source/target matrix and error codes; build an independent oracle as described below.
- Nullability, missing/extra fields, exact key type and bounds remain enforced. Empty strings or the text `null` are not null by default. The input is untouched and ordinary strings are not normalized implicitly. Use existing deterministic error taxonomy for type/range/nonfinite/precision/null, with checked count and bounded detail for failed conversions.
- Managed budget covers native validation scratch and diagnostics. Explicit converted output (Python rows/scalars, Arrow buffers or serialized bytes), external producer/parser allocations and process RSS are accounted separately. Provide explicit output size/row limits where supported and document any output sizing uncertainty. No input mutation or partially successful normalized result.

### 0.6 flat JSON input

The JSON methods accept exact built-in bytes containing one UTF-8 top-level array of flat records. The strict default distinguishes JSON integer tokens from fraction and exponent tokens. Coercibility checks and normalized output explicitly enable the released scalar conversion matrix. Normalized dictionaries are new and use schema order; no partial output is returned. Duplicate decoded keys are document errors in every object, including ignored values. Missing and unexpected fields follow row diagnostic order. Parser scratch is checked against the managed budget; source bytes, returned Python objects and process RSS remain separate.

### Numeric conversion conformance matrix

Freeze expected target values (including float bits) or stable error codes for every supported parser, including the following mandatory cases. Strict mode rejects mismatched token/value kinds. Raw JSON integer tokens must retain their full decimal integer magnitude until target conversion; decoding them through binary64 first is invalid. JSON fractional/exponent number tokens follow the documented binary64 numeric conversion policy; exact decimal integer text is a distinct source. A caller-decoded Python float carries only its represented binary value.

| Source / target | Expected coercing result |
|---|---|
| Python integer, digit string or raw JSON integer token `9007199254740993` → UInt64 | Exact 9007199254740993 |
| Python integer or raw integer token `9007199254740993` → Float64 | Reject loss of integer precision |
| Python float or raw JSON fractional token `9007199254740993.0` → UInt64 | 9007199254740992, the represented integral binary64 value |
| Digit string `"9007199254740993.0"` → UInt64 | Reject integer text grammar |
| Integer token or digit string `18446744073709551615` → UInt64 | Exact maximum |
| Integer token or digit string `18446744073709551616` → UInt64 | Overflow |
| Integer token or digit string `16777217` → Float32 | Reject loss of integer precision / representability |
| Float text `"0.1"` → Float32 | Reject if rounded binary64 value is not exactly representable in Float32 |
| Float text `"-0.0"` → Float64 | Preserve negative zero |
| Float text `"1e-9999"` → Float64 or Float32 | Correctly rounded binary64 positive zero; negative underflow produces negative zero |
| Float text `"1e-46"` → Float32 | Reject precision loss: parsed binary64 value is nonzero but rounds to Float32 zero |

Float-target decimal strings use correctly rounded float-text parsing per the declared floating grammar; exact integer-to-float rules apply when the input is an integer. Distinguish intentional rounding in text-to-float conversion from lossless numeric conversion. Extend to every integer width/sign, null, overflow, invalid grammar, smallest normal/subnormal values, signed zero and exact Float32 boundaries; test Python numeric and string forms in 0.2 and raw JSON in 0.6 and Arrow text in 0.9. Record source-kind differences explicitly; never assert parity for inputs whose represented values or kinds differ.

### 0.6 native flat JSON

- Accept exact built-in UTF-8 `bytes` containing one top-level array for a flat text, Boolean or numeric record schema, including an empty array. Match decoded external field names exactly. Distinguish a missing required key from explicit null. A valid non-object element contributes one `invalid_row`. Each undeclared key contributes one `extra_field` in source order after declared-field findings. A syntactically valid unpaired surrogate escape in a declared text field contributes `invalid_unicode`.
- The `validate_json` method checks integer tokens for integer targets and fraction or exponent tokens for floating-point targets, preserving full integer magnitude. Cross-kind numeric inputs give `type_mismatch` in strict mode. Use `coerce=True` for explicit coercibility checks. The candidate `coerce_json` method returns canonical Python rows with external keys in schema order after full success.
- Check syntax, duplicate keys and parser limits even inside ignored values. Document errors carry a stable code and byte offset. Report-only validation avoids intermediate Python row trees. In both modes, `max_rows` counts all array elements. At exact capacity, validate the closing delimiter and trailing input. An extra element starter raises `LimitExceededError` before scanning that element. Reserve managed scratch separately from caller bytes and Python output. See the [0.6 API, errors and limits](phases/0.6.md#1-input-and-output).

### 0.8 strict Arrow temporal and decimal validation

The [0.8 support table](phases/0.8.md#2-declarations-and-exact-domains) defines the Arrow and Python domains for dates, times, timestamps, durations, all three interval layouts and all four decimal widths. Check the declared unit, timezone label, precision and scale exactly. Preserve native ticks and signed coefficients even outside the Python host range. Compare calendar intervals by their independent components.

The [rules and failures](phases/0.8.md#3-rule-semantics-and-diagnostics) distinguish metadata mismatch, malformed storage and reachable invalid values. Apply the same logical checks to unencoded leaves under the released struct and list layouts. Keep new leaves strict even on row paths that explicitly convert other fields. Text conversion is a separate 0.9 deliverable.

For a failed interval component rule, `ValidationIssue.component` names the first failing component in physical order. It is `None` for other issues. Keep the interval path and existing summary groups. The [ingestion gates](phases/0.8.md#4-ingestion-and-fixture-handoff) require independent C Array and C Stream coverage. Licanius checks the declared layout and span arithmetic. Producers guarantee sufficient backing storage.

### 0.9 explicit Arrow text conversion

- The [Phase 0.9 plan](phases/0.9.md#2-public-routes-and-support) specifies signatures, layouts, exceptions and exact output domains. Report-only coercibility checks use explicitly declared UTF-8 or Large UTF-8 source representations, supported scalar target rules, borrowed offsets, values and validity data, and checked worker reservations. Strict `validate_many` retains exact physical matching.
- A separate explicit normalization request returns a typed Arrow table within batch and converted-buffer byte limits. Apply the same scalar grammar and failure precedence as report-only checks. Reject invalid tokens without null substitution or partial output. Converted buffers are independent. Shared unmapped buffers require stable backing through the last output view. Account for pinned source allocations, converted output and managed scratch separately. [Ownership and limits](phases/0.9.md#4-ownership-diagnostics-and-limits)
- For Date32, naive or UTC timestamps and supported fixed-scale decimals, use the same locale-independent grammars on explicit Python record, raw JSON and Arrow conversion routes. Strict JSON retains the 0.8.1 schema rejection for temporal and decimal leaves. Explicit JSON conversion admits only the supported subset of these leaves. [Host entry points](phases/0.9.md#python-and-json-entry-points)
- Compare acceptance and normalized values across routes for values in their shared exact input and output domain. Each report-only check uses the exact range and precision of its corresponding normalized output. A sub-microsecond timestamp supported by a nanosecond Arrow target retains its full precision. A Python record or raw JSON route returning `datetime` rejects that value explicitly and returns no partial output.

Phase 0.8 defines strict native and host domains. The [0.9 boundary fixtures](phases/0.9.md#3-exact-rich-text-grammar) specify the expected finding or exact output for the conversion routes.

| Source representation | Target and mode | Boundary behavior |
|---|---|---|
| Native Arrow `Timestamp(ns)` or Decimal256 | Strict validation against the exact schema | Check declared unit or precision and scale, then apply the supported rules over the native domain. |
| Supported Arrow UTF-8 timestamp text | Coercibility or explicit normalization to `Timestamp(ns)` | A representable sub-microsecond value passes both modes. Normalized Arrow output preserves the exact nanoseconds. |
| Supported Python or JSON timestamp string | Coercibility or explicit normalization to Python `datetime` | A whole-microsecond value in range passes. A nonzero sub-microsecond remainder fails explicitly in both modes. |
| Text decimal `12.345` | Exact conversion to a fixed-scale decimal with scale 2 | Reject precision loss. |

### 0.17 Arrow text and binary views

The [0.17 matrix](phases/0.17.md#proposed-declarations-and-scope) covers five Arrow layouts on both bindings. The [order workflow](phases/0.17.md#first-workflow) distinguishes strict validation, an explicit conversion check and typed output. Release qualification is pending.

- Match the declared physical layout recursively under existing structs and lists. A Null array supplies an actual null at every position. A required field counts each reachable null. Float16 rules use the exact finite binary16 domain. FixedSizeBinary includes its byte width in schema identity, even at width zero.
- For BinaryView and Utf8View, check [inline and referenced spans](phases/0.17.md#checked-view-access) directly. Count each logical occurrence of a shared range. A malformed live reference or invalid present UTF-8 aborts a scan even at cap zero. A readable layout mismatch produces metadata findings before scanning.
- Extend [explicit Arrow text conversion](phases/0.17.md#17c--text-conversion-and-output) to Utf8View sources only within the existing flat conversion matrix. Reuse the checked spans, grammar and target rules. The source mapping leaves the portable target unchanged. Charge successful normalization under the released Python table and Node IPC budgets. Discard provisional output on any failure.

## User-facing validation helpers

API names for 0.1 and 0.2 are implemented; later names are proposals.

### Schema explanations and preflight (0.1)

- `schema.check_schema(metadata, max_errors=...)` checks declared structural compatibility against available schema metadata, with bounded ordered mismatch details. It is distinct from row validation and does not certify values, physical buffers or ownership. Accept an explicit available metadata object (e.g. table.schema exposing __arrow_c_schema__); do not pull a batch or consume a one-pass source to get metadata. Return SchemaReport with exact issue_count, bounded immutable issues, valid, truncated and managed bytes; issue ordering and counting are fixed in the [0.1 plan](phases/0.1.md#3-arrow-ingestion-and-metadata-policy). Reject unsupported metadata access explicitly.
- Explain a mismatch using field name, expected canonical physical type, actual physical type, and the original annotation when relevant. For example, a `salary: float` field supplied as Arrow Float32 reports `expected_type="Float64"`, `actual_type="Float32"`, and `annotation_alias="float"`. Suggest the explicit descriptor only if supported and consistent with the schema intent; never alter the declaration or data automatically. Include missing/extra fields, order, duplicates, nullability policy and unexpected storage as applicable. Keep ordinary validation's structural exception contract and use the same underlying comparison logic.
- `schema.estimate_workspace(...)` uses the same checked reservation planner as validation. Report bytes by category, assumptions, and whether the estimate is exact, a conservative bound, or unavailable because metadata/effective scheduling is unknown. Known insufficient-budget errors provide required and supplied bytes. Include requested/effective worker assumptions once parallelism arrives in 0.3. No RSS prediction or hidden data materialization.
- `str(report)` and stable report summary fields show rows examined, exact failure count, retained detail count, truncation, and managed workspace. `report.raise_for_errors()` returns normally for a valid report and raises a documented validation exception with bounded diagnostics for an invalid report. These helpers require no input rescan or retained input values.

### Row and source-name conveniences (0.2)

- `schema.validate_row(row, ...)` validates one record with exact dictionary semantics and returns a report equivalent to validating a one-row batch with the same options (including explicit row coercion when enabled). Enforce the same structural/value semantics, zero-based row numbering, exceptions, and workspace budget; avoid reconstructing the row.
- `Annotated[UInt64, Column("Account ID")]` explicitly maps a declared Python field to an external source name. Validate that exact column/key, preserve schema order and missing/extra policies, and use the source name in diagnostics with the declared name available to identify the model field. Reject duplicate or conflicting mappings during compilation. Mapping does not rename, copy, or reorder input data.

### Breakdown of failures (0.3)

- Phase 0.3 `summarize=True` provides an immutable `failure_summary` of exact counts grouped by declared field index and stable primary code on Arrow, strict rows and opt-in coercion/output. Non-field shape errors and unknown keys group by code under `None`, not dynamic names. Disabled mode returns `None`, enabled valid mode an empty tuple. Counts reconcile with `error_count` for every detail cap (including zero). Use bounded schema/rule-sized counters, checked worker reduction, deterministic field/code order, and explicit workspace reservation. No input values or per-failure allocation. Row indices in retained error details remain zero-based and sampled; a truncated report cannot identify all invalid rows. Complete row partitioning is not part of this phase. See [the summary contract](phases/0.3.md#4-exact-summaries-and-bounded-sample-semantics).

### Engine and Python adapters (0.12)

Use `ScalarSchema::field` for the compiled fixed-width scalar check in Rust. It applies representation checks, numeric constraints and membership in that order. Numeric conversion rejects targets outside its supported types.

The Rust interval checker accepts three slots in physical component order. Require zero in unused slots for YearMonth and DayTime. Reject nonzero padding as out of range before evaluating interval constraints.

Render ASCII identifiers in dotted paths and quote other field names in brackets. Use this grammar when clipping and rendering paths in both Rust and Python so saved reports are independent of adapter imports and Unicode database versions.

The [architecture plan](ADAPTERS.md) defines one internal schema description, a format-independent Rust engine and typed accessors for records, Arrow and JSON. Keep strict defaults and explicit normalization. Test the same bounded validation report on equivalent inputs within each shared domain. Adapter execution metadata may differ.

Use [capability inspection](ADAPTERS.md#typed-adapters-and-capability-checks) to check an operation without reading the source. Reuse its preparation rules at execution. A valid but unsupported combination returns the same bounded reason before reading input. Invalid declarations, missing dependencies and operational failures remain exceptions. A successful check alone never certifies the input.

An embedded NUL in an external field name is valid for Python records and JSON. Arrow C schemas use NUL-terminated names, so Arrow preparation rejects such a declared name with `arrow_field_name` before requesting an export. For visible PyArrow schemas, check the UTF-8 bytes borrowed from a C Data metadata capsule and compare names in PyArrow. For extension layouts, compare fields with their storage and metadata removed from the name probe so no extension deserializer runs. Raise `UnsupportedInputError` for malformed names, names that change on export, and extension markers at the record root, including before projection. Compare full source spellings and duplicates when rebinding columns, and pass bounded diagnostic spellings into Python. PyArrow can allocate native metadata during the probe. A capsule-only producer supplies names under the C Data contract.

### Reader-first Python API (0.13)

The base installation exposes [immutable reader settings](READERS.md#reader-settings) through `BaseSettings` and `settings_check`. Adapter settings extend this shared foundation. Strict keyword construction and `dataclasses.replace()` check inherited scalar and optional fields, `Annotated` constraints and cross-field rules once. Snapshot built-in mappings such as `formats` before reuse. General configuration and dictionary APIs belong to the [application settings proposal](phases/application-settings.md).

The reader modules expose `lc.records.read_one()`, `lc.records.read()`, `lc.json.read()` and `lc.arrow.read()`. The factories construct a reader without consuming its source. The modules also expose the corresponding reader, settings and model classes.

The [reader design](READERS.md) defines the breaking surface selected for 0.13. Pass a model class or immutable compiled snapshot to `reader.validate` for a report or `reader.normalize` for a report and atomic projected output. Both use strict checking unless the caller sets `coerce=True`. Keep source and model immutable. Every reader must implement strict validation of base models, including row and item predicates. [Ordered dataset rules](phases/0.13.md#p02--ordered-rule-and-summary-boundaries) run on strict Arrow and return an unsupported result on records and JSON until a [follow-up phase](phases/record-dataset-rules.md). Enforce adapter-specific declarations in their own model families. For 0.13 the [projection policy](READERS.md#inheritance-and-projection) refines earlier extra-field rules. Reject extras by default, honor explicit ignore and exclusion policies, and keep structural checks even for discarded input.

The 0.13 plan replaces `Column` with [shared aliases](READERS.md#aliases-across-readers). An aliased field accepts only its declared spellings, as `Column` did. Accept the Python name as well only when the field sets [`allow_name=True`](READERS.md#external-only-fields). Bind rules by Python name. `normalize()` defaults to [`names="python"`](READERS.md#output-names-and-round-trips). Use `names="alias"` for primary aliases where present, which round-trips through the same model. Apply one [naming mode recursively](READERS.md#nested-output-names), including decoded fields.

For [embedded JSON in Python records](READERS.md#normalized-embedded-values), `normalize()` returns the same logical structure from native and explicitly decoded fields. Original payloads remain in caller-owned input. Keep native nested Arrow validation and projection. Reject a requested embedded JSON binding on Arrow as unsupported before automatic acquisition. Additional combinations, standalone formats, custom decoders, builders and new adapter constraints have [separate proposals](../ROADMAP.md#reader-api-follow-ups).

The [`project=` class keyword](READERS.md#inheritance-and-projection) accepts a mapping from inherited Python field names to `extend()` or `exclude()` operations. Snapshot that mapping when the class is created. Resolve it with the same field positions, MRO, alias reservations and exclusion policies as a class-body assignment. Reject conflicting declarations in one class and invalid projections before source acquisition.

Use [unified reports](READERS.md#unified-validation-reports) for validation, normalization and explicit Arrow metadata checks. In 0.13 a readable schema mismatch returns an invalid report with zero examined rows and an exact mismatch count. This replaces the earlier automatic structural exception for model mismatches. Unreadable input or a producer violating its declared stream schema still raises.

Prepare before automatic acquisition. A valid request outside the supported operation matrix returns `status="unsupported"`, `valid=False`, zero rows, no count, no details, a bounded reason and no output. Invalid declarations, malformed sources, missing dependencies, exhausted readers and operational failures raise. A completed scan returns an exact count and deterministic bounded details. No skipped rules. See [13A–13E](../ROADMAP.md#0130--reader-first-python-api) for evidence.

The [0.13 implementation baseline](phases/0.13.md#implementation-decisions) takes precedence over earlier phase examples for this release. Apply the [operation matrix](READERS.md#operation-support) and [canonical mappings](READERS.md#canonical-layouts-and-adapter-boundaries). Keep `summarize=False`. Records and Arrow keep their exact opt-in summaries. In 0.13 both JSON and embedded decoders return unsupported for `summarize=True`. The [0.16 plan](phases/0.16.md#alias-conflicts-and-json-summaries) adds opt-in JSON reader summaries. [Embedded summaries](phases/exact-summaries.md) remain unscheduled.

Use [protocol 2](READERS.md#native-adapter-results) and the [permitted outcomes](READERS.md#permitted-report-outcomes). Report metadata findings with stage `"metadata"` and issue scope `"schema"`. Preserve a completed zero-row scan as stage `"data"`. Only a capability rejection has no stage or count. Operation, status, stage, scope and code use the [five shared string enums](READERS.md#report-enums).

Enforce the [normalization budgets](READERS.md#default-budgets-and-output-accounting) with checked arithmetic. Defaults are 256 MiB of accounted output, 1,000,000 record or JSON rows and 65,536 Arrow batches as applicable. Keep the independent 64 MiB managed workspace default and 100 retained details. An explicit reader input ceiling applies to both methods. Validation keeps unbounded input when that ceiling is omitted. Normalization alone enforces the output ceiling.

### Portable contracts (0.14)

[ADR-051](DECISIONS.md#adr-051--2026-12-21--portable-contract-format-and-runtime-compiler) specifies a [versioned JSON representation](phases/0.14.md#portable-artifact-version-1), [declaration matrix](phases/0.14.md#support-matrix) and [failure behavior](phases/0.14.md#limits-and-failure-behavior) for the requirements below. [Public contract API](guide/CONTRACTS.md)

The [14E packaging contract](phases/0.14.md#14e--dotted-distributions-and-standalone-imports) makes the same compiled declarations and public types available through standalone dotted imports and the facade. The [phase plan](phases/0.14.md) separates artifact support, scalar descriptors and the [columns reader](phases/columns-reader.md). The columns reader requires every active field, even if nullable. Resolve [name conflicts](phases/columns-reader.md#alias-acceptance-cases) once per active field in model order. A forbidden Python spelling takes precedence over duplicates and missing names. Schema name failures stop the pass before any cell is checked. Use the shared Python and primary-alias output modes. Charge [normalization output](phases/columns-reader.md#output-budget-acceptance-cases) by the actual container shape and compare records and columns with sufficient budgets for each.

- A versioned artifact round-trips the supported declarative schema into the same internal description as the 0.13 class compiler. Encode rule literals losslessly, including integers beyond the JavaScript safe integer range and decimal precision and scale. Preserve the compiled model name, effective field order, field identities and all input and output names defined by 0.13, extra and exclusion policies, supported format declarations, nullability, nested paths, exact Arrow layout and supported rule options. Reject unknown versions, types and rules during loading. A records-only install can load a recognized Arrow declaration. Check adapter capability at operation preparation. Loading executes no user code.
- Export and load both enforce the documented compiler ceilings on expanded declarations. The library loader also enforces documented artifact byte and nesting-depth limits. Check managed workspace reservations for parsing and compilation before allocating scratch, and account for input bytes and the retained compiled schema separately. Reject limit and budget failures explicitly without returning a partial compiled schema.
- The runtime compiler accepts ordered scalar field descriptors with explicit physical types, source names, nullability and supported constraints. It builds the same immutable validation plan as equivalent class declarations and artifact loads and supplies the display name `RuntimeSchema`. Like the artifact loader, it checks compile-time workspace reservations before allocating managed scratch, accounts for the retained plan separately, and returns no partial plan on an insufficient budget. Reject invalid, unsupported, ambiguous or oversized descriptors before reading validation input.
- A reader must preserve validation semantics for every artifact version it declares supported. An incompatible format or rule-semantics change requires a new artifact version. When a reader drops support for an older version, report the unsupported version and document the explicit migration path. Phase 0.15 loads the original 0.14 shared-model artifact directly in both bindings.
- **Shared model acceptance example (0.15).** Author one Python order model with a `UInt64` order ID constrained by `Eq(9007199254740993)` (`2**53 + 1`), a nullable field, and a list of structs with a positive quantity constraint. Export the contract using the installed 0.14 release. In 0.15, the Python example loads that artifact and validates Arrow batches from a PyArrow IPC reader. The plain JavaScript example loads the identical artifact bytes and validates the same Arrow IPC fixtures through the Node binding. Include an all-valid dataset and a failing dataset with multiple batches and a nested quantity failure. Verify that `9007199254740993` passes and the adjacent IDs `9007199254740992` and `9007199254740994` both fail. Require the same schema acceptance, exact counts, and ordered diagnostic coordinates and codes at the same cap. The JavaScript example uses the exported artifact, input data and installed npm package.

### Node.js Arrow ingestion (0.15)

Use [immutable `lc` builders](phases/0.15.md#authoring-models-in-node) to compose reusable fields, lists and objects in JavaScript and TypeScript. Snapshot field mappings in JavaScript property order without evaluating accessors. Snapshot membership and binary literals when building rules. Each refinement preserves its source schema. Require exact physical widths, BigInt for 64-bit integer literals and explicit nullability for required fields and list items. TypeScript `lc.Infer` describes the logical row using declared names. A root object caches a successful default compilation for direct validation. Compiling with options builds an independent plan and enforces the requested limits even when a default plan exists. Use the same version 1 compiler, resource checks and report semantics as a loaded contract.

The [0.15 Node plan](phases/0.15.md) defines the synchronous contract loader and strict validation routes. A compiled version 1 contract validates an uncompressed Arrow IPC stream or a supported CPU Arrow JS table. The table route performs checked IPC serialization. The native call snapshots IPC input and releases per-call storage on return or failure. Document producer versions, allocations and buffer lifetimes for both routes.

Match the published Python strict Arrow rules, metadata checks, logical nulls and deterministic diagnostic order. Exact counts and row coordinates use BigInt in JavaScript. A readable model schema mismatch returns metadata findings. Malformed input and exceeded limits raise. Run the unchanged published 14B fixture through both installed bindings. Require verified IPC coverage of all previously shipped layouts, including exact temporal or decimal parameters for layouts outside the Arrow JS table matrix.

The Node package also validates plain JavaScript records and raw UTF-8 arrays of JSON records. Use `validateRecord`, `validateRecords` and `validateJson` on an object builder or compiled plan. Records use exact JavaScript types including BigInt for 64-bit integers. Records check descriptors by default. With [trusted access](phases/0.15.md#trusted-record-access), the caller guarantees stable plain data throughout nested objects and lists and permits direct property reads. Value types and diagnostic ordering remain strict. JSON validates numeric tokens before precision can be lost to a JavaScript Number. Both return bounded, ordered reports. See the [phase plan](phases/0.15.md#javascript-records-and-json) for options and unsupported declarations.

### Cross-binding behavior from 0.16

Use the [Node reference](NODE_API.md) and [Python reference](API.md) for the 0.16 interfaces. Both runtimes exchange v1 artifacts, validate columns, support explicit conversion and withhold normalized output on failure. Standalone JSON supports grouped counts. Embedded JSON summaries remain unsupported. See [migration guidance](guide/MIGRATIONS.md#upgrade-to-016) for the change to unexpected keys.

The [parity plan](phases/node-parity.md) assigns future capabilities to releases. For operations supported on both bindings or due in the current phase, require the same logical decisions, ordered findings, counts and requested outputs across Python and Node.js on equivalent declarations and inputs. Retain the [0.15 outcomes](phases/node-parity.md#015-capability-matrix) as baseline controls and require full portable parity in 0.16. Use [ordered declarations](phases/node-parity.md#field-order) for keys whose JavaScript enumeration order differs from schema order. Compare [canonical artifacts and authored schemas](phases/node-parity.md#contract-comparisons) separately. Match [numeric values](phases/node-parity.md#numeric-inputs) by declared type and host representation. Preserve JSON token distinctions. Resolve capabilities before acquiring the source. Reject unsupported operations explicitly without dropping constraints or invoking implicit conversion.

Keep conversion opt-in and normalization atomic. Strict validation must preserve source ownership. Report managed reservations, transport copies and retained output separately for each binding. Match logical values and preserve exact type parameters even where native representations differ. A forward-only accepted-record stream can emit bytes before a late failure and must never present an incomplete report as final.

## Row validation and later explicit extensions

Implemented Python rows (0.2): strict mode accepts only exact dict/int/float/bool values for declared types, no subclass or bool/int substitution; exact Float32 representation; missing/extra distinguish shape from value errors. Stream/iterator is consumed, keep no retained row copies in report-only mode. Explicit opt-in coercion is defined above. The [0.2 row-shape contract](phases/0.2.md#4-row-shape-diagnostics-and-limits) fixes primary error codes, missing/extra/malformed counts and ordering. Nested validation (0.7) and typed cross-field rules (0.10) use defined failure scopes, exact counts and stable ordering.

### Typed row predicates (0.10)

- The compiler resolves external-name path segments against one declared row or item scope. Operands use the same canonical scalar descriptor. The supported operators, scope boundaries, route matrix and compiler limits are in the [Phase 0.10 plan](phases/0.10.md#2-declarations-and-compilation).
- Strict calls compare validated representations. Explicit conversion calls compare canonical values after successful conversion. A nullable null can yield an unknown result, handled by the declaration's null policy after composition. An unavailable operand after a shape, representation or conversion failure suppresses the predicate. Ordinary leaf constraints still apply independently. [Evaluation and null policy](phases/0.10.md#3-evaluation-and-report-order)
- Failed row predicates use an empty path and precede that row's field findings. Predicate details retain the declared rule ID. Summaries use the inherited field and code grouping. Preserve exact counts and the same prefix at each cap. [Supported routes and workspace](phases/0.10.md#4-supported-routes-and-workspace)

### List-item predicate findings (0.10)

- Count one finding per failed declared predicate per logical item. Report it at the item's typed path, such as `products[0]`. Within each item, order predicate findings by declaration before descendant findings. Keep the existing row, field and list-index traversal order. An independent leaf-rule failure counts separately.
- In row zero, let two products fail `shipped <= ordered`, with only the first product also failing its `price` lower bound. The exact count is three at every cap. The full order is the predicate at `products[0]`, the leaf finding at `products[0].price`, then the predicate at `products[1]`. At cap zero retain no findings. At cap one retain the first predicate. At cap two retain the first predicate and the price finding.

### Ordered dataset checks (0.11)

- The [ordered dataset guide](guide/DATASETS.md) describes immutable dataset rules on compiled schemas for strict CPU Arrow validation. The producer supplies the logical sequence, and state carries across batch boundaries. A nullable null or an unavailable value breaks adjacency. A mismatched step is counted at the later global row using exact integer arithmetic. The signed minimum following the signed maximum fails a `+1` step, as does zero following the unsigned maximum.
- Group checks use verified lexicographic key order, exact row counts and sums, and inclusive bounds. Attribute a completed group's bounds finding to its last row. A key inversion produces one order finding per affected rule. An unavailable key keeps its ordinary findings. Both disable that tuple before evaluating the row's sums, discard the open group and preserve earlier findings. Inherited findings precede row-local dataset findings and closing-group findings on the same row. [Evaluation and diagnostics](phases/0.11.md#3-ordered-evaluation-and-diagnostics)

## 0.4 encoded Arrow and large reports

`Dictionary(index_type)` and `RunEndEncoded(run_end_type)` declare exact Arrow storage on existing scalar fields through `Annotated`. Python record methods use the logical scalar rules for those fields. Actual nulls, including null keys, referenced null dictionary values and null runs, follow the Licanius field declaration independently of Arrow nullable metadata. Both Arrow ingestion paths check encoded structure before any import step that assumes it. Malformed encoded batches fail with `UnsupportedInputError` at any cap. Metadata checks reject extensions on encoded children even when their physical storage matches. Reports retain exact logical counts and the global row-major prefix across batches and workers. Large-cap reservations use one native sample buffer for the call. See the [0.4 implementation plan](phases/0.4.md) for supported widths, slice rules, accounting and acceptance gates.

## 0.5 strings, binary and scalar constraints

Version 0.5.0 adds flat `Utf8`, `LargeUtf8`, `Binary` and `LargeBinary` with borrowed Arrow buffers. Python records use exact `str` or `bytes` for either offset width. A Python surrogate reports `invalid_unicode`. A malformed Arrow layout or invalid present UTF-8 raises `UnsupportedInputError`. Existing fixed-width coercion is explicit and membership checks the resulting canonical value. The [0.5 phase plan](phases/0.5.md) specifies grammar, precedence, limits and acceptance gates.

## 0.2 streaming limits

- A full-input report requires observing end of input. Without a limit, the caller is responsible for supplying a terminating reader or iterable. The engine cannot determine in advance whether a generic source is infinite.
- Optional `max_batches` limits the number of Arrow batches validated, including empty batches. Optional `max_rows` limits the number of Python iterable rows validated. Each accepts `None` (no limit) or a nonnegative integer; invalid options are rejected before consumption. The limits are separate from the managed memory budget and error-detail cap. A C Array is one batch, including an empty array; an exact Python list may preflight excess by length.
- For a generic iterator/stream, when the limit is reached, make at most one additional pull to distinguish exact-limit exhaustion from excess input. If that pull observes end of input, return the complete report. If it returns an additional item, do not validate it; release any acquired Arrow batch exactly once and raise a distinct limit-exceeded exception (`LimitExceededError`). This applies even to an extra empty batch and to a zero limit. No partial validation report is returned as success. Document that the probe may consume one extra item.
- A producer error during that probe remains a producer error. Follow the source's ownership and cleanup policy when exiting; never drain the remaining input to enforce the limit. Limits bound validated items and pull counts, not wall-clock time; an individual producer pull may block.

<a id="planned-csv-and-ndjson-row-limits"></a>
### CSV and planned NDJSON row limits

For [CSV](phases/csv-reader.md) and [NDJSON](phases/ndjson-reader.md), apply the one-extra-item rule to **logical records**. A byte chunk can contain part of a record, several records or no bytes. Use the [byte-stream limit checks](READERS.md#row-limits-on-byte-streams) for both bindings. Count every examined data record, including rejected records, before filtering. A CSV header never consumes a data row.

## Non-goals

Implicit parsing or conversion, automatic repair/filtering, per-row model materialization, unrestricted file/format parsing, framework-level quality monitoring, storage/query engine, global process RAM limit, accepting arbitrary native pointers, guaranteeing perfect behavior from nonconforming native libraries.
