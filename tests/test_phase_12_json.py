"""Capability and parser regressions for the installed JSON route."""


from datetime import date
from decimal import Decimal
from typing import Annotated

import pytest

import licanius as lc
import licanius.arrow as lca


class Mixed(lca.Model):
    day: date
    binary: bytes


class Nested(lca.Model):
    items: list[Mixed]


def test_json_picks_first_declared_blocker_before_reading_source():
    schema = Nested.compile()
    report = lc.json.read(b"malformed input").validate(schema, options=lc.ValidationOptions(max_errors=0))
    assert (
        report.unsupported
        == lc.json.read(b"[]").check_support(schema, options=lc.ValidationOptions(max_errors=0)).reason
    )
    assert report.unsupported.feature == "json_exact_conversion"
    assert report.unsupported.path == ("items", "day")
    assert report.status == "unsupported" and report.workspace.managed_bytes == 0
    assert report.error_count is None and report.failure_summary is None
    report, output = lc.json.read(b'malformed input').normalize(schema, coerce=True)
    assert report.unsupported.feature == "binary_json_field"
    assert report.unsupported.path == ("items", "binary")
    assert output is None


def test_json_can_report_precision_loss_and_preserve_a_late_document_error():
    class Line(lca.Model):
        amount: Annotated[Decimal, lca.Decimal32(5, 2)]

    schema = Line.compile()
    rows = b'[{"amount":"1.234"}]'
    report = lc.json.read(rows).validate(schema, coerce=True)
    assert report.status == "invalid" and report.errors[0].code == "precision_loss"
    assert report.failure_summary is None
    with pytest.raises(lc.JsonDocumentError) as error:
        lc.json.read(rows + b'x').normalize(schema, coerce=True, options=lc.ValidationOptions(max_errors=0))
    assert error.value.code == "trailing_input" and error.value.byte_offset == len(rows)
    assert error.value.__cause__ is not None
