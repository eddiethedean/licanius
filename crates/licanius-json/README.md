# licanius-json

Native validation for UTF-8 JSON documents in Licanius. Install the JSON extra to get the matching adapter and read an array of records directly from bytes with `licanius_json.json`, or subclass `JsonReader` to read bytes from your own source. `JsonFormat` also decodes JSON embedded in a records field.

```sh
python -m pip install "licanius[json]"
```

```python
import licanius as lc


class Reading(lc.ValidationModel):
    value: int


assert lc.json(b'[{"value": 1}]').validate(Reading).valid
report, rows = lc.json(b'[{"value": "2"}]').normalize(Reading, coerce=True)
assert report.valid and rows == [{"value": 2}]
```

JSON validation works without Arrow or PyArrow. See the [JSON guide](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/JSON/) for supported layouts, parser limits, and explicit conversion.
