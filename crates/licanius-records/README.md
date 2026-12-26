# licanius.records

The [0.16.0 release guide](https://github.com/eddiethedean/licanius/blob/dbb7c617b97c4b6982fc200dc312c29b5fb4756b/docs/releases/0.16.0.md) covers `licanius.records==0.16.0`. The registry command below installs 0.15.0.

Native validation for Python dictionaries and nested records in Licanius. Install `licanius.records` for standalone use. It pulls in matching `licanius.api` declarations and reports. The `licanius` facade also installs this adapter. Use `read_one()` for one dict, `read()` for an iterable of dicts or subclass `Reader` for a custom source.

```sh
python -m pip install --only-binary=:all: "licanius.records==0.15.0"
```

```python
import licanius.api as lc
import licanius.records as records


class Reading(lc.ValidationModel):
    value: int


assert records.read_one({"value": 1}).validate(Reading).valid
report, rows = records.read([{"value": "2"}]).normalize(Reading, coerce=True)
assert report.valid and rows == [{"value": 2}]
```

Records validation works without Arrow or PyArrow. See the [records guide](https://licanius.readthedocs.io/en/v0.15.0/docs/guide/ROWS/) for supported inputs and explicit conversion.

## Historical benchmarks from 0.12.2

![Bar charts of the median time to count failed cells in 100,000 Python dictionaries. Licanius took 9.8 ms with all rows valid and 9.6 ms with 1% invalid, msgspec 16.3 and 16.9 ms, Pydantic 110.0 and 103.5 ms, fastjsonschema 117.8 and 110.7 ms.](https://raw.githubusercontent.com/eddiethedean/licanius/a07ac240884e11a46efb095ad0583f07618e5b4d/docs/benchmark-graphics/adapter-competitors-records.png)

Each engine counts every failed cell in the same 100,000 prepared dictionaries with five fields: two bounded integers, a bounded float, a non-empty string and a boolean. Pydantic runs one strict `TypeAdapter(list[Model])` call and collects every error. msgspec and fastjsonschema stop at the first failure in a record, so they check one record at a time; each invalid row breaks exactly one field, so all four report the same count. Licanius also retains the first 100 ordered diagnostics. Pydantic and msgspec build model instances for valid records, which Licanius does not.

The run used the published 0.12.2 wheels on Linux x86_64 with one thread. These are synthetic flat records, not a general speed claim. [Raw measurements](https://github.com/eddiethedean/licanius/blob/a07ac240884e11a46efb095ad0583f07618e5b4d/docs/benchmark-results/adapter-competitors-linux-x86_64.json) · [How to reproduce](https://github.com/eddiethedean/licanius/blob/a07ac240884e11a46efb095ad0583f07618e5b4d/benchmarks/README.md#adapter-competitor-charts)
