"""Verify the original C6 total-workspace ceiling on installed wheels."""

from dataclasses import replace
from itertools import product
import json

import licanius as lc


class Item(lc.ValidationModel):
    x: int
    y: int
    z: int


def check(kind, width):
    fields = {f"f{i}": int for i in range(width)}
    if kind == "nested":
        fields["f0"] = list[Item]
    model = type("Probe", (lc.ValidationModel,), {"__annotations__": fields})
    predicates = ()
    if kind == "predicate":
        predicates = (lc.RowPredicate("range", lc.Compare(lc.FieldRef("f0"), "<=", lc.FieldRef("f1"))),)
    schema = model.compile(predicates=predicates)
    expected = dict.fromkeys(fields, 1)
    if kind == "nested":
        expected["f0"] = [{"x": 1, "y": 1, "z": 1}]
    for coerce in (False, True):
        cell = "1" if coerce else 1
        row = dict.fromkeys(fields, cell)
        if kind == "nested":
            row["f0"] = [{"x": cell, "y": cell, "z": cell}]
        rows = [row, row]
        data = {name: [row[name]] * 2 for name in reversed(fields)}
        records = lc.records.read(rows)
        columns = lc.columns.read(data)
        for op, cap, summary in product(("validate", "normalize"), (0, 1, 10, 100), (False, True)):
            options = lc.ValidationOptions(max_errors=cap, summarize=summary)
            sizes = {}
            for name, reader in (("records", records), ("columns", columns)):
                estimate = reader.estimate_workspace(schema, operation=op, options=options, coerce=coerce)
                limit = estimate.required_bytes
                assert limit is not None
                call = getattr(reader, op)
                result = call(schema, options=replace(options, max_workspace_bytes=limit), coerce=coerce)
                if op == "normalize":
                    report, output = result
                    if name == "columns":
                        assert list(output) == list(fields)
                        assert all(output[key] == [value, value] for key, value in expected.items())
                    else:
                        assert output == [expected, expected]
                else:
                    report = result
                assert report.valid and report.rows_examined == 2 and report.error_count == 0
                assert report.workspace.managed_bytes == limit == sum(n for _, n in report.workspace.categories)
                try:
                    call(schema, options=replace(options, max_workspace_bytes=limit - 1), coerce=coerce)
                except lc.MemoryBudgetError as error:
                    assert error.required_bytes == limit
                else:
                    raise AssertionError(f"{name} accepted one byte short")
                sizes[name] = limit
            assert sizes["columns"] <= sizes["records"], (kind, width, op, cap, coerce, summary, sizes)
            yield [kind, width, op, cap, coerce, summary, sizes["records"], sizes["columns"]]


if __name__ == "__main__":
    results = []
    for kind, widths in (
        ("flat", (1, 15, 37, 196, 398, 500, 2047)),
        ("nested", (1, 7, 500)),
        ("predicate", (2, 500)),
    ):
        for width in widths:
            results.extend(check(kind, width))
    print(json.dumps({
        "rows": 2, "exact_fit": True, "one_byte_short_rejected": True,
        "fields": ["schema", "width", "operation", "cap", "coerce", "summarize", "records_bytes", "columns_bytes"],
        "observations": results,
    }))
