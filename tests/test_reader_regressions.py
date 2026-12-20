"""Reader regressions for capped diagnostics and input-limit precedence."""

import json
from typing import Annotated

import licanius as lc
import pytest
from licanius.json import JsonFormat


class Item(lc.ValidationModel):
    x: Annotated[int, lc.Alias("X", accept=("x2",))]


class Outer(lc.ValidationModel):
    items: list[Item]


@pytest.mark.parametrize("operation", ["validate", "normalize"])
def test_invalid_keys_neither_replace_aliased_values_nor_run_key_methods(operation):
    class Key(str):
        armed = False

        def __hash__(self):
            if self.armed:
                pytest.fail("reader hashed an invalid key")
            return str.__hash__(self)

        def __eq__(self, other):
            if self.armed:
                pytest.fail("reader compared an invalid key")
            return str.__eq__(self, other)

    key = Key("x")
    row = {"items": [{key: 99, "X": "bad", "extra": 0}]}
    key.armed = True
    reader = lc.records.read_one(row)
    result = getattr(reader, operation)(
        Outer, options=lc.ValidationOptions(summarize=True)
    )
    if operation == "normalize":
        report, output = result
        assert output is None
    else:
        report = result
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("type_mismatch", ("items", 0, "x")),
        ("invalid_key", ("items", 0)),
        ("extra_field", ("items", 0)),
    ]
    assert report.errors[1].source_name is None
    assert {(group.code, group.count) for group in report.failure_summary} == {
        ("type_mismatch", 1),
        ("invalid_key", 1),
        ("extra_field", 1),
    }
    assert next(iter(row["items"][0])) is key


@pytest.mark.parametrize("use_native", [False, True])
def test_clipped_diagnostic_checks_location_before_publishing(monkeypatch, use_native):
    from licanius_api import _execution, _providers

    schema = Outer.compile()
    lc.records.read([]).validate(schema)
    if use_native:
        assert _providers._native_diagnostic("check_validation_wire") is not None
    else:
        monkeypatch.setattr(_providers, "_native_diagnostic", lambda name: None)
    publish = _execution.prepare_validation_report(
        _execution.Translator(schema._binding, "canonical"), 1, 1, 1024
    )

    def report(code, display, location):
        name, argument = ("alien", False) if code == "extra_field" else ("items", None)
        issue = (0, 0, name, code, display, True, None, argument, location)
        return publish(("data", 1, 1, (issue,), 8, (("report", 8),), 1, (), None))

    assert report("missing_field", ("items", 0), (-1, 0, -1)).errors[0].path == (
        "items",
        0,
        "x",
    )
    extra = report("extra_field", ("items", 0), (-1, 0)).errors[0]
    assert (extra.path, extra.source_name) == (("items", 0), "alien")

    for code, display, location in (
        ("missing_field", ("items", 0), ()),
        ("missing_field", ("items", 0), (0, -1)),
        ("missing_field", ("items", 0), (-1, 0)),
        ("missing_field", ("items", 0), (-1, 0, -2)),
        ("missing_field", ("items", 0), (-1, 1, -1)),
        ("missing_field", None, (-1, 0, -1)),
        ("extra_field", ("items", 0, "alien"), (-1, 0, -1)),
        ("extra_field", ("items", 0, "alien"), (-1, 1)),
    ):
        with pytest.raises(lc.AdapterProtocolError):
            report(code, display, location)


@pytest.mark.parametrize("adapter", ["record", "records", "json"])
@pytest.mark.parametrize("operation", ["validate", "normalize"])
def test_nested_alias_conflict_precedes_extra_field(adapter, operation):
    row = {"items": [{"X": 1, "x2": 2, "extra": 3}]}

    def run(cap):
        if adapter == "json":
            reader = lc.json.read(json.dumps([row]).encode())
        elif adapter == "records":
            reader = lc.records.read(iter([row]))
        else:
            reader = lc.records.read_one(row)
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


@pytest.mark.parametrize("operation", ["validate", "normalize"])
@pytest.mark.parametrize(
    ("model", "row", "expected"),
    [
        (
            Item,
            {"X": 1, "x2": 2, 0: 3},
            [("duplicate_field", ("x",)), ("invalid_key", ())],
        ),
        (
            Outer,
            {"items": [{"X": 1, "x2": 2, 0: 3}]},
            [("duplicate_field", ("items", 0, "x")), ("invalid_key", ("items", 0))],
        ),
        (
            Outer,
            {"items": [{"X": 1, "\ud800": 3}, {"X": 1, "x2": 2}]},
            [("extra_field", ("items", 0)), ("duplicate_field", ("items", 1, "x"))],
        ),
    ],
)
def test_alias_reports_keep_native_key_order(operation, model, row, expected):
    reports = []
    for cap in (0, 1, 2):
        reader = lc.records.read(iter([row]))
        result = getattr(reader, operation)(
            model, options=lc.ValidationOptions(max_errors=cap)
        )
        if operation == "normalize":
            report, output = result
            assert output is None
        else:
            report = result
        assert report.error_count == 2
        assert [(issue.code, issue.path) for issue in report.errors] == expected[:cap]
        reports.append(report)
    assert reports[1].errors == reports[2].errors[:1]
    if expected[0][0] == "extra_field":
        issue = reports[2].errors[0]
        assert issue.path_truncated
        assert issue.source_name is None


class IgnoreExtras(lc.ValidationModel, extra="ignore"):
    x: int


@pytest.mark.parametrize("operation", ["validate", "normalize"])
@pytest.mark.parametrize("as_json", [False, True])
def test_clipped_missing_path_identifies_the_exact_field_and_item(operation, as_json):
    long_name = "products_" + "x" * 250
    model = type(
        "LongBasket",
        (lc.ValidationModel,),
        {"__annotations__": {long_name: list[Item]}},
    )
    row = {long_name: [{}, {"X": 1, "x2": 2}]}
    for cap in (1, 2):
        reader = lc.json.read(json.dumps([row]).encode()) if as_json else lc.records.read_one(row)
        result = getattr(reader, operation)(
            model, options=lc.ValidationOptions(max_errors=cap)
        )
        report = result[0] if operation == "normalize" else result
        assert report.error_count == 2
        assert [issue.code for issue in report.errors] == [
            "missing_field",
            "duplicate_field",
        ][:cap]
        assert all(issue.path_truncated for issue in report.errors)


@pytest.mark.parametrize("operation", ["validate", "normalize"])
@pytest.mark.parametrize("excess", [b"n]", b'{"x":2,"x":3}]'])
def test_json_row_limit_precedes_errors_in_excess_element(operation, excess):
    reader = lc.json.read(b'[{"x":1},' + excess, max_rows=1)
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

    reader = lc.records.read(
        rows if as_list else source(), formats={"items": JsonFormat()}, max_rows=limit
    )
    with pytest.raises(lc.LimitExceededError) as caught:
        getattr(reader, operation)(Outer)
    assert (caught.value.limit_name, caught.value.limit) == ("max_rows", limit)
    if not as_list:
        assert pulls == list(range(limit + 1))
        assert reader.exhausted
