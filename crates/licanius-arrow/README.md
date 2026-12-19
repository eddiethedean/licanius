# licanius-arrow

Native validation for CPU Arrow tables, record batches, and streams in Licanius. The Arrow extra installs the matching adapter and PyArrow. Use `licanius_arrow.arrow` to read a compatible producer, or subclass `ArrowReader` to supply your own, and derive from `licanius_arrow.Model` for Arrow-only declarations such as `LargeUtf8`, stored decimal widths, dictionaries and run-end encoding.

```sh
python -m pip install "licanius[arrow]"
```

```python
import licanius as lc
import pyarrow as pa


class Reading(lc.ValidationModel):
    value: int


assert lc.arrow(pa.table({"value": [1, 2]})).validate(Reading).valid
```

For validation with a compatible Arrow C Data or C Stream producer, you can install the matching adapter directly without PyArrow. See the [Arrow guide](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/ARROW/) and [installation options](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/INSTALL/#use-a-direct-arrow-producer).
