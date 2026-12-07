# Licanius

![Licanius sword logo](https://raw.githubusercontent.com/eddiethedean/licanius/719054e1a0ac4d2b800b64d014ba84ed77b13e82/docs/assets/licanius-mark.png)

[![PyPI version](https://img.shields.io/pypi/v/licanius?label=PyPI&logo=pypi&logoColor=white&color=087f8c)](https://pypi.org/project/licanius/)
[![Documentation status](https://readthedocs.org/projects/licanius/badge/?version=v0.6.0)](https://licanius.readthedocs.io/en/v0.6.0/)
[![CI status](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/eddiethedean/licanius/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/License-MIT-087f8c)](https://github.com/eddiethedean/licanius/blob/main/LICENSE)

**Validate batches of data against a Python schema.**

Give Licanius an Arrow table or stream, Python dictionaries, or a flat JSON array. It counts every validation issue and returns an ordered sample up to a limit you choose. Use it to check incoming data before loading it into a pipeline. Validation is strict by default. Python records and JSON support explicit scalar conversion. Schemas cover flat scalars. Check the [supported inputs and types](https://licanius.readthedocs.io/en/v0.6.0/docs/guide/SCHEMAS/#supported-types) before adopting Licanius for nested, decimal, or temporal data.

[Start with Python records](https://licanius.readthedocs.io/en/v0.6.0/docs/guide/QUICKSTART/#python-records) · [Start with Arrow](https://licanius.readthedocs.io/en/v0.6.0/docs/guide/QUICKSTART/#arrow-tables) · [Start with flat JSON](https://licanius.readthedocs.io/en/v0.6.0/docs/guide/JSON/) · [Documentation](https://licanius.readthedocs.io/en/v0.6.0/) · [API reference](https://licanius.readthedocs.io/en/v0.6.0/docs/API/)

## Install

Use standard CPython. The tested release targets use CPython 3.11–3.14. The wheel includes the native extension, with no separate Rust installation for wheel users.

For Python records and flat JSON:

```bash
python -m pip install --only-binary=:all: "licanius==0.6.0"
```

For the Arrow examples, install the pinned PyArrow producer as well:

```bash
python -m pip install --only-binary=:all: "pyarrow==23.0.1"
```

Native Windows ARM64 supports Python records and flat JSON. See the [platform matrix](https://licanius.readthedocs.io/en/v0.6.0/docs/guide/INSTALL/#tested-compatibility) for tested producers, wheel tags, and OS requirements.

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

## <a name="arrow-tables"></a>Arrow tables, batches, and streams

Match the schema's column names, order, and Arrow types. Use `check_schema` to inspect metadata and `validate_many` to scan values. [Arrow validation](https://licanius.readthedocs.io/en/v0.6.0/docs/guide/ARROW/) · [Parquet tutorial](https://licanius.readthedocs.io/en/v0.6.0/docs/guide/PARQUET/)

## Flat JSON

Pass UTF-8 `bytes` containing one array of flat objects to `validate_json`. Use `coerce_json` for explicit normalized output. [Flat JSON guide](https://licanius.readthedocs.io/en/v0.6.0/docs/guide/JSON/)

## Text and binary

Text rules can measure Unicode code points or UTF-8 bytes. Binary rules measure bytes. See the [text and binary rules](https://licanius.readthedocs.io/en/v0.6.0/docs/guide/SCHEMAS/#text-binary-and-membership).

## Encoded Arrow columns

Declare the exact dictionary index or run-end width for fixed-width scalar columns. See the [encoded Arrow guide](https://licanius.readthedocs.io/en/v0.6.0/docs/guide/ARROW/#encoded-columns).

## <a name="performance-and-memory-at-a-glance"></a>Benchmarks

| Workload | Measured with 0.6.0 | Comparison |
| --- | ---: | --- |
| Native JSON validation | **86.992 ms** | 1M flat orders from UTF-8 bytes |
| Python decode and row validation | **552.791 ms** | Same 1M-order payload |
| Native JSON managed workspace | **1,497,292 bytes** | Same reservation at 100K, 1M, and 5M rows |

On an Ubuntu 24.04 x86-64 GitHub-hosted runner, the optimized candidate and the Python decoding baseline counted all 1,000 findings and retained the first 100 on one million orders. [Method, memory measurements, and raw samples](https://licanius.readthedocs.io/en/v0.6.0/docs/releases/0.6.0/#linux-x86-64-performance) · [Reproduction commands](https://licanius.readthedocs.io/en/v0.6.0/benchmarks/#phase-06-native-flat-json)

## <a name="why-licanius"></a>Reports and memory

`error_count` counts issues. Each row can contribute several issues. `errors` is the retained sample, and `truncated` flags omitted details. The 64 MiB default budget covers managed native workspace per call. Input data, producer allocations, compiled schemas, and returned Python objects contribute separately to process memory. [Memory, limits, and diagnostics](https://licanius.readthedocs.io/en/v0.6.0/docs/guide/RESOURCES/)

## Compatibility

Version 0.6.0 checks flat scalar schemas. Nested fields, decimal and temporal types, and encoded Arrow text are outside the release's supported inputs. [Benchmarks](https://licanius.readthedocs.io/en/v0.6.0/docs/BENCHMARKS/) · [Release notes](https://licanius.readthedocs.io/en/v0.6.0/docs/releases/0.6.0/)

<a name="documentation-and-contributing"></a>[Contributing](https://licanius.readthedocs.io/en/v0.6.0/CONTRIBUTING/) · [Support](https://github.com/eddiethedean/licanius/blob/main/SUPPORT.md) · [Changelog](https://licanius.readthedocs.io/en/v0.6.0/CHANGELOG/) · [MIT license](https://github.com/eddiethedean/licanius/blob/main/LICENSE) · [Third-party notices](https://licanius.readthedocs.io/en/v0.6.0/LICENSES/THIRD-PARTY-NOTICES/)
