"""Compile and validate a model from one adapter installed without the others.

Run in a fresh environment holding only ``licanius-api`` and the named adapter.
"""

from __future__ import annotations

import argparse
import importlib.util


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("adapter", choices=("records", "json", "arrow"))
    adapter = parser.parse_args().adapter
    others = {"records", "json", "arrow"} - {adapter}
    for name in (*(f"licanius_{other}" for other in sorted(others)), "licanius", "pyarrow"):
        if importlib.util.find_spec(name) is not None:
            raise SystemExit(f"{name} must not be installed for the {adapter}-only check")

    import licanius_api as lc

    class Order(lc.ValidationModel):
        order_id: int
        quantity: lc.Field = lc.Int64().where(lc.Gt(0))

    plan = Order.compile()
    if adapter == "records":
        import licanius_records

        report = licanius_records.records([{"order_id": 1, "quantity": 0}]).validate(plan)
    elif adapter == "json":
        import licanius_json

        report = licanius_json.json(b'[{"order_id":1,"quantity":0}]').validate(plan)
    else:
        import licanius_arrow

        reader = licanius_arrow.arrow(None)
        if not reader.check_support(plan).supported:
            raise SystemExit("the Arrow adapter rejected a supported model")
        print(f"{adapter}-only install compiled {plan!r}")
        return
    if [(e.row, e.field, e.code) for e in report.errors] != [(0, "quantity", "lower_bound")]:
        raise SystemExit(f"unexpected {adapter}-only report: {report!r}")
    print(f"{adapter}-only install validated {plan!r}")


if __name__ == "__main__":
    main()
