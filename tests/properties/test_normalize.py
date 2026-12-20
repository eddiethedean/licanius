import json
from copy import deepcopy
from typing import Annotated

import licanius as lc
import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from licanius.json import JsonFormat
from report_checks import check_paths


class Item(lc.ValidationModel, extra="ignore"):
    quantity: Annotated[int, lc.Alias("量", accept=("q",)), lc.Ge(0)]


class Receipt(lc.ValidationModel, extra="ignore"):
    items: Annotated[list[Item | None], lc.Alias("明細")]


def charge(value):
    if type(value) is list:
        return 64 + 8 * len(value) + sum(map(charge, value))
    if type(value) is dict:
        return 64 + sum(
            48 + len(key.encode()) + charge(item) for key, item in value.items()
        )
    return 32


@given(
    values=st.lists(st.none() | st.integers(-1, 4), min_size=1, max_size=6),
    coerce=st.booleans(),
    text=st.booleans(),
    names=st.sampled_from((None, "python", "alias")),
)
@example(values=[1, None, -1], coerce=True, text=True, names="alias")
@example(values=[1, None, 2], coerce=True, text=True, names=None)
def test_recursive_normalization_and_output_charges(values, coerce, text, names):
    items = [
        None if value is None else {"q": str(value) if text else value, "skip": True}
        for value in values
    ]
    source = [{"明細": items, "unused": "source"}]
    original = deepcopy(source)
    expected = [
        (
            0,
            ("items", i, "quantity"),
            "type_mismatch" if text and not coerce else "lower_bound",
            None,
        )
        for i, value in enumerate(values)
        if value is not None and (text and not coerce or value < 0)
    ]
    output_expected = [
        {
            "明細" if names == "alias" else "items": [
                None
                if value is None
                else {"量" if names == "alias" else "quantity": value}
                for value in values
            ]
        }
    ]
    kwargs = {"coerce": coerce}
    if names is not None:
        kwargs["names"] = names

    def factories():
        return (
            lambda: lc.records.read(source),
            lambda: lc.json.read(json.dumps(source).encode()),
            lambda: lc.records.read(
                [{"明細": json.dumps(items).encode()}], formats={"items": JsonFormat()}
            ),
        )

    for factory in factories():
        check_paths(factory().validate(Receipt, coerce=coerce), expected, 1, 100)
        report, output = factory().normalize(Receipt, **kwargs)
        check_paths(report, expected, 1, 100, operation="normalize")
        if expected:
            assert output is None
        else:
            assert output == output_expected
            cost = charge(output_expected)
            with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
                factory().normalize(Receipt, max_output_bytes=cost - 1, **kwargs)
            for limit in (cost, cost + 1):
                exact, projected = factory().normalize(
                    Receipt, max_output_bytes=limit, **kwargs
                )
                assert exact.valid and projected == output_expected
            if names == "alias":
                assert lc.records.read(output).validate(Receipt).valid
            output[0].clear()
        assert source == original


@given(st.lists(st.integers(0, 10), min_size=1, max_size=8))
def test_normalization_snapshots_reused_producer_row(values):
    shared = {"q": 0}

    def source():
        for value in values:
            shared["q"] = value
            yield shared

    report, output = lc.records.read(source()).normalize(Item)
    assert report.valid and output == [{"quantity": value} for value in values]
    assert len({id(row) for row in output}) == len(values)
    output[0]["quantity"] = -1
    assert shared == {"q": values[-1]}
    assert [row["quantity"] for row in output[1:]] == values[1:]
