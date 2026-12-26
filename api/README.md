# licanius.api

The [0.16.0 release guide](https://github.com/eddiethedean/licanius/blob/dbb7c617b97c4b6982fc200dc312c29b5fb4756b/docs/releases/0.16.0.md) covers `licanius.api==0.16.0`. The registry command below installs 0.15.0.

Shared Python model definitions, settings, reader protocols, and validation reports for Licanius. The `licanius` package and the native records, columns, JSON, and Arrow adapters install the matching version of `licanius.api` automatically.

Install `licanius.api` on its own to define models without a native runtime. Import `licanius.api as lc` for shared declarations, readers and report types. Install a native adapter to compile schemas, load portable contracts or run reader operations.

```sh
python -m pip install --only-binary=:all: "licanius.api==0.15.0"
```

```python
from licanius.api import ValidationModel


class Reading(ValidationModel):
    value: int
```

Install a standalone adapter such as `licanius.records` or `licanius.columns`, or use `licanius` for both. The facade extras `licanius[json]` and `licanius[arrow]` add their corresponding adapters.

[Installation guide](https://licanius.readthedocs.io/en/v0.15.0/docs/guide/INSTALL/) · [API reference](https://licanius.readthedocs.io/en/v0.15.0/docs/API/)
