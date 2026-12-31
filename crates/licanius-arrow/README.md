# licanius.arrow

Native validation for CPU Arrow tables, record batches, and streams in Licanius. Install `licanius.arrow` for standalone use with its matching `licanius.api` dependency. Use `read()` for a compatible CPU producer or subclass `Reader` for a custom source. Use the adapter’s `Model` base for Arrow-specific fields such as `Null`, `Float16`, `FixedSizeBinary`, `BinaryView` and `Utf8View`. Strict validation also supports LargeList, FixedSizeList, ListView, LargeListView, Map and sparse and dense unions. [Validate overlapping ranges](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/ARROW/#collections-and-unions)

Use the [canonical extension declarations](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/ARROW/#canonical-extensions) to check tagged fields, including JSON values and variable tensor shapes, on strict Arrow inputs.

For validation with a compatible Arrow C Data or C Stream producer, run `python -m pip install --only-binary=:all: "licanius.arrow==0.21.0"`. Use this route on Windows ARM64.

The example below uses PyArrow 23.0.1. On macOS, its wheels require version 12 or later. On Windows, the pinned wheels target x86-64. Check wheel availability for your Python and platform before running the example. [Platform matrix](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/INSTALL/#tested-compatibility)

```sh
python -m pip install --only-binary=:all: "licanius.arrow==0.21.0" "pyarrow==23.0.1"
```

```python
import licanius.api as lc
import licanius.arrow as arrow
import pyarrow as pa


class Reading(arrow.Model):
    value: arrow.Utf8View


table = pa.table({"value": pa.array(["1", "2"], type=pa.string_view())})
assert arrow.read(table).validate(Reading).valid
```

For dictionary text, use `Annotated[str, arrow.Dictionary(lc.Int8)]` on `arrow.Model` with `from typing import Annotated` and a matching Int8 index. [Declare storage on fields and items](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/ARROW/#composed-storage).

Normalized Arrow output requires PyArrow. The facade extra `licanius[arrow]` installs both the adapter and PyArrow. See the [Arrow guide](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/ARROW/) and [installation options](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/INSTALL/#use-a-direct-arrow-producer).

## Historical benchmarks from 0.12.2

![Bar charts of the median time to count failed cells in a 1,000,000-row Arrow table. With all rows valid, PyArrow compute took 10.1 ms, Polars 11.3 ms, Pandera 17.6 ms, Licanius 19.0 ms and DuckDB 19.6 ms. With 1% of rows invalid, PyArrow took 10.2 ms, Polars 13.6 ms, Licanius 19.6 ms, DuckDB 22.6 ms and Pandera 38.0 ms.](https://raw.githubusercontent.com/eddiethedean/licanius/a07ac240884e11a46efb095ad0583f07618e5b4d/docs/benchmark-graphics/adapter-competitors-arrow.png)

Each engine counts every failed or null cell in the same prepared 1,000,000-row table with five columns: two bounded Int64 columns, a bounded Float64, a non-empty string and a boolean. PyArrow compute, Polars expressions and DuckDB SQL are hand-written counting queries. They return a number only, with no schema check and no row positions. Pandera checks the Polars frame with `lazy=True` and returns a table of every failure. Licanius checks the Arrow schema, counts every failure and retains the first 100 ordered diagnostics with their row and field. The Polars frames were built before timing. Every engine used one thread.

On this workload, the counting-only PyArrow and Polars queries were about twice as fast as Licanius. Licanius was close to DuckDB and Pandera with valid data, and twice as fast as Pandera once 1% of rows failed. The run used the published 0.12.2 wheels on Linux x86_64. [Raw measurements](https://github.com/eddiethedean/licanius/blob/a07ac240884e11a46efb095ad0583f07618e5b4d/docs/benchmark-results/adapter-competitors-linux-x86_64.json) · [How to reproduce](https://github.com/eddiethedean/licanius/blob/a07ac240884e11a46efb095ad0583f07618e5b4d/benchmarks/README.md#adapter-competitor-charts)
