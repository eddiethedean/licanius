import json
from typing import Annotated

import licanius as lc
import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from order_cases import caps
from report_checks import check_paths


class Restricted(lc.ValidationModel, extra="ignore"):
    quantity: Annotated[int, lc.Alias("qty.main", accept=("Q",)), lc.Ge(0)]
    hide: Annotated[int, lc.Alias("old")]
    last: int


class Flexible(Restricted):
    quantity: Annotated[
        int, lc.Alias("qty.main", accept=("Q",), allow_name=True), lc.Ge(0)
    ]


class Projected(Flexible):
    hide = lc.exclude(if_present="ignore")


class Restored(Projected):
    hide = lc.extend(from_=Restricted)


@given(
    model=st.sampled_from((Restricted, Flexible, Projected, Restored)),
    spellings=st.lists(
        st.sampled_from(("qty.main", "Q", "quantity", "unknown")), unique=True
    ),
    value=st.integers(-2, 2),
    data=st.data(),
)
@example(model=Restricted, spellings=["qty.main", "quantity"], value=-1, data=None)
@example(model=Restored, spellings=["Q", "qty.main"], value=-1, data=None)
def test_alias_conflict_and_inherited_order(model, spellings, value, data):
    row = {"last": 3, "old": 2} | dict.fromkeys(spellings, value)
    accepted = {"qty.main", "Q"} | ({"quantity"} if model is not Restricted else set())
    matches = accepted.intersection(spellings)
    if model is Restricted and "quantity" in spellings:
        code = "forbidden_name"
    elif len(matches) > 1:
        code = "duplicate_field"
    elif not matches:
        code = "missing_field"
    else:
        code = "lower_bound" if value < 0 else None
    expected = [(0, ("quantity",), code, None)] if code else []
    for cap in caps(data, len(expected)) if data is not None else (0, 1, 2):
        for reader in (lc.records([row]), lc.json(json.dumps([row]).encode())):
            options = lc.ValidationOptions(max_errors=cap)
            check_paths(reader.validate(model, options=options), expected, 1, cap)
            report, output = reader.normalize(model, names="alias", options=options)
            check_paths(report, expected, 1, cap, operation="normalize")
            if code:
                assert output is None
            else:
                fields = {"qty.main": value, "old": 2, "last": 3}
                if model is Projected:
                    del fields["old"]
                assert list(output[0].items()) == list(fields.items())
                assert lc.records(output).validate(model).valid


@given(length=st.integers(300, 450), prefix=st.sampled_from(("é", "🌱", "a.\n")))
def test_long_source_names_remain_bounded(length, prefix):
    name = prefix * length
    secret = 193845773188325

    class Row(lc.ValidationModel):
        value: int

    for reader in (
        lc.records([{"value": 1, name: secret}]),
        lc.json(json.dumps([{"value": 1, name: secret}]).encode()),
    ):
        report = reader.validate(Row)
        check_paths(report, [(0, (), "extra_field", None)], 1, 100)
        issue = report.errors[0]
        assert len(issue.source_name.encode()) <= 256
        assert len(issue.message.encode()) <= 1024
        assert str(secret) not in issue.message


@given(name=st.sampled_from(("qty.main", "Q", "quantity", "old", "hide")))
def test_inherited_spelling_collision_is_preflight(name):
    class Collision(Projected):
        other: Annotated[int, lc.Alias(name)]

    def source():
        raise AssertionError("invalid schema consumed source")
        yield

    with pytest.raises(lc.SchemaError):
        lc.records(source()).validate(Collision)
