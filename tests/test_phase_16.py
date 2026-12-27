"""Independent expectations for exact JSON groups at every sample cap."""
import dataclasses
from typing import Annotated

import pytest
import licanius as lc

pytest.importorskip("licanius_json")


class Pair(lc.ValidationModel):
    x: Annotated[lc.Int32, lc.Alias("X", accept=("alt",)), lc.Ge(1)]
    y: lc.Int32


class Container(lc.ValidationModel):
    pairs: Annotated[list[Pair], lc.Alias("P", accept=("more",))]


@pytest.mark.parametrize("cap", [0, 1, 2, 5, 100])
@pytest.mark.parametrize("operation", ["validate", "normalize"])
@pytest.mark.parametrize(("schema", "data", "findings"), [
    (Pair, b'[{"y":"bad","X":0,"alt":1},{"X":0,"y":2},{"X":1,"x":2,"alt":3,"y":4}]', [
        (0, "x", "duplicate_field"), (0, "y", "type_mismatch"),
        (1, "x", "lower_bound"), (2, "x", "forbidden_name"),
    ]),
    (Container, b'[{"P":[{"X":0,"other":1}],"more":[]},{"P":[{"X":0,"alt":2,"y":1}]}]', [
        (0, "pairs", "duplicate_field"), (1, "pairs", "duplicate_field"),
    ]),
    (Container, b'[{"P":[]}]', []),
])
def test_json_groups(cap, operation, schema, data, findings):
    reader = lc.json.read(data)
    plan = lc.load_contract(lc.export_contract(schema.compile()))
    opts = lc.ValidationOptions(summarize=True, max_errors=cap)
    estimate = reader.estimate_workspace(plan, operation=operation, options=opts)
    required = estimate.required_bytes
    assert required and dict(estimate.categories)["failure_summary"] > 0
    run = getattr(reader, operation)
    with pytest.raises(lc.MemoryBudgetError):
        run(plan, options=dataclasses.replace(opts, max_workspace_bytes=required - 1))
    result = run(plan, options=dataclasses.replace(opts, max_workspace_bytes=required))
    if operation == "normalize":
        result, output = result
        assert output == (None if findings else [{"pairs": []}])
    assert result.workspace.managed_bytes == required
    assert result.error_count == len(findings)
    assert [(e.row, e.field, e.code) for e in result.errors] == findings[:cap]
    expected = {}
    for _, field, code in findings:
        expected[field, code] = expected.get((field, code), 0) + 1
    assert [(g.field, g.code, g.count) for g in result.failure_summary] == [
        (field, code, count) for (field, code), count in sorted(expected.items())
    ]


def test_flat_json_summary_and_duplicate_decoded_keys():
    class Row(lc.ValidationModel):
        x: lc.Int32

    opts = lc.ValidationOptions(max_errors=0, summarize=True)
    data = b'[{"x":1.0,"a":1,"b":2},{"x":1.0},false]'
    report, output = lc.json.read(data).normalize(Row, options=opts)
    assert output is None and report.errors == () and report.error_count == 5
    assert [(g.field, g.code, g.count) for g in report.failure_summary] == [
        ("x", "type_mismatch", 2), (None, "extra_field", 2), (None, "invalid_row", 1),
    ]
    with pytest.raises(lc.JsonDocumentError):
        lc.json.read(br'[{"X":0,"\u0058":1}]').validate(Pair, options=opts)


@pytest.mark.parametrize("coerce", [False, True])
def test_iterator_projects_before_reuse_and_charges_each_value(coerce):
    class Order(lc.ValidationModel):
        order_id: Annotated[lc.UInt64, lc.Alias("id")]

    pulls = []

    def source():
        row = {}
        for value in [2**53, 2**53 + 1]:
            pulls.append(value)
            row["id"] = str(value) if coerce else value
            yield row

    with pytest.raises(lc.LimitExceededError):
        lc.records.read(source()).normalize(Order, coerce=coerce, max_output_bytes=223)
    assert pulls == [2**53]
    report, output = lc.records.read(source()).normalize(Order, coerce=coerce, max_output_bytes=384)
    assert report.valid and output == [{"order_id": 2**53}, {"order_id": 2**53 + 1}]
    assert output[0] is not output[1]
