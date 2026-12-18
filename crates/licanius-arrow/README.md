# licanius-arrow

Native validation for CPU Arrow tables, record batches, and streams in Licanius. The Arrow extra installs the matching adapter and PyArrow. Use the public `licanius` API to compile a schema and validate a compatible producer.

```sh
python -m pip install "licanius[arrow]"
```

```python
import licanius as lc
import pyarrow as pa


class Reading(lc.ValidationModel):
    value: int


schema = Reading.compile()
assert schema.arrow.validate(pa.table({"value": [1, 2]})).valid
```

For validation with a compatible Arrow C Data or C Stream producer, you can install the matching adapter directly without PyArrow. See the [Arrow guide](https://licanius.readthedocs.io/en/v0.12.1/docs/guide/ARROW/) and [installation options](https://licanius.readthedocs.io/en/v0.12.1/docs/guide/INSTALL/#use-a-direct-arrow-producer).
