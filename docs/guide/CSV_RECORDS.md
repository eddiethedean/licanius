# Validate records from CSV

Use Python's `csv.reader` to check the header and row widths before building dictionaries. A CSV reader returns strings that can go directly into declared `str` fields. For numeric and Boolean targets, choose strict validation for values you already converted, report-only coercion to check convertible text, or `lc.records.read(rows).normalize` to return normalized values. [Python-record install](INSTALL.md#python-records)

```python
import csv
from io import StringIO

import licanius as lc


class Reading(lc.ValidationModel):
    percent: lc.UInt8
    active: bool


def csv_records(source, expected_columns):
    reader = csv.reader(source, strict=True)
    header = next(reader, [])
    if len(header) != len(expected_columns) or set(header) != set(expected_columns):
        raise ValueError("CSV header must contain each expected column exactly once")

    for values in reader:
        if len(values) != len(header):
            raise ValueError(f"Wrong number of CSV fields in record ending at line {reader.line_num}")
        yield dict(zip(header, values, strict=True))


schema = Reading.compile()
columns = ("percent", "active")
csv_text = "percent,active\n25,true\n40,false\n"

strict = lc.records.read(csv_records(StringIO(csv_text), columns)).validate(schema, options=lc.ValidationOptions(summarize=True))
assert strict.error_count == 4
assert {group.code for group in strict.failure_summary} == {"type_mismatch"}

convertible = lc.records.read(csv_records(StringIO(csv_text), columns)).validate(schema, coerce=True, options=lc.ValidationOptions(max_errors=0))
assert convertible.valid and convertible.rows_examined == 2

rows = list(csv_records(StringIO(csv_text), columns))
report, normalized = lc.records.read(rows).normalize(schema, coerce=True)
assert report.valid
assert normalized == [{"percent": 25, "active": True}, {"percent": 40, "active": False}]
assert rows[0] == {"percent": "25", "active": "true"}
print(strict.error_count, convertible.rows_examined, normalized)
```

Expected output:

```text
4 2 [{'percent': 25, 'active': True}, {'percent': 40, 'active': False}]
```

For a file, open it with `newline=""` and the appropriate encoding, then pass `csv_records(file, columns)` to `lc.records.read(rows).validate` inside the file's context manager. Give each validation pass a fresh reader. Set `columns` to the declared source names, including any `Alias` mappings. Header order may vary. The recipe checks the header even if there are no data rows. It rejects short and long records before building dictionaries, including short records with an omitted nullable field. Present empty fields remain text.

A parser or shape error raised during `lc.records.read(rows).validate` surfaces as `ProducerError` with the original exception as its cause. If you materialize the records yourself, handle the parser or shape error there. Invalid field values in well-shaped records produce report issues.

For large files, keep the report-only path streaming. When you need normalized data, pass a bounded list per call and account for the returned Python objects. If any record in that list is invalid, `lc.records.read(rows).normalize` returns a report and `None` for the normalized list. [Conversion rules and grammar](COERCION.md#conversion-rules) · [Workspace and limits](RESOURCES.md)
