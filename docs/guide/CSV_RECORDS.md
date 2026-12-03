# Validate records from CSV

Use Python's `csv.DictReader` to parse CSV into dictionaries. A CSV reader returns text fields, so choose strict validation for values you already converted, report-only coercion to check convertible text, or `coerce_rows` to return normalized values. [Python-record install](INSTALL.md#python-records)

```python
import csv
from io import StringIO

import licanius as lc


class Reading(lc.ValidationModel):
    percent: lc.UInt8
    active: bool


schema = Reading.compile()
csv_text = "percent,active\n25,true\n40,false\n"

strict = schema.validate_rows(csv.DictReader(StringIO(csv_text)), summarize=True)
assert strict.error_count == 4
assert {group.code for group in strict.failure_summary} == {"type_mismatch"}

convertible = schema.validate_rows(
    csv.DictReader(StringIO(csv_text)), coerce=True, max_errors=0
)
assert convertible.valid and convertible.rows_examined == 2

rows = list(csv.DictReader(StringIO(csv_text)))
report, normalized = schema.coerce_rows(rows)
assert report.valid
assert normalized == [{"percent": 25, "active": True}, {"percent": 40, "active": False}]
assert rows[0] == {"percent": "25", "active": "true"}
print(strict.error_count, convertible.rows_examined, normalized)
```

Expected output:

```text
4 2 [{'percent': 25, 'active': True}, {'percent': 40, 'active': False}]
```

For a file, open it with `newline=""` and the appropriate encoding, then pass a `csv.DictReader` to `validate_rows` inside the file's context manager. Give each validation pass a fresh reader. CSV headers must match the declared source names. Missing or extra keys and malformed values produce report issues.

For large files, keep the report-only path streaming. When you need normalized data, pass a bounded list per call and account for the returned Python objects. If any record in that list is invalid, `coerce_rows` returns a report and `None` for the normalized list. [Conversion rules and grammar](COERCION.md#conversion-rules) · [Workspace and limits](RESOURCES.md)
