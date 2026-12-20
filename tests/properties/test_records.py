import re
from typing import Annotated

import licanius as lc
from hypothesis import event, example, given
from hypothesis import strategies as st
from order_cases import caps
from report_checks import check_paths, check_summary


class Pair(lc.ValidationModel):
    value: Annotated[int, lc.Ge(0)]
    y: bool


class Scalar(lc.ValidationModel):
    x: Annotated[int, lc.Ge(0)]


class Positive(lc.ValidationModel):
    x: Annotated[int, lc.Ge(1)]


def scalar(value, coerce, minimum):
    if coerce:
        if type(value) is float and value.is_integer():
            value = int(value)
        elif type(value) is str:
            if not re.fullmatch(r"[+-]?[0-9]+", value):
                return "invalid_token", None
            value = int(value)
    if value is None:
        return "null_not_allowed", None
    if type(value) is not int:
        return "type_mismatch", None
    if not -(2**63) <= value < 2**63:
        return "out_of_range", None
    return ("lower_bound", None) if value < minimum else (None, value)


def pair_findings(row):
    for key in ("value", "y"):
        if key not in row:
            yield (key,), "missing_field"
        elif key == "value":
            code, _ = scalar(row[key], False, 0)
            if code:
                yield (key,), code
        elif type(row[key]) is not bool:
            yield (key,), "type_mismatch"
    for key in row.keys() - {"value", "y"}:
        yield (), "extra_field"


EDITS = st.sampled_from(
    (
        {"y": True, "x": 0},
        {"x": -1, "y": 1},
        {"y": True},
        {"x": 0, "y": False, "extra": 5},
        {"x": True, "y": False},
    )
)


@given(
    prefix=st.integers(0, 20),
    edits=st.lists(EDITS, min_size=1, max_size=2),
    tail=st.integers(0, 8),
    data=st.data(),
)
@example(prefix=1023, edits=[{"x": -1, "y": 1}, {"y": True}], tail=1, data=None)
def test_ordered_record_fallback(prefix, edits, tail, data):
    good = {"value": 0, "y": True}
    # Decode a longer key on each edit so lookups also cover equal distinct strings.
    changed = [
        {b"value".decode() if key == "x" else key: val for key, val in row.items()}
        for row in edits
    ]
    rows = [good] * prefix + changed + [good] * tail
    expected = [
        (i, path, code, None)
        for i, row in enumerate(rows)
        for path, code in pair_findings(row)
    ]
    if tail:
        event("fallback followed by a valid tail")
    for cap in caps(data, len(expected)) if data is not None else (0, 2, 10):
        for source in (rows, iter(rows)):
            report = lc.records.read(source).validate(
                Pair, options=lc.ValidationOptions(max_errors=cap, summarize=True)
            )
            check_paths(report, expected, len(rows), cap, summarize=True)
            fields = {"value": 0, "y": 1}
            check_summary(
                report,
                (
                    (fields[path[0]] if path else None, code)
                    for _, path, code, _ in expected
                ),
            )
    for row in changed:
        single = [(0, path, code, None) for path, code in pair_findings(row)]
        check_paths(lc.records.read_one(row).validate(Pair), single, 1, 100)


VALUES = st.sampled_from((True, False, 0.0, 1.0, -1, 2, 2**65, "1", "-1", "bad", None))


@given(length=st.integers(1, 25), value=VALUES, coerce=st.booleans(), data=st.data())
@example(length=1024, value=True, coerce=False, data=None)
@example(length=8192, value="1", coerce=True, data=None)
@example(length=12288, value=2, coerce=False, data=None)
def test_scalar_run_rechecks_type_and_rule(length, value, coerce, data):
    prefix = [{"x": 1}] * length
    rows = prefix + [{"x": value}, {"x": 0}, {"x": 2}]
    for minimum, model in ((0, Scalar), (1, Positive)):
        plan = model.compile()
        outcomes = [scalar(row["x"], coerce, minimum) for row in rows]
        expected = [
            (i, ("x",), code, None) for i, (code, _) in enumerate(outcomes) if code
        ]
        for cap in caps(data, len(expected)) if data is not None else (0, 3):
            options = lc.ValidationOptions(max_errors=cap)
            for source in (rows, iter(rows)):
                check_paths(
                    lc.records.read(source).validate(plan, coerce=coerce, options=options),
                    expected,
                    len(rows),
                    cap,
                )
        report, output = lc.records.read(rows).normalize(plan, coerce=coerce)
        check_paths(report, expected, len(rows), 100, operation="normalize")
        if expected:
            assert output is None
        else:
            assert output == [{"x": value} for _, value in outcomes]
            assert all(type(row["x"]) is int for row in output)
            assert len({id(row) for row in output}) == len(rows)
            assert output[0] is not rows[0]
