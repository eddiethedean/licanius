# Validate a Parquet file in batches

Use PyArrow to read a file and Licanius to validate the resulting CPU Arrow batches. This keeps the file reader and its allocations visible in your pipeline. The example uses a temporary file with three readings and quarantines the file when a value fails validation. [Arrow install](INSTALL.md#arrow-tables-batches-and-streams)

## Match the Arrow schema, then scan the file

PyArrow infers a signed integer for this Python list. The validation schema below requires an unsigned integer. First inspect the mismatch, then build the fixture with the intended physical type.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

import licanius as lc
import pyarrow as pa
import pyarrow.parquet as pq


class Reading(lc.ValidationModel):
    value: Annotated[lc.UInt64, lc.Ge(1)]


schema = Reading.compile()
values = [10, 0, 15]
inferred = pa.table({"value": values})

report = lc.arrow.read(inferred).validate(schema)
assert report.stage == "metadata" and not report.valid, "Expected an Int64/UInt64 mismatch"
issue, = report.errors
assert issue.code == "physical_type"
print(issue.source_name, issue.expected_type, issue.actual_type)

table = pa.table({"value": pa.array(values, type=pa.uint64())})
with TemporaryDirectory() as directory:
    path = Path(directory) / "readings.parquet"
    pq.write_table(table, path)
    with pq.ParquetFile(path) as source:
        batches = source.iter_batches(batch_size=2)
        with pa.RecordBatchReader.from_batches(source.schema_arrow, batches) as stream:
            reader = lc.arrow.read(stream)
            assert reader.check_schema(schema, source.schema_arrow).valid
            report = reader.validate(schema, options=lc.ValidationOptions(max_errors=1, summarize=True))

assert report.rows_examined == 3
assert report.error_count == 1
assert report.errors[0].row == 1
print("accept" if report.valid else "quarantine", report.rows_examined, report.error_count)
```

Expected output:

```text
value UInt64 Int64
quarantine 3 1
```

For an existing file, use `source.schema_arrow` to preflight the declared names, order, and types. If the file intentionally uses signed integers, declare a signed field. If your contract requires unsigned integers, arrange an explicit checked conversion in the producer before validation. Licanius applies the declared range to each value after the input representation matches.

The reader is consumed to exhaustion, and report indices span all batches. Choose batch size based on producer memory and throughput. For [ordered dataset rules](DATASETS.md), keep the reader in one call and ensure the file supplies rows in the intended order. Each batch needs compatible storage. For a pipeline that quarantines individual rows, follow [the complete row classification recipe](RESOURCES.md#identify-every-invalid-row). For resource or producer failures, see [Production use](PRODUCTION.md).
