"""Regressions for JSON and the namespaced reader migration."""

import json
import sys
import weakref
from datetime import time
from pathlib import Path
from typing import Annotated, TypedDict

import licanius as lc
import pytest


class StrictOnly(lc.ValidationModel):
    binary: bytes | None
    clock: Annotated[time, lc.Time32("s")] | None
    count: int


class EmbeddedList(lc.records.Model):
    payload = lc.List(lc.Int64()).format(lc.json.JsonFormat())


class JsonItem(lc.json.Model):
    value: int


class JsonEnvelope(lc.records.Model):
    payload = lc.List(lc.Struct(JsonItem)).format(lc.json.JsonFormat())


PLANNED_READERS = (
    ("columns", "lc.columns()", "lc.columns.read()"),
    ("ndjson", "lc.ndjson()", "lc.json.read_lines()"),
    ("tuples", "lc.tuples(", "lc.records.read_tuples("),
    ("objects", "lc.objects()", "lc.records.read_objects()"),
    ("parquet", "lc.parquet(", "lc.parquet.read()"),
    ("parquet", "lc.arrow.read_parquet(", "lc.parquet.read()"),
)


def test_json_coerces_supported_leaves_alongside_strict_only_leaves():
    reader = lc.json.read(b'[{"binary":null,"clock":null,"count":"2"}]')
    assert reader.check_support(StrictOnly, coerce=True).supported
    assert reader.validate(StrictOnly, coerce=True).valid
    report, output = reader.normalize(StrictOnly, coerce=True)
    assert report.valid and output == [{"binary": None, "clock": None, "count": 2}]

    reader = lc.json.read(br'[{"binary":"AA==","clock":"\ud800","count":"2"}]')
    report, output = reader.normalize(StrictOnly, coerce=True)
    assert output is None
    assert [(issue.path, issue.code) for issue in report.errors] == [
        (("binary",), "type_mismatch"), (("clock",), "type_mismatch"),
    ]


@pytest.mark.parametrize("operation", ["validate", "normalize"])
def test_unknown_embedded_estimate_keeps_the_preflight_reservation(operation):
    empty = lc.records.read([])
    result = getattr(empty, operation)(EmbeddedList)
    report = result if operation == "validate" else result[0]
    minimum = report.workspace.managed_bytes
    getattr(empty, operation)(EmbeddedList, options=lc.ValidationOptions(max_workspace_bytes=minimum))

    source = iter([{"payload": b"[1]"}])
    reader = lc.records.read(source)
    estimate = reader.estimate_workspace(EmbeddedList, operation=operation)
    assert (estimate.estimate, estimate.required_bytes, estimate.categories) == ("unknown", None, ())
    with pytest.raises(lc.MemoryBudgetError) as caught:
        getattr(reader, operation)(EmbeddedList, options=lc.ValidationOptions(max_workspace_bytes=minimum - 1))
    assert caught.value.required_bytes == minimum
    assert not reader.exhausted
    assert next(source) == {"payload": b"[1]"}


@pytest.mark.parametrize("operation", ["validate", "normalize"])
def test_previous_decoded_row_is_released_before_the_next_decode(monkeypatch, operation):
    from licanius_records import _provider

    class Probe:
        pass

    decode = _provider.decode_embedded_json
    probes = []

    def observe(data, budget, parser):
        assert all(ref() is None for ref in probes)
        ok, values, charge = decode(data, budget, parser)
        probe = Probe()
        values.append(probe)
        probes.append(weakref.ref(probe))
        return ok, values, charge

    monkeypatch.setattr(_provider, "decode_embedded_json", observe)
    source = iter([{"payload": b"[1]"}, {"payload": b"[2]"}])
    result = getattr(lc.records.read(source), operation)(EmbeddedList)
    report = result if operation == "validate" else result[0]
    assert report.rows_examined == 2 and report.error_count == 2
    assert len(probes) == 2 and all(ref() is None for ref in probes)


