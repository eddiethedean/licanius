# licanius-json

Native validation for UTF-8 JSON documents in Licanius. Install the JSON extra to get the matching adapter and use the public `licanius` API to validate an array of records directly from bytes.

```sh
python -m pip install "licanius[json]"
```

```python
import licanius as lc


class Reading(lc.ValidationModel):
    value: int


schema = Reading.compile()
assert schema.json.validate(b'[{"value": 1}]').valid
```

JSON validation works without Arrow or PyArrow. See the [JSON guide](https://licanius.readthedocs.io/en/v0.12.1/docs/guide/JSON/) for supported layouts, parser limits, and explicit conversion.
