# licanius-records

Native validation for Python dictionaries and nested records in Licanius. Installing `licanius` brings in the matching records adapter. Use the public `licanius` API to compile a schema and validate a record or an iterable of records.

```sh
python -m pip install licanius
```

```python
import licanius as lc


class Reading(lc.ValidationModel):
    value: int


schema = Reading.compile()
assert schema.records.validate_one({"value": 1}).valid
```

Records validation works without Arrow or PyArrow. See the [records guide](https://licanius.readthedocs.io/en/v0.12.1/docs/guide/ROWS/) for supported inputs and explicit conversion.
