"""Properties of inherited field projections across records and JSON."""

import json
from typing import Annotated

import licanius as lc
import pytest
from hypothesis import given
from hypothesis import strategies as st
from report_checks import check_paths


@given(
    lower=st.integers(-5, 5),
    values=st.lists(st.integers(-7, 7), min_size=1, max_size=5),
    cap=st.integers(0, 5),
    names=st.sampled_from(("python", "alias")),
)
def test_project_matches_field_assignment_and_independent_bounds(lower, values, cap, names):
    class Parent(lc.ValidationModel, extra="ignore"):
        head: int
        amount: Annotated[int, lc.Alias("value", accept=("V",))]
        note: Annotated[int, lc.Alias("detail", accept=("memo",))]
        tail: int

    class Projected(Parent, project={"note": lc.exclude(), "amount": lc.extend(lc.Ge(lower))}):
        pass

    class Assigned(Parent):
        amount = lc.extend(lc.Ge(lower))
        note = lc.exclude()

    rows = [
        {"head": i, "value" if i % 2 else "V": value, "memo": 12, "tail": i + 1}
        for i, value in enumerate(values)
    ]
    original = [row.copy() for row in rows]
    findings = [(i, ("amount",), "lower_bound", None) for i, value in enumerate(values) if value < lower]
    key = "amount" if names == "python" else "value"
    expected = None if findings else [
        {"head": i, key: value, "tail": i + 1} for i, value in enumerate(values)
    ]
    options = lc.ValidationOptions(max_errors=cap)
    for reader in (lc.records(rows), lc.json(json.dumps(rows).encode())):
        for model in (Projected, Assigned):
            assert model.compile().fields == ("head", "amount", "tail")
            report, output = reader.normalize(model, options=options, names=names)
            check_paths(report, findings, len(rows), cap, operation="normalize")
            assert output == expected
            if output is not None:
                assert all(tuple(row) == ("head", key, "tail") for row in output)
    assert rows == original
    assert Parent.compile().fields == ("head", "amount", "note", "tail")
    assert lc.records(rows).validate(Parent).valid


@given(
    bound=st.integers(1, 4),
    value=st.integers(-8, 8),
    choose_right=st.booleans(),
    policy=st.sampled_from((None, "ignore", "forbid")),
    spelling=st.sampled_from(("other", "R", "x")),
)
def test_project_ancestor_choice_survives_exclusion_and_restoration(bound, value, choose_right, policy, spelling):
    class Parent(lc.ValidationModel, extra="ignore"):
        first: int
        x: int
        last: int

    class Left(Parent):
        x: Annotated[int, lc.Alias("left"), lc.Ge(bound)]

    class Right(Parent):
        x: Annotated[int, lc.Alias("other", accept=("R",), allow_name=True), lc.Le(-bound)]

    branch = Right if choose_right else Left

    class Selected(Left, Right, project={"x": lc.extend(from_=branch)}):
        pass

    class Hidden(Selected, project={"x": lc.exclude(if_present=policy)}):
        pass

    class Restored(Hidden, project={"x": lc.extend(from_=Selected)}):
        pass

    key = spelling if choose_right else "left"
    row = {"first": 1, key: value, "last": 2}
    violation = value > -bound if choose_right else value < bound
    code = "upper_bound" if choose_right else "lower_bound"
    findings = [(0, ("x",), code, None)] if violation else []
    expected = None if violation else [{"first": 1, "other" if choose_right else "left": value, "last": 2}]
    for reader in (lc.records([row]), lc.json(json.dumps([row]).encode())):
        for model in (Selected, Restored):
            assert model.compile().fields == ("first", "x", "last")
            report, output = reader.normalize(model, names="alias")
            check_paths(report, findings, 1, 100, operation="normalize")
            assert output == expected
        assert Hidden.compile().fields == ("first", "last")
        report, output = reader.normalize(Hidden)
        hidden_findings = [(0, (), "extra_field", None)] if policy == "forbid" else []
        check_paths(report, hidden_findings, 1, 100, operation="normalize")
        assert output == (None if hidden_findings else [{"first": 1, "last": 2}])


@given(name=st.sampled_from(("note", "detail", "memo")))
def test_project_excluded_field_reserves_every_spelling(name):
    class Parent(lc.ValidationModel):
        keep: int
        note: Annotated[int, lc.Alias("detail", accept=("memo",))]

    class Projected(Parent, project={"note": lc.exclude(if_present="ignore")}):
        pass

    class Collision(Projected):
        replacement: lc.Field = lc.Int64().alias(name)

    def rows():
        pytest.fail("alias collision acquired the source")
        yield

    with pytest.raises(lc.SchemaError, match="reserved by both"):
        lc.records(rows()).validate(Collision)
