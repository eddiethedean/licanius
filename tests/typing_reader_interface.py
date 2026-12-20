# pyright: strict
"""Accepted public calls checked against installed wheels."""

from collections import UserDict
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, replace
from enum import Enum
from typing import Annotated, TypedDict, assert_type, get_type_hints
from typing_extensions import TypedDict as BackportTypedDict

import licanius as lc
import licanius_api as api
import licanius_arrow as arrow
import licanius_json as json
import licanius_records as records


class Entry(lc.ValidationModel):
    x: Annotated[int, lc.Gt(0)]
    label: lc.Field = lc.String().where(lc.MinLength(1)).alias("name")


class Row(TypedDict):
    x: int
    name: str


class AdapterEntry(arrow.Model):
    x = arrow.LargeUtf8().where(lc.Pattern("[a-z]+", mode="full"))
    d = arrow.Decimal32(precision=6, scale=2).where(lc.Gt(lc.Coefficient(0)))


class JsonEntry(json.Model):
    x: int


class RecordsEntry(records.Model):
    x: int


class Counts(Enum):
    ONE = 1
    TWO = 2


class Declarations(lc.ValidationModel):
    x = lc.Int64().where(lc.OneOf.from_enum(Counts), lc.Range(1, 2))
    items = lc.List(lc.String().where(lc.StartsWith("a"))).where(lc.ExactLength(2))
    b = lc.Binary().where(lc.MinLength(1), lc.OneOf(b"x"))
    flag = lc.Bool().where(lc.Eq(True))
    f = lc.Float32().where(lc.Range(0, 1.5))
    when = lc.Time64("ns").where(lc.Gt(lc.Ticks(0)))
    elapsed = lc.Duration("us").where(lc.MultipleOf(lc.Ticks(2)))
    born = lc.Date32().where(lc.Min(lc.Ticks(0)))
    data = lc.Struct(JsonEntry).format(json.JsonFormat())


def check_records() -> None:
    row = {"x": 1}
    typed: Row = {"x": 1, "name": "a"}
    formats = {"anything": json.JsonFormat()}
    assert_type(lc.record(row, formats=formats), lc.RecordReader[lc.RecordsSettings])
    batch = [row]
    assert_type(lc.records(batch), lc.RecordsReader[lc.RecordsSettings])
    assert_type(records.records([typed]).normalize(Entry)[1], list[dict[str, object]] | None)
    reader = records.record(typed)
    with reader as session:
        report, output = session.normalize(Entry, names="alias")
        assert_type(output, dict[str, object] | None)
        assert_type(session.settings, lc.RecordsSettings)
        assert_type(session.check_support(Entry, operation=report.operation), lc.SupportResult)
    with reader.open_source() as source:
        assert_type(source, Mapping[str, object])


class CursorSettings(records.RecordsSettings):
    fetch_size: Annotated[int, lc.Gt(0)] = 1_000

    @lc.settings_check
    def check_size(self) -> None:
        if self.fetch_size > 10_000:
            raise ValueError("fetch size is too large")


@dataclass(frozen=True, slots=True, kw_only=True)
class Cursor(records.RecordsReader[CursorSettings]):
    settings: CursorSettings

    def open_source(self) -> AbstractContextManager[Iterator[dict[str, object]]]:
        raise NotImplementedError


class Single(records.RecordReader[CursorSettings]):
    pass


class DefaultBatch(lc.RecordsReader):
    pass


def check_settings(cursor: Cursor, single: Single, batch: DefaultBatch) -> None:
    assert_type(replace(cursor.settings, fetch_size=500), CursorSettings)
    assert_type(cursor.open(), Cursor)
    assert_type(cursor.normalize(Entry)[1], list[dict[str, object]] | None)
    assert_type(single.settings, CursorSettings)
    assert_type(single.normalize(Entry)[1], dict[str, object] | None)
    assert_type(batch.settings, lc.RecordsSettings)


def check_arrow_sessions(source: object, schema: object) -> None:
    reader = arrow.arrow(source, text_sources={"x": arrow.LargeUtf8})
    assert_type(reader.open(), lc.ArrowReader[lc.ArrowSettings])
    reader.close()
    with reader as session:
        assert_type(session, api.ArrowReader[api.ArrowSettings])
        assert_type(session.check_schema(AdapterEntry, schema), lc.ValidationReport)
        _, table = session.normalize(AdapterEntry)
    if table is not None:
        assert_type(table, lc.ArrowTable)
        assert_type(table.num_rows, int)
        assert_type(table.column_names, list[str])
        assert_type(table.to_pylist(), list[dict[str, object]])


