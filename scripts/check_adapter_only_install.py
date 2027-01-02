"""Compile and validate a model from one adapter installed without the others.

Run in a fresh environment holding only ``licanius.api`` and the named adapter.
"""

from __future__ import annotations

import argparse
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from typing import Annotated

import licanius_api


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("adapter", choices=("records", "columns", "json", "arrow", "csv"))
    adapter = parser.parse_args().adapter
    others = {"records", "columns", "json", "arrow", "csv"} - {adapter}
    for name in (*(f"licanius.{other}" for other in sorted(others)), "licanius", "pyarrow"):
        try:
            version(name)
        except PackageNotFoundError:
            continue
        raise SystemExit(f"{name} must not be installed for the {adapter}-only check")

    module = import_module(f"licanius.{adapter}")
    import licanius.api as lc

    assert lc.ValidationModel is licanius_api.ValidationModel
    assert module.read is getattr(licanius_api, adapter).read

    class Order(lc.ValidationModel):
        order_id: int
        quantity: lc.Field = lc.Int64().where(lc.Gt(0))

    plan = lc.load_contract(lc.export_contract(Order.compile()))
    check_settings(lc, adapter)
    if adapter == "records":
        report = lc.records.read([{"order_id": 1, "quantity": 0}]).validate(plan)
    elif adapter == "columns":
        report = module.read({"order_id": [1], "quantity": [0]}).validate(plan)
    elif adapter == "csv":
        from io import BytesIO
        upload = BytesIO(b"1,0\r'2',3\r")
        reader = module.read_file(upload, header=["order_id", "quantity"], quotechar="'", allow_bare_cr=True)
        with reader.open_valid_rows(plan, coerce=True) as rows:
            assert list(rows) == [{"order_id": 2, "quantity": 3}]
            assert rows.rows_skipped == 1
            report = rows.report
        assert not upload.closed
        assert module.sniff(b"a,b\n1,2\n").delimiter == ","
        assert module.preview(b"a\tb\n", rows=1, **module.TSV).rows == [["a", "b"]]
        with module.read(b"order_id,quantity\n1,0\n").open_csv_events(plan, coerce=True) as events:
            rejected, = events
            assert rejected.kind == "rejected" and rejected.error_count == 1
        assert module.read(b"order_id,quantity\n1,0\n").validate(plan, coerce=True).errors == report.errors
    elif adapter == "json":
        report = lc.json.read(b'[{"order_id":1,"quantity":0}]').validate(plan)
    else:
        reader = lc.arrow.read(None)
        if not reader.check_support(plan).supported:
            raise SystemExit("the Arrow adapter rejected a supported model")
        print(f"{adapter}-only install compiled {plan!r}")
        return
    if [(e.row, e.field, e.code) for e in report.errors] != [(0, "quantity", "lower_bound")]:
        raise SystemExit(f"unexpected {adapter}-only report: {report!r}")
    print(f"{adapter}-only install validated {plan!r}")


def check_settings(lc: object, adapter: str) -> None:
    """Check constrained settings with the single installed adapter."""
    module = getattr(lc, adapter)

    class Tuned(module.Settings):  # type: ignore[misc]
        batch: Annotated[int, licanius_api.Gt(0)] = 1

    class ScalarSettings(licanius_api.BaseSettings):
        blob: Annotated[bytes, licanius_api.OneOf(b"yes", b"no")]
        text: Annotated[str, licanius_api.MinLength(1)]

    Tuned(batch=2)
    ScalarSettings(blob=b"yes", text="\x00" * 50_000)
    try:
        ScalarSettings(blob=b"maybe", text="a")
    except licanius_api.InvalidOptionError as error:
        if "not_in_set" not in str(error):
            raise
    else:
        raise SystemExit(f"{adapter}-only settings accepted an invalid bytes value")
    try:
        Tuned(batch=0)
    except lc.InvalidOptionError as error:  # type: ignore[attr-defined]
        if "lower_bound" not in str(error):
            raise
    else:
        raise SystemExit(f"{adapter}-only settings accepted a failing constraint")


if __name__ == "__main__":
    main()
