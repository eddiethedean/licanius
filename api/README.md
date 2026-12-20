# licanius-api

Shared Python model definitions, settings, reader protocols, and validation reports for Licanius. The `licanius` package and the native records, JSON, and Arrow adapters install the matching version of `licanius-api` automatically.

Install `licanius-api` on its own to define models without a native runtime. Compiling a model or validating a source requires an installed adapter.

```sh
python -m pip install --only-binary=:all: "licanius-api==0.13.0"
```

```python
from licanius_api import ValidationModel


class Reading(ValidationModel):
    value: int
```

Install `licanius` to validate Python records. Use `licanius[json]` for JSON or `licanius[arrow]` for Arrow.

[Installation guide](https://licanius.readthedocs.io/en/v0.13.0/docs/guide/INSTALL/) · [API reference](https://licanius.readthedocs.io/en/v0.13.0/docs/API/)