def check_rules_and_reports() -> None:
    assert_type(lc.String().nullable().where(lc.MinLength(1)), lc.String)
    assert_type(lc.Int64().where(lc.Min(1)).alias("a"), lc.Int64)
    ref = lc.FieldRef("x")
    schema = JsonEntry.compile(
        predicates=(lc.RowPredicate("x", lc.Compare(ref, ">=", ref), on_null="skip"),),
        dataset_rules=(lc.Monotonic("x", ref, on_null="fail"),),
    )
    assert_type(schema, lc.CompiledSchema)
    assert_type(schema.fields, tuple[str, ...])
    reader = json.json(b'[{"x":1}]')
    report, data = reader.normalize(schema, options=lc.ValidationOptions(summarize=True))
    assert_type(data, list[dict[str, object]] | None)
    assert_type(reader.estimate_workspace(schema), lc.WorkspaceEstimate | lc.UnsupportedReason)
    assert_type(report.status, lc.ValidationStatus)
    assert_type(report.stage, lc.ValidationStage | None)
    assert_type(report.rows_examined, int)
    assert_type(report.execution, lc.ExecutionStats)
    assert_type(report.workspace, lc.WorkspaceUsage)
    assert_type(report.failure_summary, tuple[lc.FailureCount, ...] | None)
    if report.error_count is not None:
        assert_type(report.error_count, int)
    if report.unsupported is not None:
        assert_type(report.unsupported, lc.UnsupportedReason)
    for issue in report.errors:
        assert_type(issue.code, lc.DiagnosticCode)
        assert_type(issue.scope, lc.DiagnosticScope)
        assert_type(issue.path, tuple[str | int, ...])


def check_error(error: lc.SchemaMismatchError) -> None:
    assert_type(error.report, lc.ValidationReport)
    assert_type(error.args, tuple[object, ...])


class ProjectionSource(lc.ValidationModel):
    quantity: Annotated[int, lc.Alias("qty")]
    note: str
    label: lc.Field = lc.String()


class ProjectedSource(ProjectionSource, project={
    "quantity": lc.extend(lc.Ge(10)),
    "note": lc.exclude(if_present="ignore"),
    "label": lc.extend(lc.MinLength(2)),
}):
    pass


class RestoredSource(ProjectedSource, project={"note": lc.extend(from_=ProjectionSource)}):
    pass


class InferredProjectionSource(arrow.Model):
    x = lc.Int64()
    y = arrow.LargeUtf8()


class InferredProjection(InferredProjectionSource, project={
    "x": lc.extend(lc.Ge(1), lc.Le(10), from_=InferredProjectionSource),
    "y": lc.exclude(),
}):
    pass


class StorageSource(arrow.Model):
    dictionary: int
    run_end: int


class StorageProjection(StorageSource, project={
    "dictionary": lc.extend(arrow.Dictionary(lc.Int8)),
    "run_end": lc.extend(arrow.RunEndEncoded(lc.Int16)),
}):
    pass


class EqualityMeta(type):
    def __eq__(self, other: object) -> bool:
        return self is other


class Ancestor(ProjectionSource, metaclass=EqualityMeta):
    pass


class RestoredFromAncestor(Ancestor, project={"note": lc.extend(from_=Ancestor)}):
    pass


mixed_operations = {"quantity": lc.extend(lc.Ge(10)), "note": lc.exclude()}


class NamedMixedProjection(ProjectionSource, project=mixed_operations):
    pass


def check_mapping_snapshot() -> None:
    operations: UserDict[str, lc.Projection] = UserDict(mixed_operations)

    class CustomMappingProjection(ProjectionSource, project=operations):
        pass

    operations["label"] = lc.exclude()
    assert_type(CustomMappingProjection.compile(), lc.CompiledSchema)


def check_reader_narrowing(reader: lc.RecordReader | lc.RecordsReader) -> None:
    _, normalized = reader.normalize(Entry)
    assert_type(normalized, dict[str, object] | list[dict[str, object]] | None)
    if isinstance(reader, lc.RecordsReader):
        assert_type(reader.normalize(Entry)[1], list[dict[str, object]] | None)
    else:
        assert_type(reader.normalize(Entry)[1], dict[str, object] | None)


