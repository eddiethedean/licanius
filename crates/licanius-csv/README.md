# Licanius CSV reader

This optional Python adapter provides strict UTF-8 CSV validation, atomic normalization and filtering. It uses the Licanius Rust engine and the matching `licanius.api` interface. No pandas, Arrow or separate records installation is required.

```python
import licanius.api as lc

class Order(lc.ValidationModel):
    order_id: int

source = lc.csv.read(b"order_id\n1\nbad\n")
with source.open_valid_csv(Order, coerce=True) as stream:
    assert stream.read() == b"order_id\n1\n"
    assert stream.rows_skipped == 1
```

Strict validation keeps data cells as text. With conversion enabled, the stream still forwards the original bytes. Check the final report after EOF. A malformed document raises `CsvDocumentError` and can interrupt a stream after earlier output has been delivered.

[Reader contract](https://licanius.readthedocs.io/en/v0.20.0/docs/READERS/) · [CSV plan](https://licanius.readthedocs.io/en/v0.20.0/docs/phases/csv-reader/)
