"""Properties for JSON reader behavior and the namespaced migration."""

import json
import sys
from datetime import time
from pathlib import Path
from typing import Annotated, TypedDict

import licanius as lc
import pytest
from hypothesis import given
from hypothesis import strategies as st


class StrictOnly(lc.ValidationModel):
    binary: bytes | None
    clock: Annotated[time, lc.Time32("s")] | None
    count: int


class Embedded(lc.records.Model):
    payload = lc.List(lc.Int64()).format(lc.json.JsonFormat())


class TwoPayloads(lc.records.Model):
    left = lc.List(lc.Int64()).format(lc.json.JsonFormat())
    right = lc.List(lc.Int64()).format(lc.json.JsonFormat())


class Canonical(lc.ValidationModel, extra="ignore"):
    value: Annotated[str, lc.Alias("description", accept=("v",))]


class RecordItem(lc.records.Model):
    count: int


class NeutralDict(TypedDict):
    item: RecordItem


class ThroughNeutral(lc.ValidationModel):
    items: list[NeutralDict]


class RecordEnvelope(lc.records.Model):
    payload = lc.Struct(ThroughNeutral).format(lc.json.JsonFormat())


class JsonItem(lc.json.Model):
    count: int


class JsonEnvelope(lc.records.Model):
    payload = lc.List(lc.Struct(JsonItem)).format(lc.json.JsonFormat())


small_int = st.integers(-100, 100)
payloads = st.lists(small_int, max_size=12)
operation = st.sampled_from(("validate", "normalize"))


def report_for(reader, model, operation, options=None):
    result = getattr(reader, operation)(model, options=options)
    return result[0] if operation == "normalize" else result


@given(small_int, st.one_of(st.none(), st.text(max_size=10)), st.one_of(st.none(), st.integers()), operation)
def test_coercion_preserves_strict_only_leaf_semantics(count, binary, clock, operation):
    row = {"binary": binary, "clock": clock, "count": str(count)}
    reader = lc.json.read(json.dumps([row]).encode())
    result = getattr(reader, operation)(StrictOnly, coerce=True)
    report = result[0] if operation == "normalize" else result
    paths = [(key,) for key in ("binary", "clock") if row[key] is not None]
    assert [(issue.path, issue.code) for issue in report.errors] == [(path, "type_mismatch") for path in paths]
    assert report.valid is (not paths)
    if operation == "normalize":
        assert result[1] == (None if paths else [{**row, "count": count}])


@given(payloads, operation, st.integers(1, 64))
def test_embedded_estimate_is_unknown_and_the_parser_floor_preflights(values, operation, shortfall):
    empty = lc.records.read([])
    minimum = report_for(empty, Embedded, operation).workspace.managed_bytes
    row = {"payload": json.dumps(values).encode()}
    rows = iter([row])
    reader = lc.records.read(rows)
    estimate = reader.estimate_workspace(Embedded, operation=operation)
    assert isinstance(estimate, lc.WorkspaceEstimate)
    assert (estimate.required_bytes, estimate.categories, estimate.estimate) == (None, (), "unknown")
    with pytest.raises(lc.MemoryBudgetError) as caught:
        report_for(reader, Embedded, operation, lc.ValidationOptions(max_workspace_bytes=minimum - shortfall))
    assert caught.value.required_bytes == minimum
    assert not reader.exhausted and next(rows) is row


