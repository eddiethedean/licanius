"""Capability and parser regressions for the installed JSON route."""

from _legacy import legacy
from datetime import date
from decimal import Decimal
from typing import Annotated

import pytest

import licanius as lc
import licanius_arrow as lca


class Mixed(lca.Model):
    day: date
    binary: bytes


class Nested(lca.Model):
    items: list[Mixed]


def test_json_picks_first_declared_blocker_before_reading_source():
    schema = Nested.compile()
    report = legacy(schema).json.validate(b"malformed input", max_errors=0)
    assert report.unsupported == legacy(schema).check_support(adapter="json", max_errors=0).reason
    assert report.unsupported.feature == "json_exact_conversion"
    assert report.unsupported.path == ("items", "day")
    assert report.status == "unsupported" and report.managed_bytes == 0
    assert report.error_count is None and report.failure_summary is None
    report, output = legacy(schema).json.coerce(b"malformed input")
    assert report.unsupported.feature == "binary_json_field"
    assert report.unsupported.path == ("items", "binary")
    assert output is None


def test_json_can_report_precision_loss_and_preserve_a_late_document_error():
    class Line(lca.Model):
        amount: Annotated[Decimal, lca.Decimal32(5, 2)]

    schema = Line.compile()
    rows = b'[{"amount":"1.234"}]'
    report = legacy(schema).json.validate(rows, coerce=True)
    assert report.status == "invalid" and report.errors[0].code == "precision_loss"
    assert report.failure_summary is None
    with pytest.raises(lc.JsonDocumentError) as error:
        legacy(schema).json.coerce(rows + b"x", max_errors=0)
    assert error.value.code == "trailing_input" and error.value.byte_offset == len(rows)
    assert error.value.__cause__ is not None


def test_nested_capability_path_uses_one_diagnostic_budget():
    outer = "é" * 110
    inner = '"' * 220

    class Detail(lca.Model):
        value: Annotated[lc.Binary, lc.Alias(inner)]

    class Envelope(lca.Model):
        child: Annotated[Detail, lc.Alias(outer)]

    schema = Envelope.compile()
    reason = legacy(schema).check_support(adapter="json").reason
    assert legacy(schema).json.validate(object(), max_errors=0).unsupported == reason
    first, second = reason.path
    assert first == outer and 0 < len(second) < len(inner)
    assert len(first.encode() + b'["' + rb'\"' * len(second) + b'"]') <= 256


def test_retained_json_bytes_include_nested_list_nodes():
    class Shallow(lca.Model):
        items: list[int]

    class Deep(lca.Model):
        items: list[list[int]]

    shallow, deep = Shallow.compile(), Deep.compile()
    for schema in (shallow, deep):
        assert legacy(schema).check_support(adapter="json").supported
    assert deep._plans.retained_rule_bytes() > shallow._plans.retained_rule_bytes() > 0
