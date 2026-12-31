# Portable contract version 1 catalog

Version 1 uses the JSON envelope documented in the [0.14 phase plan](0.14.md#portable-artifact-version-1).
Object keys are ordered by Unicode code point on export. Use compact JSON with
no trailing newline. Escape quotation marks, backslashes and control characters
with JSON escaping. Emit Unicode scalar values directly as UTF-8. The loader
accepts insignificant whitespace and escapes that decode to the same strings.
The parser rejects duplicate decoded member names and malformed Unicode.

## Fields and types

The envelope requires `format`, `version`, `family`, `model_name`, `root`,
`predicates` and `dataset_rules`. The known family names are `base`,
`records`, `columns`, `json` and `arrow`. Fields and declarations keep
their array order. Optional members below may be omitted.

| Object | Required members after `kind` | Optional members |
|---|---|---|
| `extension` (0.20) | `name`, `parameters` and `storage` containing `type` and `rules` | None |
| `struct` | `extra`, `fields`, `excluded` | Nested structures may carry `family` or `typed_dict` |
| `list` | `item`, containing a type, nullability and rules | None |
| `largelist`, `listview`, `largelistview` (0.18) | `item` as for List | None |
| `fixedsizelist` (0.18) | `item`, `list_size` as a tagged `i64` in 0…2147483647 | None |
| `map` (0.18) | `key` and `value` as List items, Boolean `keys_sorted` and `unique_keys` | None |
| `denseunion`, `sparseunion` (0.18) | Ordered `variants` with 1–128 elements, each containing a unique `type_id` as a tagged `i64` in 0…127, a unique nonempty `name` and an `item` | None |
| `int8`, `int16`, `int32`, `int64`, `uint8`, `uint16`, `uint32`, `uint64`, `float32`, `float64`, `bool`, `utf8`, `binary`, `largeutf8`, `largebinary`, `date32`, `date64` | None | Compatible `annotation` label |
| `null`, `float16`, `binaryview`, `utf8view` (0.17) | None | None |
| `fixedsizebinary` (0.17) | `byte_width` as a tagged `i64` from 0 to 2147483647 inclusive | None |
| `yearmonthinterval`, `daytimeinterval`, `monthdaynanointerval` | None | None |
| `time32`, `time64`, `duration` | `unit` | None |
| `timestamp` | `unit`, `timezone` | None |
| `decimal32`, `decimal64`, `decimal128`, `decimal256` | `precision`, `scale` | None |

Each field gives `name`, `alias`, `accept`, `allow_name`, `nullable`,
`type` and `rules`. An explicit field decoder contributes `format` with
`"json"` or null. A specialized declaration may include `family`.
An excluded field also gives its original zero-based `position` and its
`if_present` policy, which is `"ignore"`, `"forbid"` or null to use
the struct's extra policy.

The five [0.17 declarations](0.17.md#proposed-declarations-and-scope) require the Arrow family. A 0.16 reader rejects these tags when loading the contract. Selecting a text view as a conversion source leaves the exported target contract unchanged.

The [seven canonical Arrow extensions](0.20.md#declarations-and-exchange) require the Arrow family. Keep field nullability, logical rules and outer encodings on the containing field or item. Only Opaque permits an encoding directly inside `storage.rules`. Store tensor dimensions as tagged `i64` values. Omit identity permutations and all-null uniform shapes. On generated variable tensor and timestamp storage fields, infer `family` from the field type and its encoding. For example, export `"family":"arrow"` on `shape` and on encoded `offset_minutes`. Omit redundant family labels on a plain `offset_minutes`. Reject incompatible declarations. See the [canonical Frame example](0.20.md#canonical-frame-contract).

## Literal objects

For the [0.18 declarations](0.18.md#declarations-and-exchange), the map key and each immediate variant item require `nullable: false`. Only ordinary `struct` and `list` fields accept `format: "json"`. A direct Null key is invalid. A selected null value follows the enclosing union's nullability. Runtime visit limits stay outside the artifact.

Tagged values are JSON objects containing `kind` and the members below.

| Kind | Members and representation |
|---|---|
| `i64`, `u64`, `integer` | `value` as a canonical decimal string for signed 64-bit, unsigned 64-bit or the compiler's wider exact integer envelope |
| `f16` (0.17) | `value` as four lowercase hexadecimal digits of finite binary16 bits in network order. Negative zero is `8000`. |
| `f32`, `f64` | `value` as eight or sixteen lowercase hexadecimal digits of finite IEEE bits in network order |
| `binary` | `value` as lowercase hexadecimal byte pairs |
| `ticks`, `coefficient` | `value` as a tagged exact integer |
| `year_month_interval` | `months` as a tagged exact integer |
| `day_time_interval` | `days`, `milliseconds` as tagged exact integers |
| `month_day_nano_interval` | `months`, `days`, `nanoseconds` as tagged exact integers |
| `physical_type` | `name` as a physical type tag, subject to the storage marker's integer width restrictions |

Strings, flags and null use the corresponding JSON literal. Ordered collections
use JSON arrays. The metadata charge counts decoded string values and decoded
binary payload bytes. JSON member names and whitespace consume artifact
bytes and parser scratch.

## Rules

| Rule tags | Members after `kind` |
|---|---|
| `gt`, `ge`, `lt`, `le`, `eq`, `ne`, `min`, `max`, `multiple_of`, `min_length`, `max_length`, `exact_length`, `min_byte_length`, `max_byte_length`, `exact_byte_length`, `starts_with`, `ends_with`, `contains` | `value` |
| `range` | `lower`, `upper` |
| `pattern` | `expr`, `mode` |
| `one_of` | `values` |
| `component` | `name`, `rule` |
| `dictionary` | `index_type` |
| `run_end` | `run_end_type` |
| `encoding_chain` (0.19) | `layers`, an outermost-first array of 2–32 single `dictionary` or `run_end` rules |
| `not_blank`, `email`, `url`, `uuid` | None |

In the [0.19 bindings](0.19.md#declarations-and-exchange), attach one storage rule per Arrow field or item. Layers retain their tagged integer widths. Nested chains and multiple markers at the same location are invalid. Each layer counts toward the [33-level physical depth limit](../guide/ARROW.md#encoding-depth). At most 30 layers fit on a top-level scalar. Upgrade consumers to 0.19 before using new placements or chains. [Migration notes](../guide/MIGRATIONS.md#upgrade-to-019)

Row and item predicates use `row` and `item` tags. Both have `rule_id`,
`expression` and `on_null`. An item predicate also carries `scope`.
A `field` reference has `path` as an array of field names.
A `compare` expression gives `left`, `op` and `right`. The `all` and
`any` tags give an `expressions` array and `not` carries one `expression`.

Dataset rules carry `rule_id`. `monotonic` adds `field`, `strict` and
`on_null`. `sequence_step` adds `field`, `step` and `on_null`.
`group_count` adds `by`, `lower` and `upper`. `group_sum` adds `field`,
`by`, `lower`, `upper` and `on_null`. Use null for an absent bound.
The shared compiler checks rule compatibility, operand domains, references
and capabilities.
