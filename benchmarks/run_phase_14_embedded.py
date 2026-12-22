"""Check embedded JSON workspace boundaries on installed 0.14 wheels."""

from dataclasses import replace
from itertools import product
import json

import licanius as lc


class Cell(lc.ValidationModel):
    amount: lc.PositiveInt


class Model(lc.ValidationModel):
    cell: lc.Field = lc.Struct(Cell).format(lc.json.JsonFormat())


def main() -> None:
    results = []
    for operation, size in product(("validate", "normalize"), (12, 10_000)):
        cells = [b'{"amount":1}'.ljust(size), b'{"amount":2}'.ljust(size)]
        opts = lc.ValidationOptions(max_errors=100)
        measurements = {}
        readers = {
            "records": lc.records.read([{"cell": cell} for cell in cells]),
            "columns": lc.columns.read({"cell": cells}),
        }
        for kind, reader in readers.items():
            call = getattr(reader, operation)
            result = call(Model, options=opts)
            report = result[0] if operation == "normalize" else result
            assert report.valid and report.rows_examined == 2 and report.error_count == 0
            if operation == "normalize":
                expected = [{"cell": {"amount": 1}}, {"cell": {"amount": 2}}] if kind == "records" else {
                    "cell": [{"amount": 1}, {"amount": 2}],
                }
                assert result[1] == expected
            required = report.workspace.managed_bytes
            categories = dict(report.workspace.categories)
            assert reader.estimate_workspace(Model, operation=operation, options=opts).required_bytes is None
            exact = call(Model, options=replace(opts, max_workspace_bytes=required))
            exact_report = exact[0] if operation == "normalize" else exact
            assert exact_report.valid and exact_report.workspace.managed_bytes == required
            try:
                call(Model, options=replace(opts, max_workspace_bytes=required - 1))
            except lc.MemoryBudgetError as error:
                assert error.required_bytes == required
            else:
                raise AssertionError("one byte short must raise")
            measurements[kind] = {"managed_bytes": required, "managed_categories": categories}
        cols, rec = (measurements[k] for k in ("columns", "records"))
        assert cols["managed_categories"]["embedded_json"] == rec["managed_categories"]["embedded_json"]
        assert cols["managed_bytes"] <= rec["managed_bytes"] + (224 + 8) + (160 + 104)
        results.append({"operation": operation, "payload_bytes_per_cell": size, "exact_fit": True,
                        "one_byte_short_rejected": True, **measurements})
    print(json.dumps({
        "fixture": "Two JSON byte strings encoding amount 1 and 2, space-padded to the recorded size.",
        "cap": 100, "summarize": False, "coerce": False, "observations": results,
    }))


if __name__ == "__main__":
    main()
