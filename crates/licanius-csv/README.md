# Licanius CSV reader

This optional Python adapter provides strict UTF-8 CSV validation, atomic normalization and filtering. It uses the Licanius Rust engine and the matching `licanius.api` interface. No pandas, Arrow or separate records installation is required.

```sh
python -m pip install --only-binary=:all: "licanius.csv==0.21.0"
```

With the facade, install `licanius[csv]==0.21.0`, use `import licanius as lc` and call `lc.csv.read`. The standalone example below needs only the adapter and its dependencies.

```python
import licanius.api as lc
import licanius.csv as csv_reader

class Order(lc.ValidationModel):
    order_id: int

source = csv_reader.read(b"order_id\n1\nbad\n")
with source.open_valid_csv(Order, coerce=True) as stream:
    assert stream.read() == b"order_id\n1\n"
    assert stream.rows_skipped == 1
    assert stream.report.error_count == 1
```

Strict validation keeps data cells as text. With conversion enabled, the stream still forwards the original bytes. Check the final report after EOF. A malformed document raises `CsvDocumentError` and can interrupt a stream after earlier output has been delivered.

[CSV guide](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/) · [Python API](https://licanius.readthedocs.io/en/v0.21.0/docs/API/#csv-reader)