class ConcreteCursor(DefaultBatch):
    def open_source(self) -> AbstractContextManager[Iterator[Mapping[str, object]]]:
        return nullcontext(iter([{"x": 1, "name": "demo"}]))


def check_source_hook() -> None:
    assert_type(ConcreteCursor().validate(Entry), lc.ValidationReport)


def check_declaration_properties() -> None:
    nested = lc.Struct(Row)
    assert nested.model is Row
    assert_type(lc.List(int).item, object)
    assert_type(lc.Struct(Entry).nullable(), lc.Struct)
    assert_type(lc.Int64().where(arrow.Dictionary(lc.UInt8)), lc.Int64)
    assert_type(lc.Bool().where(arrow.RunEndEncoded(lc.Int32)), lc.Bool)


def check_canonical_settings() -> None:
    assert_type(lc.ArrowSettings.formats, None)
    assert_type(lc.ArrowSettings.text_sources, None)
    decoder = json.JsonFormat()
    formats = {"a": decoder, ("b", "c"): None}
    settings = lc.ArrowSettings(formats=formats, text_sources={"a": arrow.LargeUtf8()})
    if settings.formats is not None:
        assert_type(settings.formats[("a",)], json.JsonFormat | None)
    if settings.text_sources is not None:
        assert_type(settings.text_sources["a"], type[lc.Utf8])
    assert_type(replace(settings, formats=settings.formats), lc.ArrowSettings)


def check_runtime_signatures_and_optional_output() -> None:
    assert "model" in get_type_hints(lc.RecordsReader.normalize)
    assert "predicates" in get_type_hints(Entry.compile)
    assert "rules" in get_type_hints(lc.extend)
    _, rows = lc.records([{"x": 1, "name": "demo"}]).normalize(Entry)
    if rows is not None:
        assert_type(rows[0]["x"], object)


class SingleCursor(lc.RecordReader[lc.RecordsSettings]):
    def open_source(self) -> AbstractContextManager[Mapping[str, object]]:
        return nullcontext({"x": 1, "name": "demo"})


class LeftCursor(SingleCursor):
    pass


class RightCursor(SingleCursor):
    pass


class DiamondCursor(LeftCursor, RightCursor):
    pass


class BackportRow(BackportTypedDict):
    x: int


class BackportEnvelope(lc.ValidationModel):
    item = lc.Struct(BackportRow)
    items: list[BackportRow]


def check_remaining_contracts() -> None:
    assert_type(DiamondCursor().normalize(Entry)[1], dict[str, object] | None)
    assert_type(BackportEnvelope.compile(), lc.CompiledSchema)
    formats = {("item", "child"): json.JsonFormat()}
    settings = lc.JsonSettings(formats=formats)
    assert_type(replace(settings, formats=formats), lc.JsonSettings)
    assert_type(lc.json(b"[]", formats=formats), lc.JsonReader)
    assert "rule" in get_type_hints(lc.Component)
    assert_type(lc.Component("days", lc.Ge(1)), lc.Component)
    report = lc.record({}).validate(Entry)
    for error in (lc.ValidationError, lc.SchemaMismatchError, lc.UnsupportedOperationError):
        assert get_type_hints(error.__init__)["report"] is lc.ValidationReport
        assert_type(error(report).report, lc.ValidationReport)


def check_reader_contract(source: lc.ArrowReader) -> None:
    from licanius_api._adapter_protocol import ReportPayload

    def accept_report(raw: ReportPayload) -> None:
        pass

    accept_report(("data", 0, 0, (), 0, (), 1, (), None))
    accept_report(("metadata", 0, (), 0, (), None))
    options = lc.ValidationOptions(max_workspace_bytes=1_000_000, max_errors=2)
    schema = ProjectionSource.compile()
    report = lc.records([{"qty": 1}]).validate(schema, options=options)
    assert_type(report.workspace.managed_bytes, int)
    assert_type(report.execution.effective_workers, int)
    assert_type(lc.json(b"[]").normalize(schema, names="alias")[1], list[dict[str, object]] | None)
    assert_type(source.normalize(schema, coerce=True, max_output_bytes=1024)[1], lc.ArrowTable | None)
    assert_type(source.estimate_workspace(schema, operation="normalize"), lc.WorkspaceEstimate | lc.UnsupportedReason)
