# licanius.columns

The [0.16.0 release guide](https://github.com/eddiethedean/licanius/blob/dbb7c617b97c4b6982fc200dc312c29b5fb4756b/docs/releases/0.16.0.md) covers `licanius.columns==0.16.0`. The registry command below installs 0.15.0.

Validate a Python dict of named, equal-length lists or tuples. Install the standalone adapter with its matching `licanius.api` dependency, or install the `licanius` facade to get both records and columns support.

```sh
python -m pip install --only-binary=:all: "licanius.columns==0.15.0"
```

```python
import licanius.api as lc
import licanius.columns as columns


class Reading(lc.ValidationModel):
    value: lc.PositiveInt


report = columns.read({"value": (2, 0)}).validate(Reading)
assert report.error_count == 1 and report.errors[0].row == 1

report, result = columns.read({"value": ["2", "3"]}).normalize(Reading, coerce=True)
assert report.valid and result == {"value": [2, 3]}
```

Validation uses your existing columns without requiring PyArrow or a row-building step in your application. Normalization returns a fresh dict of lists on success.

[Columns guide](https://licanius.readthedocs.io/en/v0.15.0/docs/guide/COLUMNS/) · [Installation guide](https://licanius.readthedocs.io/en/v0.15.0/docs/guide/INSTALL/)
