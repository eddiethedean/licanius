"""Generated cases for diagnostics, settings, workspace and migration."""

import json
from dataclasses import replace
from pathlib import Path
from typing import Annotated
from unittest.mock import patch

import licanius as lc
import pytest
from hypothesis import given
from hypothesis import strategies as st

from benchmarks.run_phase_12 import retained_plan_bytes


ints = st.integers(-12, 12)
operations = st.sampled_from(("validate", "normalize"))


class Payload(lc.records.Model):
    data = lc.List(lc.Int64()).format(lc.json.JsonFormat())


class Base(lc.records.Settings):
    count: Annotated[int, lc.Ge(0)] = 2


class Child(Base):
    count: Annotated[int, lc.Le(5)] = 2
    max_rows: int | None = 2


class ScalarSettings(lc.records.Settings):
    count: int
    ratio: float
    name: str


@given(st.integers(257, 640), st.sampled_from(("a", "b", "x")), operations, st.booleans())
def test_logical_diagnostics_do_not_depend_on_alias_width(width, char, operation, supply_value):
    alias = char * width
    prefix = alias[:245]

    class Detail(lc.ValidationModel):
        amount: Annotated[int, lc.Alias(alias)]
        other: Annotated[int, lc.Alias(prefix)]

    class Row(lc.ValidationModel):
        data: Detail

    nested = {prefix: 1}
    if supply_value:
        nested[alias] = "bad"
    reader = lc.json.read(json.dumps([{"data": nested}]).encode())
    result = getattr(reader, operation)(Row)
    report = result if operation == "validate" else result[0]
    issue, = report.errors
    assert issue.path == ("data", "amount") and not issue.path_truncated
    assert issue.code == ("type_mismatch" if supply_value else "missing_field")


@given(ints, st.none() | ints)
def test_settings_preserve_all_inherited_bounds_at_replacement(count, max_rows):
    valid = 0 <= count <= 5 and (max_rows is None or max_rows >= 0)
    if valid:
        assert replace(Child(), count=count, max_rows=max_rows) == Child(count=count, max_rows=max_rows)
    else:
        with pytest.raises(lc.InvalidOptionError):
            replace(Child(), count=count, max_rows=max_rows)


@given(st.text(alphabet="abcé🍒", max_size=150), operations, st.booleans())
def test_embedded_malformed_unicode_reports_a_sufficient_budget(prefix, operation, surrogate_at_start):
    malformed = "\ud800" + prefix if surrogate_at_start else prefix + "\ud800"
    reader = lc.records.read([{"data": malformed}])
    result = getattr(reader, operation)(Payload)
    report = result if operation == "validate" else result[0]
    required = report.workspace.managed_bytes
    replay = getattr(reader, operation)(Payload, options=lc.ValidationOptions(max_workspace_bytes=required))
    repeated = replay if operation == "validate" else replay[0]
    assert repeated.errors == report.errors and repeated.workspace.managed_bytes == required
    assert report.errors[0].code == "invalid_json"


@given(st.text(alphabet="xyz", min_size=1, max_size=20), operations, st.booleans())
def test_unsupported_json_path_is_logical_for_every_spelling(alias, operation, coerce):
    class Encoded(lc.arrow.Model, extra="ignore"):
        country: Annotated[lc.UInt64, lc.arrow.Dictionary(lc.UInt8), lc.Alias("countryCode", accept=(alias,))]

    reader = lc.json.read(b"unread")
    reason = reader.check_support(Encoded, operation=operation, coerce=coerce).reason
    assert reason.path == ("country",)
    assert reader.estimate_workspace(Encoded, operation=operation, coerce=coerce) == reason


@given(st.integers(44_000, 54_000), st.sampled_from("é漢🍒"))
def test_json_settings_path_preserves_utf8_token_size(length, char):
    from licanius_api import _providers

    class Label(lc.json.Settings):
        text: Annotated[str, lc.MinLength(1)]

    json_provider = _providers.adapter_for("json")

    def json_only(name):
        if name == "json":
            return json_provider
        raise ImportError(name)

    with patch.object(_providers, "adapter_for", json_only):
        assert Label(text=char * length).text == char * length


@given(
    st.integers(-(1 << 63) - 3, (1 << 63) + 3),
    st.floats(allow_nan=True, allow_infinity=True) | st.sampled_from((float("inf"), float("-inf"), float("nan"))),
    st.text(max_size=10) | st.sampled_from(("\ud800", "safe\udfff")),
)
def test_scalar_domains_apply_to_plain_settings(count, ratio, name):
    import math

    valid = -(1 << 63) <= count < 1 << 63 and math.isfinite(ratio)
    valid = valid and all(not 0xD800 <= ord(ch) <= 0xDFFF for ch in name)
    if valid:
        assert ScalarSettings(count=count, ratio=ratio, name=name).count == count
    else:
        with pytest.raises(lc.InvalidOptionError):
            ScalarSettings(count=count, ratio=ratio, name=name)


@given(ints, operations, st.booleans())
def test_benchmark_accounts_for_used_plans(value, operation, canonical):
    class Aliased(lc.ValidationModel, extra="ignore" if canonical else "forbid"):
        qty: Annotated[int, lc.Alias("quantity"), lc.Ge(1)]

    model = Aliased.compile()
    assert retained_plan_bytes(model) == (0, 0)
    reader = lc.json.read(json.dumps([{"quantity": value}]).encode())
    getattr(reader, operation)(model)
    _, native = retained_plan_bytes(model)
    assert native > 0
    executed = "canonical_json" if canonical else "direct"
    assert model._wire(executed).plans._plans
    assert native == sum({wire.plans: wire.plans.retained_rule_bytes() for wire in model._wires.values()}.values())


@given(st.text(alphabet="xyz", min_size=1, max_size=20))
def test_predicate_and_dataset_paths_use_python_names(alias):
    class Row(lc.ValidationModel):
        quantity: Annotated[int, lc.Alias(alias)]

    Row.compile(dataset_rules=(lc.Monotonic("ordered", lc.FieldRef("quantity")),))
    with pytest.raises(lc.SchemaError, match="unknown"):
        Row.compile(dataset_rules=(lc.Monotonic("ordered", lc.FieldRef(alias)),))


@given(st.lists(ints, max_size=8), operations)
def test_unknown_workspace_status_in_reference_matches_runtime(values, operation):
    root = Path(__file__).resolve().parents[2]
    api = (root / "docs" / "API.md").read_text(encoding="utf-8")
    reader = lc.records.read([{"data": json.dumps(values)}])
    estimate = reader.estimate_workspace(Payload, operation=operation)
    assert estimate.required_bytes is None and estimate.categories == ()
    assert f"| `{estimate.estimate}` |" in api
