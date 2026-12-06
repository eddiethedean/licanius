# Licanius

![Licanius sword logo](https://raw.githubusercontent.com/eddiethedean/licanius/719054e1a0ac4d2b800b64d014ba84ed77b13e82/docs/assets/licanius-mark.png)

[![PyPI version](https://img.shields.io/pypi/v/licanius?label=PyPI&logo=pypi&logoColor=white&color=087f8c)](https://pypi.org/project/licanius/)
[![Documentation status](https://readthedocs.org/projects/licanius/badge/?version=v0.5.1)](https://licanius.readthedocs.io/en/v0.5.1/)
[![CI status](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/License-MIT-087f8c)](https://github.com/eddiethedean/licanius/blob/main/LICENSE)

**Bulk data validation with exact failure counts and a native workspace budget.**

Validate numeric, Boolean, text, and binary fields in existing Arrow tables, batches, streams, and Python dictionaries. Compile a schema once to get exact failure counts and an ordered sample of diagnostics. Arrow validation borrows compatible flat buffers and supports dictionary and run-end storage for fixed-width values.

[Start with Arrow](https://licanius.readthedocs.io/en/v0.5.1/docs/guide/QUICKSTART/#arrow-tables) · [Start with Python records](https://licanius.readthedocs.io/en/v0.5.1/docs/guide/QUICKSTART/#python-records) · [Flat JSON candidate](#flat-json-candidate) · [Documentation](https://licanius.readthedocs.io/en/v0.5.1/) · [API reference](https://licanius.readthedocs.io/en/v0.5.1/docs/API/)

Licanius 0.5.1 speeds up short Python text checks and eligible full-string regexes. Licanius validates flat UTF-8 and binary fields, checks lengths and literals, and supports bounded regex, exact scalar membership and offline email, URL and UUID syntax checks. [What's new in 0.5.1](https://licanius.readthedocs.io/en/v0.5.1/docs/releases/0.5.1/) · [What's new in 0.5.0](https://licanius.readthedocs.io/en/v0.5.1/docs/releases/0.5.0/) · [Benchmarks](https://licanius.readthedocs.io/en/v0.5.1/docs/BENCHMARKS/)

## Install

Install the current PyPI release for Arrow and Python record validation.

```bash
python -m pip install --only-binary=:all: "licanius==0.5.1"
```

Use regular CPython 3.11 or later. The Licanius wheel includes the Rust extension and is all you need for Python records, including on native Windows ARM64. To run the Arrow examples on CPython 3.11–3.14, install PyArrow separately. [Install and compatibility](https://licanius.readthedocs.io/en/v0.5.1/docs/guide/INSTALL/#tested-compatibility)

```bash
python -m pip install --only-binary=:all: "pyarrow==23.0.1"
```

[Python records quickstart](https://licanius.readthedocs.io/en/v0.5.1/docs/guide/QUICKSTART/#python-records)

## <a name="arrow-tables"></a>Arrow tables, batches, and streams

Compile the schema once and pass a CPU Arrow table, batch, or stream to `validate_many`. Column names, order, and physical types must match the schema. Use `check_schema` to check metadata before scanning values.

```python
from typing import Annotated

import licanius as lc
import pyarrow as pa

class Reading(lc.ValidationModel):
    sensor_id: lc.UInt32
    reading: Annotated[lc.Float64, lc.Ge(0.0)]

schema = Reading.compile()
table = pa.table({
    "sensor_id": pa.array([10, 11, 12], type=pa.uint32()),
    "reading": pa.array([2.5, -3.0, 1.0], type=pa.float64()),
})
assert schema.check_schema(table.schema).valid

report = schema.validate_many(table, workers=4, max_errors=1, summarize=True)
print(report.rows_examined, report.error_count)  # 3 1
assert report.failure_summary[0].count == 1
```

`error_count` is the exact issue total. `errors` is a capped sample, and `truncated` marks omitted details. With `summarize=True`, `failure_summary` gives exact counts by field and code. For Arrow streams, row indices are zero-based across all batches, and `workers` sets a ceiling on native parallelism. [Arrow validation](https://licanius.readthedocs.io/en/v0.5.1/docs/guide/ARROW/)

## <a name="quick-start"></a>Python records

Use `validate_rows` to check a finite iterable of existing dictionaries and get one report for the batch. Here the scan counts both bad readings and keeps the first detail.

```python
from typing import Annotated

import licanius as lc

class Reading(lc.ValidationModel):
    sensor_id: lc.UInt32
    reading: Annotated[lc.Float64, lc.Ge(0.0)]

schema = Reading.compile()
rows = [
    {"sensor_id": 10, "reading": 2.5},
    {"sensor_id": 11, "reading": -3.0},
    {"sensor_id": 12, "reading": -1.0},
]
report = schema.validate_rows(rows, max_errors=1, summarize=True)

print(report.error_count, report.truncated)  # 2 True
first, = report.errors
print(first.row, first.field, first.code)    # 1 reading lower_bound
assert report.failure_summary[0].count == 2
```

Validation is strict by default. Use `validate_rows(..., coerce=True)` to check whether values such as numeric strings can be converted in a finite iterable of dictionaries. To get normalized records, pass an exact `list` of dictionaries to `coerce_rows(...)`. It returns `(report, normalized_rows)`. If any record is invalid, `normalized_rows` is `None`. Both calls preserve the original records. [Python records](https://licanius.readthedocs.io/en/v0.5.1/docs/guide/ROWS/) · [Coercion guide](https://licanius.readthedocs.io/en/v0.5.1/docs/guide/COERCION/)

## Flat JSON candidate

**Requires a Phase 0.6 build.** From a checkout of this branch, run `python -m pip install .` in a virtual environment with a Rust toolchain. The JSON API takes a UTF-8 `bytes` object containing one array of flat records. `validate_json` scans the bytes directly and returns a report. `coerce_json` explicitly converts values and returns new dictionaries when the whole document passes.

```python
from typing import Annotated

import licanius as lc

class Order(lc.ValidationModel):
    order_id: lc.UInt64
    quantity: Annotated[lc.UInt16, lc.Ge(1)]
    expedited: lc.Bool

schema = Order.compile()
payload = b'[{"order_id":9007199254740993,"quantity":"3","expedited":false}]'

strict = schema.validate_json(payload)
assert strict.error_count == 1
assert (strict.errors[0].field, strict.errors[0].code) == ("quantity", "type_mismatch")
assert schema.validate_json(payload, coerce=True).valid

report, rows = schema.coerce_json(payload, max_rows=1)
assert report.valid
assert rows == [{"order_id": 9007199254740993, "quantity": 3, "expedited": False}]
```

JSON validation preserves integer IDs above `2**53` and keeps integer and floating-point token types distinct in strict mode. Malformed documents and duplicate keys raise `JsonDocumentError` with a byte offset. Report-only calls use bounded native parser workspace and require only the Licanius wheel. [Flat JSON guide and limits](https://github.com/eddiethedean/licanius/blob/589447de22f09d3fb3054ea8bf4da7074d82796b/docs/guide/JSON.md)

## Text and binary

Declare text with `str` and binary with `bytes`. `MaxLength` counts Unicode code points for text and bytes for binary. Use `MaxByteLength` when a text limit is measured in UTF-8 bytes.

```python
from typing import Annotated

import licanius as lc

class Account(lc.ValidationModel):
    handle: Annotated[str, lc.MaxByteLength(32), lc.Pattern(r"[a-z][a-z0-9_]*", mode="full")]
    status: Annotated[str, lc.OneOf("active", "paused")]
    digest: Annotated[bytes, lc.ExactLength(32)]

report = Account.compile().validate_rows([
    {"handle": "ops_1", "status": "active", "digest": b"x" * 32},
    {"handle": "ops_2", "status": "unknown", "digest": b"x" * 32},
], max_errors=1, summarize=True)
assert report.error_count == 1
assert report.errors[0].code == "not_in_set"
```

For Arrow, `str` and `bytes` select the 32-bit-offset layouts. Declare `LargeUtf8` or `LargeBinary` for 64-bit offsets. The same schema accepts exact Python `str` or `bytes` on the record path. [Text and binary rules](https://licanius.readthedocs.io/en/v0.5.1/docs/guide/SCHEMAS/#text-binary-and-membership) · [Arrow storage](https://licanius.readthedocs.io/en/v0.5.1/docs/guide/ARROW/#text-and-binary-columns)

`Pattern` searches within a string by default. Use `mode="full"` to check the whole string. A value that reaches the regex rule and exceeds 64 KiB of UTF-8 yields `pattern_input_too_long`. `OneOf.from_enum(MyEnum)` checks the enum's stored scalar values. [Rule semantics and limits](https://licanius.readthedocs.io/en/v0.5.1/docs/phases/0.5/#3-length-text-and-regex-rules)

## Encoded Arrow columns

Declare the encoding and its exact key or run-end type alongside the logical scalar. Below, the second run covers logical rows 2 and 3. Licanius counts both failures directly from the encoded buffers.

```python
from typing import Annotated

import licanius as lc
import pyarrow as pa

class Reading(lc.ValidationModel):
    zone: Annotated[lc.UInt8, lc.Dictionary(lc.Int16)]
    reading: Annotated[lc.Float64, lc.RunEndEncoded(lc.Int32), lc.Ge(0.0)]

zone = pa.DictionaryArray.from_arrays(
    pa.array([0, 1, 0, 1], type=pa.int16()),
    pa.array([2, 3], type=pa.uint8()),
)
reading = pa.RunEndEncodedArray.from_arrays(
    pa.array([2, 4], type=pa.int32()),
    pa.array([5.0, -1.0], type=pa.float64()),
)
batch = pa.record_batch([zone, reading], names=["zone", "reading"])
report = Reading.compile().validate_many(batch, max_errors=1)

print(report.error_count, report.errors[0].row)  # 2 2
assert report.truncated
```

Flat and encoded columns can share a schema. A null key, a referenced null dictionary value, and a null run all follow the field's declared nullability. Compatible buffers are borrowed during the scan. Export or flat-buffer realignment can allocate separately. [Encoded Arrow guide](https://licanius.readthedocs.io/en/v0.5.1/docs/guide/ARROW/#encoded-columns) · [Schema guide](https://licanius.readthedocs.io/en/v0.5.1/docs/guide/SCHEMAS/)

## <a name="performance-and-memory-at-a-glance"></a>Benchmarks

| Workload | Measured 0.5.0 candidate | Comparison |
| --- | ---: | --- |
| 5M valid fixed-width Arrow rows | **1.918 ms** | 1.860 ms in published 0.4.0 |
| 1M mixed-Unicode and binary Arrow rows, four workers | **37.901 ms** | 136.076 ms with one worker on the same prepared batch |
| Managed workspace for mixed-Unicode and binary Arrow | **56,504 B** | Same reservation at 100K, 1M, and 5M rows with one worker |

The variable-width cases checked text length, literal containment, and binary length with exact summaries and a cap of 100. The fixed-width case used one worker and cap 100 with summaries off. Timings are medians of three fresh-process medians from an installed 0.5.0 candidate wheel with payload-aware UTF-8 scheduling on Apple M4 Pro. [0.5.0 benchmark evidence and raw measurements](https://licanius.readthedocs.io/en/v0.5.1/docs/releases/phase-0.5-candidate/#release-candidate-with-payload-aware-scheduling) · [Reproduction commands](https://licanius.readthedocs.io/en/v0.5.1/benchmarks/#phase-05-variable-width-scalars)

On Apple M4 Pro, the 0.5.1 candidate used 19%–56% less wall time than Pydantic 2.13.4 by paired median across eight cases on 100,000 prepared dictionaries. Licanius returned exact summaries and a capped report. Pydantic returned dictionaries or an exception containing all failures. [0.5.1 Python record benchmarks](https://licanius.readthedocs.io/en/v0.5.1/docs/BENCHMARKS/#051-python-record-benchmarks)

### Phase 0.6 local JSON benchmark

On Apple M4 Pro, the installed candidate validated the same 1M-order JSON payload in **140.050 ms** median versus **271.969 ms** for Python `json.loads` followed by `validate_rows`. Both paths counted all 1,000 findings and retained the first 100. Native managed workspace was **1,496,935 bytes** at 100K, 1M, and 5M rows. These measurements cover strict validation on one local host. [Method, memory measurements, and raw samples](https://github.com/eddiethedean/licanius/blob/589447de22f09d3fb3054ea8bf4da7074d82796b/docs/phases/0.6.md#local-candidate-measurements)

## <a name="why-licanius"></a>Reports and memory

- **Choose the amount of detail.** `max_errors` is the number of diagnostics to keep. Set it to zero for counts without details. Add `summarize=True` for exact counts by field and error code at any cap.
- **Use report indices with care.** One row can contribute several issues. When `report.truncated` is true, the retained indices can omit invalid rows. Call `report.raise_for_errors()` if your pipeline should raise on invalid data.
- **Set a native workspace budget.** `memory_budget` defaults to 64 MiB. Use `estimate_workspace` with the same mode, cap, summary setting, and Arrow worker ceiling as validation. Input buffers, Python report objects, normalized output, and runtime allocations contribute separately to process memory.
- **Bound input consumption.** Use `max_rows` for a record iterable or `max_batches` for Arrow. A generic source can yield one extra item as a limit probe.

Arrow calls with caps above 1,024 use one native sample buffer for the whole call. Schema mismatches, unsupported inputs, and exceeded limits raise exceptions. [Memory, limits and diagnostics](https://licanius.readthedocs.io/en/v0.5.1/docs/guide/RESOURCES/) · [API reference](https://licanius.readthedocs.io/en/v0.5.1/docs/API/)

Regex uses a reserved search workspace. Python regex and format checks can also reserve bounded UTF-8 scratch. The benchmarks report managed workspace, producer buffers, and process RSS separately. A native allocation probe also measures peak compilation memory and checks workspace reuse during regex scanning. [Text and binary benchmarks](https://licanius.readthedocs.io/en/v0.5.1/docs/BENCHMARKS/#text-and-binary-workloads) · [Native allocation measurements](https://licanius.readthedocs.io/en/v0.5.1/docs/releases/phase-0.5-candidate/#native-allocation-follow-up)

## Compatibility

Licanius supports flat UTF-8 and binary at both offset widths, fixed-width integers, Float32, Float64, and Boolean fields. Dictionary and run-end encoding cover fixed-width scalars. Wheels target x86-64 and ARM64 on Linux, macOS, and Windows. Windows ARM64 covers Python records. [Platform matrix](https://licanius.readthedocs.io/en/v0.5.1/docs/guide/INSTALL/#tested-compatibility) · [Roadmap](https://licanius.readthedocs.io/en/v0.5.1/ROADMAP/)

<a name="documentation-and-contributing"></a>[Contributing](https://licanius.readthedocs.io/en/v0.5.1/CONTRIBUTING/) · [Changelog](https://licanius.readthedocs.io/en/v0.5.1/CHANGELOG/) · [Issues](https://github.com/eddiethedean/licanius/issues) · [MIT license](https://github.com/eddiethedean/licanius/blob/main/LICENSE) · [Third-party notices](https://licanius.readthedocs.io/en/v0.5.1/LICENSES/THIRD-PARTY-NOTICES/)
