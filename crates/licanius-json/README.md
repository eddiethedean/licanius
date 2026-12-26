# licanius.json

The [0.16.0 release guide](https://github.com/eddiethedean/licanius/blob/dbb7c617b97c4b6982fc200dc312c29b5fb4756b/docs/releases/0.16.0.md) covers `licanius.json==0.16.0`. The registry command below installs 0.15.0.

Native validation for UTF-8 JSON documents in Licanius. Install `licanius.json` for standalone use with the matching `licanius.api` dependency, or use the facade extra `licanius[json]`. Use `read()` for an array of records in one `bytes` document or subclass `Reader` for a custom source. `JsonFormat` also declares embedded JSON fields for the records and columns readers.

```sh
python -m pip install --only-binary=:all: "licanius.json==0.15.0"
```

```python
import licanius.api as lc
import licanius.json as json_reader


class Reading(lc.ValidationModel):
    value: int


assert json_reader.read(b'[{"value": 1}]').validate(Reading).valid
report, rows = json_reader.read(b'[{"value": "2"}]').normalize(Reading, coerce=True)
assert report.valid and rows == [{"value": 2}]

# With 0.16.0, count issues even when the detail cap is zero.
options = lc.ValidationOptions(max_errors=0, summarize=True)
report = json_reader.read(b'[{}, {}]').validate(Reading, options=options)
assert report.errors == () and report.failure_summary[0].count == 2
```

JSON validation works without Arrow or PyArrow. See the [JSON guide](https://licanius.readthedocs.io/en/v0.15.0/docs/guide/JSON/) for supported layouts, parser limits, and explicit conversion.

## Historical benchmarks from 0.12.2

![Bar charts of the median time to count failed cells in one JSON document of 100,000 records. Licanius took 16.2 ms with all rows valid and 17.1 ms with 1% invalid, msgspec 18.8 and 39.7 ms, Pydantic 130.5 and 125.4 ms, fastjsonschema with orjson 162.5 and 146.8 ms.](https://raw.githubusercontent.com/eddiethedean/licanius/a07ac240884e11a46efb095ad0583f07618e5b4d/docs/benchmark-graphics/adapter-competitors-json.png)

Each engine starts from the same UTF-8 bytes, an array of 100,000 records with five fields, and counts every failed cell. Pydantic calls `validate_json` and collects every error. msgspec decodes straight into typed structs, which stops at the first failure, so when that fails it decodes again without types and checks each record. fastjsonschema checks each record after `orjson.loads`. Licanius also retains the first 100 ordered diagnostics. Pydantic and msgspec build model instances for a valid document, which Licanius does not.

The run used the published 0.12.2 wheels on Linux x86_64 with one thread. These are synthetic flat records, not a general speed claim. [Raw measurements](https://github.com/eddiethedean/licanius/blob/a07ac240884e11a46efb095ad0583f07618e5b4d/docs/benchmark-results/adapter-competitors-linux-x86_64.json) · [How to reproduce](https://github.com/eddiethedean/licanius/blob/a07ac240884e11a46efb095ad0583f07618e5b4d/benchmarks/README.md#adapter-competitor-charts)
