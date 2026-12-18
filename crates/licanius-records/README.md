# licanius-records

Native validation for Python dictionaries and nested records in Licanius. Installing `licanius` brings in the matching records adapter. Use `licanius_records.record` or `licanius_records.records` to read one dict or an iterable of dicts, or subclass `RecordsReader` to read your own source.

```sh
python -m pip install licanius
```

```python
import licanius as lc
import licanius_records as records


class Reading(lc.ValidationModel):
    value: int


assert records.record({"value": 1}).validate(Reading).valid
report, rows = records.records([{"value": "2"}]).normalize(Reading, coerce=True)
assert report.valid and rows == [{"value": 2}]
```

Records validation works without Arrow or PyArrow. See the [records guide](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/ROWS/) for supported inputs and explicit conversion.