@given(st.lists(payloads, min_size=2, max_size=8), operation)
def test_embedded_workspace_is_reused_across_rows_and_failed_fields(rows, operation):
    encoded = [json.dumps(values).encode() for values in rows]
    managed = [
        report_for(lc.records.read([{"payload": data}]), Embedded, operation).workspace.managed_bytes
        for data in encoded
    ]
    options = lc.ValidationOptions(max_workspace_bytes=max(managed))
    report = report_for(lc.records.read(iter({"payload": data} for data in encoded)), Embedded, operation, options)
    assert report.valid and report.workspace.managed_bytes == max(managed)

    # Measure each payload with the other field already structured. Combining
    # them needs only the maximum charge because a broken value leaves no tree.
    left = encoded[0][:-1] + b"!"
    right = encoded[1]
    peaks = [
        report_for(lc.records.read([row]), TwoPayloads, operation).workspace.managed_bytes
        for row in ({"left": left, "right": []}, {"left": [], "right": right})
    ]
    options = lc.ValidationOptions(max_workspace_bytes=max(peaks))
    report = report_for(lc.records.read([{"left": left, "right": right}]), TwoPayloads, operation, options)
    assert report.workspace.managed_bytes == max(peaks)
    assert [(issue.path, issue.code) for issue in report.errors] == [(("left",), "invalid_json")]


@given(st.text(alphabet="é漢😀\n\t\\\"", max_size=40), st.booleans(), st.sampled_from(("description", "v")))
def test_canonical_json_preserves_values_across_encodings_and_spellings(value, ascii_only, spelling):
    data = json.dumps([{spelling: value, "drop": 9}], ensure_ascii=ascii_only).encode()
    report, output = lc.json.read(data).normalize(Canonical)
    assert report.valid and output == [{"value": value}]


@given(st.sampled_from("é漢😀"), st.integers(0, 32), st.sampled_from(("description", "v")))
def test_canonical_json_keeps_near_limit_utf8_tokens(ch, slack, spelling):
    repeats = (262_144 - 2) // len(ch.encode("utf-8")) - slack
    value = ch * repeats
    data = json.dumps([{spelling: value}], ensure_ascii=False).encode()
    assert lc.json.read(data).normalize(Canonical)[1] == [{"value": value}]


@given(payloads, st.sampled_from(("encoded", "native", "cleared")))
def test_embedded_family_checks_cross_neutral_wrappers(values, mode):
    data = {"items": [{"item": {"count": value}} for value in values]}
    payload = json.dumps(data).encode() if mode == "encoded" else data
    formats = {"payload": None} if mode == "cleared" else None
    report, output = lc.records.read_one({"payload": payload}, formats=formats).normalize(RecordEnvelope)
    assert report.valid and output == {"payload": data}


@given(st.integers(641, 1023), st.booleans(), operation)
def test_embedded_integer_findings_ignore_cpython_digit_setting(digits, negative, operation):
    token = (b"-" if negative else b"") + b"9" * digits
    original = sys.get_int_max_str_digits()
    try:
        sys.set_int_max_str_digits(640)
        reader = lc.records.read_one({"payload": b"[" + token + b"]"})
        report = report_for(reader, Embedded, operation)
        assert [(issue.path, issue.code) for issue in report.errors] == [(("payload", 0), "out_of_range")]
    finally:
        sys.set_int_max_str_digits(original)


@given(st.sampled_from((
    ("columns", "read"), ("json", "read_lines"), ("records", "read_tuples"),
    ("records", "read_objects"), ("arrow", "read_parquet"),
)))
def test_planned_readers_are_documented_under_their_adapter_namespace(reader):
    namespace, factory = reader
    roadmap = (Path(__file__).resolve().parents[2] / "ROADMAP.md").read_text(encoding="utf-8")
    assert f"`lc.{namespace}.{factory}(" in roadmap
    assert not hasattr(getattr(lc, namespace, None), factory)


@given(payloads, st.sampled_from(("str", "bytes")))
def test_required_json_default_round_trips_structured_output(values, representation):
    expected = {"payload": [{"count": value} for value in values]}
    encoded = json.dumps(expected["payload"])
    report, row = lc.records.read_one({"payload": encoded if representation == "str" else encoded.encode()}).normalize(
        JsonEnvelope,
    )
    assert report.valid and row == expected
    assert lc.records.read_one(row).normalize(JsonEnvelope)[1] == expected
    with pytest.raises(lc.InvalidOptionError):
        lc.records.read_one(row, formats={"payload": None}).normalize(JsonEnvelope)
