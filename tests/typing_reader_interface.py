"""Public reader typing regressions checked by the CI mypy job."""

from typing import Iterable, assert_type

import licanius as lc


class Entry(lc.ValidationModel):
    x: int


def check_record_output() -> None:
    reader = lc.record({"x": 1})
    assert_type(reader, lc.RecordReader)
    with reader as session:
        report, row = session.normalize(Entry)
        assert_type(row, dict[str, object] | None)
        assert_type(session.settings, lc.RecordsSettings)
        session.check_support(Entry, operation=report.operation)

    _, rows = lc.records([{"x": 1}]).normalize(Entry)
    assert_type(rows, list[dict[str, object]] | None)


class CustomRecords(lc.RecordsReader):
    pass


class IterableRecords(lc.RecordsReader[lc.RecordsSettings, Iterable[dict[str, object]], list[dict[str, object]]]):
    pass


class InvalidRecords(lc.RecordsReader[lc.RecordsSettings, list[dict[str, object]], int]):  # type: ignore[type-var]
    """A type checker must reject an arbitrary output specialization."""


def check_records_settings_default(reader: CustomRecords) -> None:
    assert_type(reader.settings, lc.RecordsSettings)
    assert_type(reader.normalize(Entry)[1], list[dict[str, object]] | None)


def check_arrow_sessions(source: object, schema: object) -> None:
    reader = lc.arrow(source)
    assert_type(reader.open(), lc.ArrowReader[lc.ArrowSettings])
    reader.close()
    with reader as session:
        assert_type(session, lc.ArrowReader[lc.ArrowSettings])
        assert_type(session.check_schema(Entry, schema), lc.ValidationReport)
