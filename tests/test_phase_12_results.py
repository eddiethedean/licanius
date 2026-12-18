"""The common result contract rejects malformed adapter data."""

import pickle
import sys

import licanius as lc
import pytest
from licanius._adapter_protocol import Unsupported
from licanius._adapter_results import (
    normalized_from_payload,
    report_from_payload,
    unsupported_report,
)


def payload(count=1, cap=1):
    issue = (0, 0, "qty", "lower_bound")
    return {
        "rows_examined": 1,
        "error_count": count,
        "errors": (issue,) * min(count, cap),
        "managed_bytes": 512,
        "capacities": (("report", 512),),
        "requested_workers": 1,
        "effective_workers": 1,
        "simd_backends": (),
        "failure_summary": ((0, "qty", "lower_bound", count),) if count else (),
    }


def test_supported_and_unsupported_results_share_report_class():
    good = report_from_payload(payload(0), 1)
    bad = report_from_payload(payload(cap=0), 0)
    unsupported = unsupported_report("records", "validate", Unsupported("ordered_dataset"))
    assert type(good) is type(bad) is type(unsupported) is lc.ValidationReport
    assert (good.status, bad.status, unsupported.status) == ("valid", "invalid", "unsupported")
    assert good.raise_for_errors() is None
    assert bad.error_count == 1 and bad.errors == () and bad.truncated
    with pytest.raises(lc.ValidationError) as error:
        bad.raise_for_errors()
    assert error.value.report is bad
    with pytest.raises(lc.UnsupportedOperationError) as error:
        unsupported.raise_for_errors()
    assert isinstance(error.value, lc.UnsupportedInputError)
    assert pickle.loads(pickle.dumps(error.value)).report == unsupported
    assert unsupported.error_count is None and unsupported.rows_examined == 0
    assert not unsupported.valid and not unsupported.truncated
    assert unsupported.errors == () and unsupported.failure_summary is None
    assert unsupported.managed_bytes == 0 and unsupported.effective_workers == 0


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("status", "unrecognized"),
        ("error_count", True),
        ("rows_examined", 0),
        ("error_count", 2**64),
        ("errors", ()),
        ("failure_summary", ((0, "qty", "lower_bound", 2),)),
        ("capacities", (("report", -1),)),
        ("simd_backends", ("unsupported",)),
    ],
)
@pytest.mark.parametrize("compact", [False, True])
def test_bad_counts_shape_and_detail_cap_fail(key, value, compact):
    case = payload()
    case[key] = value
    with pytest.raises(TypeError, match="invalid adapter report"):
        report_from_payload(tuple(case.values()) if compact else case, 1)


def test_compact_report_with_and_without_native_checker(monkeypatch):
    import licanius_records

    case = payload()
    expected = report_from_payload(case, 1)
    assert report_from_payload(tuple(case.values()), 1) == expected
    with monkeypatch.context() as patch:
        patch.delitem(sys.modules, licanius_records.__name__)
        assert report_from_payload(tuple(case.values()), 1) == expected

    field, = case["errors"]
    case["errors"] = ((*field, (), False, None, None),)
    with pytest.raises(TypeError, match="issue coordinates"):
        report_from_payload(tuple(case.values()), 1)
    with monkeypatch.context() as patch:
        patch.delitem(sys.modules, licanius_records.__name__)
        with pytest.raises(TypeError, match="issue coordinates"):
            report_from_payload(tuple(case.values()), 1)


def test_detail_text_and_typed_path_are_bounded():
    case = payload()
    item, = case["errors"]
    case["errors"] = ((*item, ("products", 4, "qty"), True),)
    report = report_from_payload(case, 1)
    assert report.errors[0].path == ("products", 4, "qty")
    assert report.errors[0].path_truncated
    case["errors"] = ((*item, ("é" * 129,), False),)
    with pytest.raises(TypeError, match="issue coordinates"):
        report_from_payload(case, 1)
    with pytest.raises(TypeError, match="unsupported reason"):
        unsupported_report("arrow", "validate", Unsupported("x" * 100))


def test_normalization_does_not_expose_partial_output():
    good = [{"qty": 1}]
    assert normalized_from_payload((payload(0), good), 1)[1] is good
    assert normalized_from_payload((payload(), None), 1)[1] is None
    with pytest.raises(TypeError, match="normalization output"):
        normalized_from_payload((payload(), good), 1)



