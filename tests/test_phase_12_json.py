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


def test_json_rejects_bad_tokens_without_disabling_coercion():
    schema = Nested.compile()
    assert lc.json.read(b"[]").check_support(schema).supported
    report = lc.json.read(b'[{"items":[{"day":"2026-12-20","binary":"AA=="}]}]').validate(schema)
    assert report.status == "invalid" and report.error_count == 2
    assert [(issue.path, issue.code) for issue in report.errors] == [
        (("items", 0, "day"), "type_mismatch"), (("items", 0, "binary"), "type_mismatch"),
    ]
    with pytest.raises(lc.JsonDocumentError):
        lc.json.read(b"malformed input").validate(schema)
    with pytest.raises(lc.JsonDocumentError):
        lc.json.read(b"malformed input").normalize(schema, coerce=True)
    report, output = lc.json.read(b'[{"items":[{"day":"2026-12-20","binary":"AA=="}]}]').normalize(
        schema, coerce=True,
    )
    assert [(issue.path, issue.code) for issue in report.errors] == [
        (("items", 0, "binary"), "type_mismatch"),
    ]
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
