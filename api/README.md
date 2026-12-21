# licanius.api

Shared Python model definitions, settings, reader protocols, and validation reports for Licanius. The `licanius` package and the native records, columns, JSON, and Arrow adapters install the matching version of `licanius.api` automatically.

Install `licanius.api` on its own to define models without a native runtime. Import `licanius.api as lc` and use `lc.records`, `lc.columns`, `lc.json` or `lc.arrow` to create readers and declare adapter-specific models. Install the matching native adapter to run its operations.

```sh
python -m pip install --no-index --find-links dist --only-binary=:all: "licanius.api==0.14.0"
```

```python
from licanius.api import ValidationModel


class Reading(ValidationModel):
    value: int
```

Install `licanius` to validate Python records. Use `licanius[json]` for JSON or `licanius[arrow]` for Arrow.

[Installation guide](https://licanius.readthedocs.io/en/v0.14.0/docs/guide/INSTALL/) · [API reference](https://licanius.readthedocs.io/en/v0.14.0/docs/API/)
