# Choose a validation route

Licanius checks flat and nested batches against a compiled schema. Reports give exact issue counts and a bounded sample. The schema describes the input fields. Your application decides how to read, prepare, accept, or quarantine the data.

| What you have | What to call | What you get |
|---|---|---|
| A CPU Arrow table, record batch, or finite stream | `validate_many` | A report across batches. Physical types, names, and column order must match. |
| Python dictionaries | `validate_row` or `validate_rows` | A report from one dictionary or a finite iterable. Key order is immaterial. |
| One UTF-8 JSON array as exact `bytes` | `validate_json` | A report across element positions, or a document exception for bad framing or syntax. |
| Python dictionaries or JSON that need scalar conversion | `validate_rows(..., coerce=True)` or `validate_json(..., coerce=True)` | Report on coercibility. Use `coerce_rows` or `coerce_json` when you need normalized rows. |
| CSV or Parquet files | [CSV tutorial](CSV_RECORDS.md) or [Parquet tutorial](PARQUET.md) | Read through the producer, then validate dictionaries or an Arrow reader. |

The 0.8 candidate adds strict temporal, calendar interval, and decimal leaves for CPU Arrow and Python records. See the [candidate route and representation matrix](../phases/0.8.md#2-declarations-and-exact-domains).

## Supported inputs and types

| Schema or source shape | Arrow | Strict Python records | Strict JSON |
|---|---|---|---|
| `Int8`–`Int64` and `UInt8`–`UInt64` | Matching signed/unsigned width | Exact built-in `int` in range | Integer token in range |
| `Float32`, `Float64` | Matching floating-point width, finite values | Exact built-in finite `float`. Float32 must narrow losslessly. | Fraction or exponent token, parsed as finite binary64. Float32 must narrow losslessly. |
| `bool`, `Bool` | Bit-packed Boolean | Exact built-in `bool` | `true` or `false` |
| `str`, `Utf8`, `LargeUtf8` | Flat UTF-8 with matching 32- or 64-bit offsets | Exact built-in `str` with Unicode scalar values | JSON string |
| `bytes`, `Binary`, `LargeBinary` | Flat binary with matching 32- or 64-bit offsets | Exact built-in `bytes` | Unsupported schema |
| Fixed-width dictionary and run-end storage | Explicit encoding and integer width | Logical scalar values | Unsupported schema |
| Nullable scalar | Null slot permitted | Key must be present, with `None` allowed | Key must be present, with `null` allowed |
| Fixed-shape nested records and homogeneous lists | Unencoded `Struct` and standard 32-bit-offset `List` with supported leaves | Exact built-in dictionaries and lists with supported leaves | Objects and arrays with text, Boolean, or numeric leaves |
| Decimals, dates, times, timestamps | Unsupported | Unsupported | Use a supported representation |
| Arrow views, fixed-size binary, encoded text or binary, extension types, GPU or device-only producers | Unsupported | Use a supported scalar representation | Use a supported scalar representation |

Arrow field names are case-sensitive and follow declaration order. For readable metadata, `check_schema` can explain incompatible source types. Python records require exact built-in dictionaries with exact string keys. JSON requires one array of records. NDJSON, a single object, and file handles require input preparation. Every route reports violations of declared rules. [Declare constraints](SCHEMAS.md) · [Arrow input and ownership](ARROW.md#input-and-ownership) · [JSON diagnostics](JSON_DIAGNOSTICS.md)

## Decide whether it fits

Start with a representative fixture that includes nulls, invalid values, uncommon layouts, and the failure rate you expect. Check the accepted representations and compare the report to your expected counts. If your use case needs nested model construction, temporal or decimal validation, automatic conversions, or dataset-wide rules, handle that work in another component and pass a supported projection or representation to Licanius.

For throughput evaluation, match the inputs and reporting work on both paths. For deployment, account for the input, producers, and any materialized output alongside the validation reservation. [Choose benchmark evidence](../BENCHMARKS.md#choose-a-comparison) · [Production use](PRODUCTION.md) · [Compatibility policy](COMPATIBILITY.md)
