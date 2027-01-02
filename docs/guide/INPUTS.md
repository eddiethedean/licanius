# Choose a validation route

For Node.js, [choose a validation method](../NODE_API.md#validation-methods) or [filter CSV](NODE.md#csv). The table below covers Python readers.

Licanius checks flat and nested batches against a compiled schema. Reports give exact issue counts and a bounded sample. The schema describes the input fields. Your application decides how to read, prepare, accept, or quarantine the data.

| What you have | What to call | What you get |
|---|---|---|
| A CPU Arrow table, record batch, or finite stream | `lc.arrow.read(source).validate` | A report across batches. Match physical types and declared column order. The model controls accepted names and whether to ignore extra columns. |
| Ordered CPU Arrow rows in one or more batches | Compile [dataset rules](DATASETS.md) and call `lc.arrow.read(source).validate` once | Adjacent comparisons and exact counts or sums for contiguous groups. |
| Flat CPU Arrow data with selected UTF-8, Large UTF-8 or UTF-8 view columns to convert | `lc.arrow.read(source, text_sources=...).validate(Model, coerce=True)` or `lc.arrow.read(source, text_sources=...).normalize(Model, coerce=True)` | A coercibility report or a report and a bounded typed PyArrow table. Key the source layout by Python field name. |
| Python dictionaries | `lc.records.read_one(row).validate` or `lc.records.read(rows).validate` | A report from one dictionary or a finite iterable. Key order is immaterial. |
| One Python dict of equal-length lists or tuples | `lc.columns.read(data).validate` | A report with schema findings for name mismatches or row positions for cell findings. Normalize to a fresh dict of lists. |
| One UTF-8 JSON array as exact `bytes` | `lc.json.read(data).validate` | A report across element positions, or a document exception for bad framing or syntax. |
| Python dictionaries or JSON that need scalar conversion | `lc.records.read(rows).validate(Model, coerce=True)` or `lc.json.read(data).validate(Model, coerce=True)` | Report on coercibility. Use `lc.records.read(rows).normalize` or `lc.json.read(data).normalize` when you need normalized rows. |
| UTF-8 CSV path, bytes, byte chunks or open binary handle | [`lc.csv.read(source)`](CSV_RECORDS.md) or [`lc.csv.read_file(handle)`](CSV_RECORDS.md#stream-typed-orders) | Validate, normalize, [route records](CSV_RECORDS.md#route-accepted-and-rejected-orders), batch typed rows or forward accepted or rejected bytes. Enable conversion for numeric columns. |
| Parquet files | [Parquet tutorial](PARQUET.md) | Read through the producer, then validate the Arrow reader. |

Use the [exact representation table](../phases/0.8.md#2-declarations-and-exact-domains) for declared units, ranges, timezone labels, precision, and scale. Explicit coercion also accepts text for Date32, naive or UTC timestamps, and supported fixed-scale decimals. Python records and JSON support conversion at nested leaves. [Coercion support matrix](../phases/0.9.md#2-public-routes-and-support)

## Supported inputs and types

CSV starts with text and optional explicit nulls. Use the [CSV type and conversion table](CSV_RECORDS.md#types-and-conversion) for both bindings. The table below describes sources that already distinguish types.

| Schema or source shape | Arrow | Strict Python records | Strict JSON |
|---|---|---|---|
| `Int8`–`Int64` and `UInt8`–`UInt64` | Matching signed/unsigned width | Exact built-in `int` in range | Integer token in range |
| `Float32`, `Float64` | Matching floating-point width, finite values | Exact built-in finite `float`. Float32 must narrow losslessly. | Fraction or exponent token, parsed as finite binary64. Float32 must narrow losslessly. |
| `bool`, `Bool` | Bit-packed Boolean | Exact built-in `bool` | `true` or `false` |
| `str`, `Utf8`, `lc.arrow.LargeUtf8` | Flat UTF-8 with matching 32- or 64-bit offsets | Exact built-in `str` with Unicode scalar values | JSON string |
| `bytes`, `Binary`, `lc.arrow.LargeBinary` | Flat binary with matching 32- or 64-bit offsets | Exact built-in `bytes` | Null if nullable. Otherwise no matching token |
| Dates, times, timestamps, and durations | Match the date width, time width, unit, and timestamp label as declared. | Exact `datetime.date`, `time`, `datetime`, or `timedelta` representable in the declared type | Null if nullable. Otherwise no matching token |
| YearMonth, DayTime, and MonthDayNano intervals | Match the interval kind. | Exact Licanius interval value with matching components | Null if nullable. Otherwise no matching token |
| `lc.Decimal` and `lc.arrow.Decimal32`–`Decimal256` | Match the declared width, precision, and scale. | Exact finite `decimal.Decimal` with the declared exponent and a fitting coefficient | Null if nullable. Otherwise no matching token |
| Single dictionary or run-end layer on integers, Float32, Float64 and Booleans | Flat column with the declared encoding and integer key or run-end width | Logical scalar values only when the entire schema is flat | Unsupported schema |
| Nullable scalar | Null slot permitted | Key must be present, with `None` allowed | Key must be present, with `null` allowed |
| Fixed-shape nested records and homogeneous lists | `Struct` and standard 32-bit-offset `List` with supported leaves | Exact built-in dictionaries and lists with supported leaves | Objects and arrays with text, Boolean, or numeric leaves |
| Schema with nonempty `dataset_rules` | Strict Arrow `validate`, plus `normalize` for supported output layouts. Rule operands must be unencoded top-level scalars. | Unsupported schema | Unsupported schema |
| `lc.arrow.Null` | Null layout. Every reachable slot follows the field's null policy. | Unsupported schema | Unsupported schema |
| `lc.arrow.Float16` | Finite binary16 | Unsupported schema | Unsupported schema |
| `Annotated[bytes, lc.arrow.FixedSizeBinary(n)]` | Exact byte width, including zero | Unsupported schema | Unsupported schema |
| `lc.arrow.BinaryView`, `lc.arrow.Utf8View` | Matching binary or UTF-8 view | Unsupported schema | Unsupported schema |
| [LargeList, FixedSizeList, ListView, LargeListView, Map, SparseUnion, DenseUnion](ARROW.md#collections-and-unions) | Strict validation and schema checks only | Unsupported schema | Unsupported schema |
| [Dictionary or run-end storage on text, binary, exact types, containers or items, and chains](ARROW.md#composed-storage) | Strict validation and schema checks with matching layers and widths | Unsupported schema | Unsupported schema |
| [Uuid, Bool8, Json, Opaque, FixedShapeTensor, VariableShapeTensor and TimestampWithOffset](ARROW.md#canonical-extensions) (0.20) | Strict CPU Arrow schema checks and validation only. Keep the extension marker on the declared field or item. | Unsupported schema | Unsupported schema |
| Unknown extensions, Variant, GPU or device-only producers | Unsupported | Use a supported scalar representation | Use a supported scalar representation |

Python records and columns [check support](../API.md#check_support) for the whole model. For example, `n: Annotated[lc.Int32, lc.arrow.Dictionary(lc.Int8)]` can appear alongside `sku: str` on both routes. Adding `items: list[str]` makes the model unsupported on both, even though the list itself is unencoded. The same restriction applies if `n` uses `lc.arrow.RunEndEncoded(lc.Int16)`.

The [five scalar and byte layouts](ARROW.md#text-and-binary-columns) support strict validation, including inside structs and standard lists. They cannot be normalized as output fields. For typed output from a UTF-8 view, declare a supported target and [select the source explicitly](ARROW.md#explicit-arrow-text-conversion).

Arrow-specific declarations need a model derived from `lc.arrow.Model`. Install the Arrow adapter to read Arrow inputs. The base installation can validate compatible logical values in Python records. [Direct adapter installation](INSTALL.md#use-a-direct-arrow-producer) works without PyArrow for compatible validation sources. Arrow field names are case-sensitive and follow declaration order. For readable metadata, `check_schema` can explain incompatible source types. Python records require exact built-in dictionaries with exact string keys. JSON requires one array of records. NDJSON, a single object, and file handles require input preparation. Every route reports violations of declared rules. [Declare constraints](SCHEMAS.md) · [Arrow input and ownership](ARROW.md#input-and-ownership) · [JSON diagnostics](JSON_DIAGNOSTICS.md)

Python columns use the same cell representations as strict Python records. Names are checked before cells. Column lengths must match, including for ignored columns. [Column input, diagnostics and output](COLUMNS.md)

## Decide whether it fits

Start with a representative fixture that includes nulls, invalid values, uncommon layouts, and the failure rate you expect. Check the accepted representations and compare the report to your expected counts. Prepare unsupported conversions, sorting and unordered grouping in your application. Licanius checks the row order supplied by the producer.

For throughput evaluation, match the inputs and reporting work on both paths. For deployment, account for the input, producers, and any materialized output alongside the validation reservation. [Choose benchmark evidence](../BENCHMARKS.md#choose-a-comparison) · [Production use](PRODUCTION.md) · [Compatibility policy](COMPATIBILITY.md)