def test_empty_keys_and_declared_rule_ids_are_preserved():
    case = payload()
    case["errors"] = ((0, 0, "", "lower_bound", ("",), False, None, "order_qty"),)
    report = report_from_payload(case, 1)
    assert report.errors[0].field == ""
    assert report.errors[0].path == ("",)
    assert report.errors[0].rule_id == "order_qty"


def test_rule_ids_must_match_the_declaration_grammar():
    with pytest.raises(TypeError, match="rule ID"):
        unsupported_report("records", "validate", Unsupported("ordered_dataset", rule_id="1.rule"))


@pytest.mark.parametrize(("path", "fits"), [
    (('"' * 126,), True),
    (('"' * 127,), False),
    (("a" * 128, "b" * 127), True),
    (("a" * 128, "b" * 128), False),
    (("é" * 124, 10), True),
    (("é" * 124, 100), False),
])
def test_unsupported_payload_uses_escaped_path_budget(path, fits):
    reason = Unsupported("binary_json_field", path)
    if fits:
        assert unsupported_report("json", "validate", reason).unsupported.path == path
    else:
        with pytest.raises(TypeError, match="unsupported reason"):
            unsupported_report("json", "validate", reason)


def test_substitute_adapter_cannot_expose_an_oversized_capability_path(monkeypatch):
    from types import SimpleNamespace
    from licanius import _providers

    class Order(lc.ValidationModel):
        qty: int

    schema = Order.compile()
    adapter_for = _providers.adapter_for
    provider = SimpleNamespace(
        name="json", version=1,
        validate=lambda *_: {
            "unsupported": "binary_json_field", "path": ('"' * 200,), "rule_id": None,
        },
    )
    monkeypatch.setattr(
        _providers, "adapter_for",
        lambda name: provider if name == "json" else adapter_for(name),
    )
    with pytest.raises(TypeError, match="unsupported reason"):
        schema.check_support(adapter="json")
    with pytest.raises(TypeError, match="unsupported reason"):
        schema.json.validate(object())


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize(("length", "truncated", "fits"), [
    (126, False, True),
    (127, False, False),
    (124, True, True),
    (125, True, False),
])
def test_issue_path_checks_escaped_width_and_marker(monkeypatch, native, length, truncated, fits):
    import licanius_records

    if not native:
        monkeypatch.delitem(sys.modules, licanius_records.__name__)
    data = payload()
    data["errors"] = ((0, 0, "qty", "lower_bound", ('"' * length,), truncated),)
    wire = tuple(data.values())
    if fits:
        assert report_from_payload(wire, 1).errors[0].path_truncated is truncated
    else:
        with pytest.raises(TypeError, match="issue coordinates"):
            report_from_payload(wire, 1)


def test_path_rendering_works_without_an_installed_diagnostic_service(monkeypatch):
    case = payload()
    case["errors"] = ((0, 0, "qty", "lower_bound", ("parent", 1, 'a"b'), False),)
    with monkeypatch.context() as patch:
        patch.delitem(sys.modules, "licanius_records", raising=False)
        report = report_from_payload(case, 1)
        assert report.errors[0].render_path() == r'parent[1]["a\"b"]'


@pytest.mark.parametrize(("name", "rendered"), [
    ("नाम", 'parent["नाम"]'),
    ("a\u0345", 'parent["a\u0345"]'),
    ("items_2", "parent.items_2"),
])
def test_saved_path_rendering_is_independent_of_adapter_import(monkeypatch, name, rendered):
    import licanius_records

    case = payload()
    case["errors"] = ((0, 0, "parent", "missing_field", ("parent", name), False),)
    saved = pickle.dumps(report_from_payload(case, 1))
    with monkeypatch.context() as patch:
        patch.delitem(sys.modules, "licanius_records")
        issue, = pickle.loads(saved).errors
        assert issue.render_path() == rendered
    assert issue.render_path() == rendered
    assert licanius_records.render_issue_path(issue.path, False) == rendered


def test_native_and_python_path_budget_agree_for_non_ascii_names(monkeypatch):
    import licanius_records

    for count, expected in ((126, True), (127, False)):
        path = ("é" * count,)
        assert licanius_records.capability_path_fits(path) is expected
        with monkeypatch.context() as patch:
            patch.delitem(sys.modules, "licanius_records")
            from licanius import _providers

            assert _providers.diagnostics.capability_path_fits(path) is expected
