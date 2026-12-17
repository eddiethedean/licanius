"""Capability and parser regressions for the installed JSON route."""

from datetime import date
from decimal import Decimal
from typing import Annotated

import pytest

import licanius as lc


class Mixed(lc.ValidationModel):
    day: date
    binary: bytes


class Nested(lc.ValidationModel):
    items: list[Mixed]


def test_json_picks_first_declared_blocker_before_reading_source():
    schema = Nested.compile()
    report = schema.json.validate(b"malformed input", max_errors=0)
    assert report.unsupported == schema.check_support(adapter="json", max_errors=0).reason
    assert report.unsupported.feature == "json_exact_conversion"
    assert report.unsupported.path == ("items", "day")
    assert report.status == "unsupported" and report.managed_bytes == 0
    assert report.error_count is None and report.failure_summary is None
    report, output = schema.json.coerce(b"malformed input")
    assert report.unsupported.feature == "binary_json_field"
    assert report.unsupported.path == ("items", "binary")
    assert output is None


def test_json_can_report_precision_loss_and_preserve_a_late_document_error():
    class Line(lc.ValidationModel):
        amount: Annotated[Decimal, lc.Decimal32(5, 2)]

    schema = Line.compile()
    rows = b'[{"amount":"1.234"}]'
    report = schema.json.validate(rows, coerce=True)
    assert report.status == "invalid" and report.errors[0].code == "precision_loss"
    assert report.failure_summary is None
    with pytest.raises(lc.JsonDocumentError) as error:
        schema.json.coerce(rows + b"x", max_errors=0)
    assert error.value.code == "trailing_input" and error.value.byte_offset == len(rows)
    assert error.value.__cause__ is not None


def test_nested_capability_path_uses_one_diagnostic_budget():
    outer = "é" * 110
    inner = '"' * 220

    class Detail(lc.ValidationModel):
        value: Annotated[lc.Binary, lc.Column(inner)]

    class Envelope(lc.ValidationModel):
        child: Annotated[Detail, lc.Column(outer)]

    schema = Envelope.compile()
    reason = schema.check_support(adapter="json").reason
    assert schema.json.validate(object(), max_errors=0).unsupported == reason
    first, second = reason.path
    assert first == outer and 0 < len(second) < len(inner)
    assert len(first.encode() + b'["' + rb'\"' * len(second) + b'"]') <= 256


def test_retained_json_bytes_include_nested_list_nodes():
    class Shallow(lc.ValidationModel):
        items: list[int]

    class Deep(lc.ValidationModel):
        items: list[list[int]]

    shallow, deep = Shallow.compile(), Deep.compile()
    for schema in (shallow, deep):
        assert schema.check_support(adapter="json").supported
    assert deep._plans.retained_rule_bytes() > shallow._plans.retained_rule_bytes() > 0