def test_canonical_json_does_not_expand_unicode_or_long_aliased_keys():
    class Canonical(lc.ValidationModel, extra="ignore"):
        value: Annotated[str, lc.Alias("first" * 1200, accept=("v",))]

    value = "é" * 131_071
    source = json.dumps([{"v": value}], ensure_ascii=False).encode()
    assert lc.json.read(source).normalize(Canonical)[1] == [{"value": value}]
    oversized = json.dumps([{"v": value + "é"}], ensure_ascii=False).encode()
    with pytest.raises(lc.LimitExceededError, match="max_string_token_bytes"):
        lc.json.read(oversized).validate(Canonical)

    # Every original record is within its byte limit, even though using the
    # long Python name on every leaf would exceed it.
    long_name = "description" * 600
    detail = type("Detail", (lc.ValidationModel,), {"__annotations__": {long_name: Annotated[str, lc.Alias("v")]}})
    batch = type("Batch", (lc.ValidationModel,), {"__annotations__": {"items": list[detail]}})
    items = [{"v": "only the short alias fits"}] * 200
    assert lc.json.read(json.dumps([{"items": items}]).encode()).validate(batch).valid


@pytest.mark.parametrize("wrapper_kind", ["model", "typed_dict"])
def test_record_family_survives_json_decoder_across_neutral_wrappers(wrapper_kind):
    class Detail(lc.records.Model):
        value: int

    class OuterModel(lc.ValidationModel):
        child: Detail

    class OuterDict(TypedDict):
        child: Detail

    wrapper = OuterModel if wrapper_kind == "model" else OuterDict

    class Envelope(lc.records.Model):
        payload = lc.Struct(wrapper).format(lc.json.JsonFormat())

    class WithoutDefault(lc.records.Model):
        payload = lc.Struct(wrapper)

    expected = {"payload": {"child": {"value": 7}}}
    encoded = {"payload": b'{"child":{"value":7}}'}
    assert lc.records.read_one(encoded).normalize(Envelope)[1] == expected
    assert lc.records.read_one(encoded, formats={"payload": lc.json.JsonFormat()}).normalize(WithoutDefault)[1] == expected
    assert lc.records.read_one(expected, formats={"payload": None}).normalize(Envelope)[1] == expected


@pytest.mark.parametrize("token", [b"9" * 641, b"-" + b"9" * 1023], ids=["digit-limit", "token-limit"])
def test_embedded_integer_limit_is_independent_of_cpython_digit_setting(token):
    original = sys.get_int_max_str_digits()
    try:
        sys.set_int_max_str_digits(640)
        row = {"payload": b"[" + token + b"]"}
        report, output = lc.records.read_one(row).normalize(EmbeddedList)
        assert output is None
        assert [(issue.path, issue.code) for issue in report.errors] == [(("payload", 0), "out_of_range")]

        class Item(lc.records.Model, extra="ignore"):
            value: int

        class Envelope(lc.records.Model):
            payload = lc.Struct(Item).format(lc.json.JsonFormat())

        ignored = {"payload": b'{"value":1,"ignored":' + token + b"}"}
        assert lc.records.read_one(ignored).normalize(Envelope)[1] == {"payload": {"value": 1}}
    finally:
        sys.set_int_max_str_digits(original)


@pytest.mark.parametrize(("plan", "old", "new"), PLANNED_READERS)
def test_roadmap_uses_the_names_from_reader_phase_plans(plan, old, new):
    root = Path(__file__).resolve().parents[1]
    roadmap = (root / "ROADMAP.md").read_text(encoding="utf-8")
    phase = (root / "docs" / "phases" / f"{plan}-reader.md").read_text(encoding="utf-8")
    assert new in roadmap and new.rstrip(")") in phase
    assert old not in roadmap and old not in phase
    _, namespace, factory = new.split("(")[0].split(".")
    assert f"`lc.{namespace}.{factory}(" in roadmap
    adapter = getattr(lc, namespace, None)
    assert hasattr(adapter, factory) is (plan == "columns")


def test_required_json_boundary_revalidates_with_default_in_place():
    report, row = lc.records.read_one({"payload": b'[{"value":7}]'}).normalize(JsonEnvelope)
    assert report.valid and row is not None
    assert lc.records.read_one(row).validate(JsonEnvelope).valid
    with pytest.raises(lc.InvalidOptionError, match="outside that adapter family"):
        lc.records.read_one(row, formats={"payload": None}).validate(JsonEnvelope)
