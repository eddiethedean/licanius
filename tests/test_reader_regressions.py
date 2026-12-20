"""Reader regressions for capped diagnostics and input-limit precedence."""

import json
from typing import Annotated

import licanius as lc
import pytest
from licanius_json import JsonFormat


class Item(lc.ValidationModel):
    x: Annotated[int, lc.Alias("X", accept=("x2",))]


class Outer(lc.ValidationModel):
    items: list[Item]


@pytest.mark.parametrize("adapter", ["record", "records", "json"])
@pytest.mark.parametrize("operation", ["validate", "normalize"])
def test_nested_alias_conflict_precedes_extra_field(adapter, operation):
    row = {"items": [{"X": 1, "x2": 2, "extra": 3}]}

    def run(cap):
        if adapter == "json":
            reader = lc.json(json.dumps([row]).encode())
        elif adapter == "records":
            reader = lc.records(iter([row]))
        else:
            reader = lc.record(row)
        result = getattr(reader, operation)(
            Outer, options=lc.ValidationOptions(max_errors=cap)
        )
        if operation == "normalize":
            report, output = result
            assert output is None
            return report
        return result

    small, large = run(1), run(2)
    assert small.error_count == large.error_count == 2
    assert [(e.code, e.path) for e in large.errors] == [
        ("duplicate_field", ("items", 0, "x")),
        ("extra_field", ("items", 0)),
    ]
    assert small.errors == large.errors[:1]


class IgnoreExtras(lc.ValidationModel, extra="ignore"):
    x: int


@pytest.mark.parametrize("operation", ["validate", "normalize"])
@pytest.mark.parametrize("excess", [b"n]", b'{"x":2,"x":3}]'])
def test_json_row_limit_precedes_errors_in_excess_element(operation, excess):
    reader = lc.json(b'[{"x":1},' + excess, max_rows=1)
    with pytest.raises(lc.LimitExceededError) as caught:
        getattr(reader, operation)(IgnoreExtras)
    assert (caught.value.limit_name, caught.value.limit) == ("max_rows", 1)


@pytest.mark.parametrize("operation", ["validate", "normalize"])
@pytest.mark.parametrize("limit", [0, 1])
@pytest.mark.parametrize("as_list", [False, True])
def test_records_limit_does_not_decode_excess_item(operation, limit, as_list):
    pulls = []
    rows = [{"items": "[]"}] * limit + [{"items": "[" * 2000 + "]" * 2000}]

    def source():
        for i, row in enumerate(rows):
            pulls.append(i)
            yield row
        pytest.fail("pulled more than one excess row")

    reader = lc.records(
        rows if as_list else source(), formats={"items": JsonFormat()}, max_rows=limit
    )
    with pytest.raises(lc.LimitExceededError) as caught:
        getattr(reader, operation)(Outer)
    assert (caught.value.limit_name, caught.value.limit) == ("max_rows", limit)
    if not as_list:
        assert pulls == list(range(limit + 1))
        assert reader.exhausted
