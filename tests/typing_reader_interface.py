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
import licanius.arrow as arrow
import licanius.json as json
import licanius.records as records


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
    assert_type(lc.records.read_one(row, formats=formats), lc.records.SingleReader[lc.records.Settings])
    batch = [row]
    assert_type(lc.records.read(batch), lc.records.Reader[lc.records.Settings])
    assert_type(records.read([typed]).normalize(Entry)[1], list[dict[str, object]] | None)
    reader = records.read_one(typed)
    with reader as session:
        report, output = session.normalize(Entry, names="alias")
        assert_type(output, dict[str, object] | None)
        assert_type(session.settings, lc.records.Settings)
        assert_type(session.check_support(Entry, operation=report.operation), lc.SupportResult)
    with reader.open_source() as source:
        assert_type(source, Mapping[str, object])


class CursorSettings(records.Settings):
    fetch_size: Annotated[int, lc.Gt(0)] = 1_000

    @lc.settings_check
    def check_size(self) -> None:
        if self.fetch_size > 10_000:
            raise ValueError("fetch size is too large")


@dataclass(frozen=True, slots=True, kw_only=True)
class Cursor(records.Reader[CursorSettings]):
    settings: CursorSettings

    def open_source(self) -> AbstractContextManager[Iterator[dict[str, object]]]:
        raise NotImplementedError


class Single(records.SingleReader[CursorSettings]):
    pass


class DefaultBatch(lc.records.Reader):
    pass


def check_settings(cursor: Cursor, single: Single, batch: DefaultBatch) -> None:
    assert_type(replace(cursor.settings, fetch_size=500), CursorSettings)
    assert_type(cursor.open(), Cursor)
    assert_type(cursor.normalize(Entry)[1], list[dict[str, object]] | None)
    assert_type(single.settings, CursorSettings)
    assert_type(single.normalize(Entry)[1], dict[str, object] | None)
    assert_type(batch.settings, lc.records.Settings)


def check_arrow_sessions(source: object, schema: object) -> None:
    reader = arrow.read(source, text_sources={"x": arrow.LargeUtf8})
    assert_type(reader.open(), lc.arrow.Reader[lc.arrow.Settings])
    reader.close()
    with reader as session:
        assert_type(session, api.arrow.Reader[api.arrow.Settings])
        assert_type(session.check_schema(AdapterEntry, schema), lc.ValidationReport)
        _, table = session.normalize(AdapterEntry)
    if table is not None:
        assert_type(table, lc.arrow.ArrowTable)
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
    reader = json.read(b'[{"x":1}]')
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


def check_reader_narrowing(reader: lc.records.SingleReader | lc.records.Reader) -> None:
    _, normalized = reader.normalize(Entry)
    assert_type(normalized, dict[str, object] | list[dict[str, object]] | None)
    if isinstance(reader, lc.records.Reader):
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
    assert_type(lc.arrow.Settings.formats, None)
    assert_type(lc.arrow.Settings.text_sources, None)
    decoder = json.JsonFormat()
    formats = {"a": decoder, ("b", "c"): None}
    settings = lc.arrow.Settings(formats=formats, text_sources={"a": arrow.LargeUtf8()})
    if settings.formats is not None:
        assert_type(settings.formats[("a",)], json.JsonFormat | None)
    if settings.text_sources is not None:
        assert_type(settings.text_sources["a"], type[lc.Utf8])
    assert_type(replace(settings, formats=settings.formats), lc.arrow.Settings)


def check_runtime_signatures_and_optional_output() -> None:
    assert "model" in get_type_hints(lc.records.Reader.normalize)
    assert "predicates" in get_type_hints(Entry.compile)
    assert "rules" in get_type_hints(lc.extend)
    _, rows = lc.records.read([{"x": 1, "name": "demo"}]).normalize(Entry)
    if rows is not None:
        assert_type(rows[0]["x"], object)


class SingleCursor(lc.records.SingleReader[lc.records.Settings]):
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
    settings = lc.json.Settings(formats=formats)
    assert_type(replace(settings, formats=formats), lc.json.Settings)
    assert_type(lc.json.read(b"[]", formats=formats), lc.json.Reader)
    assert "rule" in get_type_hints(lc.Component)
    assert_type(lc.Component("days", lc.Ge(1)), lc.Component)
    report = lc.records.read_one({}).validate(Entry)
    for error in (lc.ValidationError, lc.SchemaMismatchError, lc.UnsupportedOperationError):
        assert get_type_hints(error.__init__)["report"] is lc.ValidationReport
        assert_type(error(report).report, lc.ValidationReport)


def check_reader_contract(source: lc.arrow.Reader) -> None:
    from licanius_api._adapter_protocol import ReportPayload

    def accept_report(raw: ReportPayload) -> None:
        pass

    accept_report(("data", 0, 0, (), 0, (), 1, (), None))
    accept_report(("metadata", 0, (), 0, (), None))
    options = lc.ValidationOptions(max_workspace_bytes=1_000_000, max_errors=2)
    schema = ProjectionSource.compile()
    report = lc.records.read([{"qty": 1}]).validate(schema, options=options)
    assert_type(report.workspace.managed_bytes, int)
    assert_type(report.execution.effective_workers, int)
    assert_type(lc.json.read(b"[]").normalize(schema, names="alias")[1], list[dict[str, object]] | None)
    assert_type(source.normalize(schema, coerce=True, max_output_bytes=1024)[1], lc.arrow.ArrowTable | None)
    assert_type(source.estimate_workspace(schema, operation="normalize"), lc.WorkspaceEstimate | lc.UnsupportedReason)


def check_namespaced_imports(source: object) -> None:
    from licanius.arrow import ArrowTable, Reader, Settings, read
    from licanius_api.records import read_one
    from licanius.json import JsonFormat

    assert_type(read(source), Reader[Settings])
    assert_type(lc.arrow.read(source).normalize(Entry)[1], ArrowTable | None)
    assert_type(read_one({"x": 1}).normalize(Entry)[1], dict[str, object] | None)
    assert_type(lc.json.read(b"[]", formats={"payload": JsonFormat()}).settings, lc.json.Settings)
    assert_type(lc.records.read([{"x": 1}]).settings, lc.records.Settings)


class DecodedItem(lc.json.Model):
    quantity: int


class EmbeddedOrder(lc.records.Model):
    items = lc.List(lc.Struct(DecodedItem)).format(lc.json.JsonFormat())


def check_public_namespace_contract() -> None:
    decoded = lc.records.read_one({"items": '[{"quantity": 2}]'}).normalize(EmbeddedOrder)
    assert_type(decoded[1], dict[str, object] | None)

    records_factory = lc.records.read
    single_factory = lc.records.read_one
    json_factory = lc.json.read
    arrow_factory = lc.arrow.read
    assert_type(records_factory([]).settings, lc.records.Settings)
    assert_type(single_factory({}), lc.records.SingleReader)
    assert_type(json_factory(b"[]", large_string_cache=True).settings, lc.json.Settings)
    assert_type(arrow_factory(None, max_batches=1).settings, lc.arrow.Settings)
    assert_type(arrow_factory(None).check_schema(AdapterEntry, object()), lc.ValidationReport)
    assert_type(api.records.read_one({}).validate(DecodedItem), lc.ValidationReport)


class ArrowMetadata(TypedDict):
    label: arrow.LargeUtf8


class ArrowEnvelope(arrow.Model):
    metadata: ArrowMetadata
    coefficients = lc.List(arrow.Decimal32(precision=5, scale=2))


class EmbeddedRecordsEntry(lc.records.Model):
    value: int


class RecordsWithEmbeddedEntry(lc.records.Model):
    payload = lc.Struct(EmbeddedRecordsEntry).format(json.JsonFormat())


def check_review_regression_interfaces() -> None:
    assert_type(lc.records.read_one({"payload": b'{"value":2}'}).validate(RecordsWithEmbeddedEntry), lc.ValidationReport)
    assert_type(lc.arrow.read(None).check_support(ArrowEnvelope), lc.SupportResult)
    assert_type(lc.json.read(b"[]").normalize(EmbeddedRecordsEntry)[1], list[dict[str, object]] | None)


class StrictOnlyJson(lc.ValidationModel):
    binary: bytes | None
    count: int


class ReviewNeutralDict(TypedDict):
    item: EmbeddedRecordsEntry


class ReviewEnvelope(lc.records.Model):
    payload = lc.Struct(ReviewNeutralDict).format(json.JsonFormat())


class ReviewAliasedText(lc.json.Model, extra="ignore"):
    value: Annotated[str, lc.Alias("description", accept=("v",))]


def check_json_coercion_and_canonical_output() -> None:
    mixed = lc.json.read(b'[{"binary":null,"count":"2"}]')
    assert_type(mixed.normalize(StrictOnlyJson, coerce=True)[1], list[dict[str, object]] | None)
    assert_type(lc.json.read(b'[]').normalize(ReviewAliasedText, names="alias")[1], list[dict[str, object]] | None)


def check_embedded_estimate_and_streaming(rows: Iterator[dict[str, object]]) -> None:
    reader = lc.records.read(rows)
    estimate = reader.estimate_workspace(ReviewEnvelope)
    if isinstance(estimate, lc.WorkspaceEstimate):
        assert_type(estimate.required_bytes, int | None)
        if estimate.required_bytes is not None:
            assert_type(lc.ValidationOptions(max_workspace_bytes=estimate.required_bytes), lc.ValidationOptions)
    assert_type(reader.validate(ReviewEnvelope, options=lc.ValidationOptions(max_workspace_bytes=2_000_000)), lc.ValidationReport)
    assert_type(reader.normalize(ReviewEnvelope)[1], list[dict[str, object]] | None)


def check_embedded_sources_and_required_defaults() -> None:
    text = lc.records.read_one({"payload": '{"item":{"value":5}}'})
    data = lc.records.read_one({"payload": b'{"item":{"value":5}}'})
    assert_type(text.normalize(ReviewEnvelope)[1], dict[str, object] | None)
    assert_type(data.validate(ReviewEnvelope), lc.ValidationReport)
    report, row = lc.records.read_one({"items": b'[{"quantity":2}]'}).normalize(EmbeddedOrder)
    if report.valid and row is not None:
        assert_type(lc.records.read_one(row).validate(EmbeddedOrder), lc.ValidationReport)


def check_current_reader_namespaces() -> None:
    assert_type(lc.json.read(b"[]"), lc.json.Reader)
    assert_type(lc.records.read([]), lc.records.Reader)
    assert_type(lc.arrow.read(None), lc.arrow.Reader)


class InheritedReaderLimits(lc.records.Settings):
    size: Annotated[int, lc.Gt(0)] = 2


class TightReaderLimits(InheritedReaderLimits):
    size: Annotated[int, lc.Le(4)] = 3
    max_rows: int | None = 16


class UnicodeJsonSettings(lc.json.Settings):
    label: Annotated[str, lc.MinLength(1)]


class PlainSettings(lc.records.Settings):
    count: int
    ratio: float
    text: str


class AliasedRuleModel(lc.ValidationModel):
    quantity: Annotated[int, lc.Alias("qty"), lc.Ge(1)]


def check_reader_followup_types() -> None:
    # Long alias diagnostics and unsupported capability paths.
    reader = lc.json.read(b'[{"qty":0}]')
    report = reader.validate(AliasedRuleModel)
    assert_type(report.errors[0].path, tuple[str | int, ...])
    support = reader.check_support(AliasedRuleModel)
    if support.reason is not None:
        assert_type(support.reason.path, tuple[str | int, ...] | None)

    # Inherited validation, scalar domains and JSON-only string settings.
    assert_type(replace(TightReaderLimits(), size=4, max_rows=16), TightReaderLimits)
    assert_type(UnicodeJsonSettings(label="é").label, str)
    assert_type(PlainSettings(count=1, ratio=0.0, text="ok").count, int)

    # Benchmark calls use the same typed schema and reader as applications.
    schema = AliasedRuleModel.compile()
    assert_type(reader.validate(schema), lc.ValidationReport)
    assert_type(reader.normalize(schema), tuple[lc.ValidationReport, list[dict[str, object]] | None])

    # Rules bind to the Python name of the aliased field.
    rule = lc.Monotonic("ascending", lc.FieldRef("quantity"))
    assert_type(AliasedRuleModel.compile(dataset_rules=(rule,)), lc.CompiledSchema)

    # Reusing an observed reservation and narrowing an optional estimate.
    embedded = lc.records.read_one({"items": br"[\ud800]"})
    checked = embedded.validate(EmbeddedOrder)
    assert_type(lc.ValidationOptions(max_workspace_bytes=checked.workspace.managed_bytes), lc.ValidationOptions)
    estimate = embedded.estimate_workspace(EmbeddedOrder)
    if isinstance(estimate, lc.WorkspaceEstimate) and estimate.required_bytes is not None:
        assert_type(estimate.required_bytes, int)


class BinaryJsonSettings(json.Settings):
    token: Annotated[bytes, lc.OneOf(b"yes", b"no")]
    label: Annotated[str, lc.MinLength(1)]


class BoundedRecordsSettings(InheritedReaderLimits):
    max_rows: int | None = 100


def check_settings_and_diagnostic_types() -> None:
    binary = BinaryJsonSettings(token=b"yes", label="café")
    assert_type(replace(binary, token=b"no").token, bytes)
    assert_type(replace(BoundedRecordsSettings(), max_rows=2), BoundedRecordsSettings)

    reader = json.read(b'[{"qty":0}]')
    report = reader.validate(AliasedRuleModel)
    issue = report.errors[0]
    assert_type(issue.path_truncated, bool)
    assert_type(issue.path, tuple[str | int, ...])
    assert_type(issue.source_name, str | None)
    if issue.source_name is not None:
        assert_type(issue.source_name.encode("utf-8"), bytes)
    assert_type(issue.rule_id, str | None)

    unsupported = reader.check_support(EmbeddedOrder).reason
    if unsupported is not None and unsupported.path is not None:
        assert_type(unsupported.path, tuple[str | int, ...])

    estimate = reader.estimate_workspace(AliasedRuleModel)
    if isinstance(estimate, lc.WorkspaceEstimate) and estimate.required_bytes is not None:
        assert_type(lc.ValidationOptions(max_workspace_bytes=estimate.required_bytes), lc.ValidationOptions)


class ReviewSettings(lc.BaseSettings):
    count: Annotated[int, lc.Gt(0)] = 1


def check_arrow_review_interfaces(reader: arrow.Reader) -> None:
    # Settings declarations are constructed with instantiated constraints.
    assert_type(ReviewSettings(count=2).count, int)

    report, table = reader.normalize(Entry)
    if report.errors:
        issue = report.errors[0]
        # Clipped nested coordinates and independent unexpected-key names.
        assert_type(issue.path, tuple[str | int, ...])
        assert_type(issue.path_truncated, bool)
        assert_type(issue.source_name, str | None)
        # Rule identifiers and original Arrow metadata positions.
        assert_type(issue.rule_id, str | None)
        assert_type(issue.source_index, int | None)

    support = reader.check_support(Entry, operation="check_schema")
    if support.reason:
        assert_type(support.reason.path, tuple[str | int, ...] | None)
    normalization = reader.check_support(Entry, operation="normalize", coerce=True)
    assert_type(normalization, lc.SupportResult)

    estimate = reader.estimate_workspace(Entry)
    if isinstance(estimate, lc.WorkspaceEstimate) and estimate.required_bytes is not None:
        assert_type(estimate.required_bytes, int)

    if table is not None:
        assert_type(table.to_pylist(), list[dict[str, object]])
    summary = records.read([{"x": 0}]).validate(Entry, options=lc.ValidationOptions(summarize=True))
    assert_type(summary.failure_summary, tuple[lc.FailureCount, ...] | None)


class StreamSettings(arrow.Settings):
    window: Annotated[int, lc.Gt(0)]


class CheckedStream(arrow.Reader[StreamSettings]):
    settings: StreamSettings = StreamSettings(window=1)

    def open_source(self) -> AbstractContextManager[object]:
        return nullcontext(object())


def check_stream_integrity_types(source: object, metadata: object) -> None:
    # Source names and batch compatibility are checked at runtime.
    reader = arrow.read(source)
    assert_type(reader.check_schema(Entry, metadata), lc.ValidationReport)
    assert_type(reader.normalize(Entry), tuple[lc.ValidationReport, arrow.ArrowTable | None])

    options = lc.ValidationOptions(max_errors=1, summarize=True)
    report = reader.validate(Entry, options=options)
    for issue in report.errors:
        assert_type(issue.source_index, int | None)
        assert_type(issue.field_index, int | None)
    assert_type(report.failure_summary, tuple[lc.FailureCount, ...] | None)


def check_path_and_settings_types(issue: lc.ValidationIssue) -> None:
    assert_type(issue.path, tuple[str | int, ...])
    assert_type(issue.source_name, str | None)
    assert_type(issue.path_truncated, bool)

    constraint: lc.Gt[int] = lc.Gt(0)
    assert_type(constraint.value, int)
    assert_type(CheckedStream().settings, StreamSettings)
    assert_type(StreamSettings(window=2).window, int)

    reader = records.read([{"x": 2, "name": "ok"}])
    options = lc.ValidationOptions(summarize=True)
    assert_type(reader.estimate_workspace(Entry, options=options), lc.WorkspaceEstimate | lc.UnsupportedReason)
    assert_type(reader.validate(Entry, options=options).failure_summary, tuple[lc.FailureCount, ...] | None)


class OutputInterval(lc.ValidationModel):
    delta: lc.YearMonthInterval


class CheckedMetadataSettings(arrow.Settings):
    count: Annotated[int, lc.Gt(0)] = 1


def check_arrow_schema_contracts(source: object, metadata: object) -> None:
    reader = arrow.read(source)
    assert_type(reader.validate(Entry), lc.ValidationReport)
    assert_type(reader.check_schema(Entry, metadata), lc.ValidationReport)
    report = reader.check_schema(Entry, metadata, options=lc.ValidationOptions(max_errors=0))
    assert_type(report.workspace.managed_bytes, int)
    assert_type(report.errors, tuple[lc.ValidationIssue, ...])
    try:
        assert_type(reader.normalize(Entry), tuple[lc.ValidationReport, arrow.ArrowTable | None])
    except lc.UnsupportedInputError as error:
        assert_type(error, lc.UnsupportedInputError)

    support = reader.check_support(OutputInterval, operation="normalize")
    assert_type(support.reason, lc.UnsupportedReason | None)
    estimate = reader.estimate_workspace(Entry, operation="check_schema")
    if isinstance(estimate, lc.WorkspaceEstimate):
        assert_type(estimate.required_bytes, int | None)
        assert_type(estimate.categories, tuple[tuple[str, int], ...])

    constraint: lc.Gt[int] = lc.Gt(0)
    assert_type(constraint.value, int)
    assert_type(CheckedMetadataSettings(count=1).count, int)


class ProjectedCount(lc.ValidationModel, extra="ignore"):
    count: int


class ArrowBoundarySettings(arrow.Settings):
    count: Annotated[int | None, lc.Gt(0)] = None


def check_arrow_source_boundaries(table: arrow.ArrowTable, metadata: object, source: object) -> None:
    # Metadata stays independent of the source and gives a schema-stage report.
    reader = arrow.read(table)
    report = reader.check_schema(ProjectedCount, metadata)
    assert_type(report.stage, lc.ValidationStage | None)
    assert_type(report.errors[0].source_name, str | None)
    assert_type(report.errors[0].code, lc.DiagnosticCode)
    assert_type(report.rows_examined, int)
    assert_type(report.workspace, lc.WorkspaceUsage)

    # Structural input errors and direct stream exceptions remain exceptions.
    try:
        result = arrow.read(source).normalize(ProjectedCount)
        assert_type(result[1], arrow.ArrowTable | None)
    except lc.UnsupportedInputError as error:
        assert_type(error, lc.UnsupportedInputError)
    except (MemoryError, KeyboardInterrupt, SystemExit) as error:
        assert_type(error, MemoryError | KeyboardInterrupt | SystemExit)

    settings = ArrowBoundarySettings(count=1)
    assert_type(settings.count, int | None)


class AlternateCount(lc.ValidationModel, extra="ignore"):
    count: Annotated[int, lc.Alias("number", accept=("COUNT",))]


def check_arrow_capsule_projection(source: object, metadata: object) -> None:
    reader = arrow.read(source, max_batches=1)
    try:
        assert_type(reader.validate(AlternateCount).errors, tuple[lc.ValidationIssue, ...])
    except lc.UnsupportedInputError as malformed:
        assert_type(malformed, lc.UnsupportedInputError)
    report = reader.check_schema(AlternateCount, metadata)
    assert_type(report.errors[0].code, lc.DiagnosticCode)
    assert_type(report.stage, lc.ValidationStage | None)

    try:
        assert_type(reader.normalize(AlternateCount), tuple[lc.ValidationReport, arrow.ArrowTable | None])
    except lc.LimitExceededError as limited:
        assert_type(limited.limit, int)

    support = reader.check_support(AlternateCount, operation="check_schema")
    assert_type(support.reason, lc.UnsupportedReason | None)
    budget = reader.estimate_workspace(AlternateCount, operation="check_schema")
    assert_type(budget, lc.WorkspaceEstimate | lc.UnsupportedReason)
    assert_type(report.workspace.managed_bytes, int)


def check_arrow_normalization_boundaries(source: object, metadata: object) -> None:
    reader = arrow.read(source)
    # A sliced root still returns the same report and table types.
    report, table = reader.normalize(ProjectedCount)
    assert_type(report.rows_examined, int)
    assert_type(table, arrow.ArrowTable | None)

    # Original buffer layout failures propagate separately from data findings.
    try:
        assert_type(reader.normalize(ProjectedCount)[0], lc.ValidationReport)
    except lc.UnsupportedInputError as invalid_layout:
        assert_type(invalid_layout, lc.UnsupportedInputError)

    # Schema-derived workspace can fail before any batch is inspected.
    try:
        reader.check_schema(ProjectedCount, metadata, options=lc.ValidationOptions(max_workspace_bytes=1024))
    except lc.MemoryBudgetError as too_wide:
        assert_type(too_wide.required_bytes, int | None)
        assert_type(too_wide.budget_bytes, int)

    try:
        assert_type(reader.normalize(AlternateCount, names="alias")[1], arrow.ArrowTable | None)
    except MemoryError as output_allocation:
        assert_type(output_allocation, MemoryError)

    # Feed an exact schema-based workspace estimate back into execution.
    estimate = reader.estimate_workspace(ProjectedCount, operation="validate")
    if isinstance(estimate, lc.WorkspaceEstimate) and estimate.required_bytes is not None:
        options = lc.ValidationOptions(max_workspace_bytes=estimate.required_bytes)
        assert_type(reader.validate(ProjectedCount, options=options).workspace.managed_bytes, int)


def csv_stream_types() -> None:
    reader = lc.csv.read(b"x,name\n1,one\n", trim="both")
    assert_type(reader.check_support(Entry, operation="events", max_row_errors=2), lc.SupportResult)
    with reader.open_csv_events(Entry, coerce=True, include_raw=True) as events:
        assert_type(events.progress.rows_examined, int)
        assert_type(events.rows_rejected, int | None)
        for event in events:
            assert_type(event.start, int)
            assert_type(event.raw_bytes, bytes | None)
            assert_type(event.row, dict[str, object] | None)
    with reader.open_valid_rows(Entry, include_source_position=True) as located:
        assert_type(next(located).row_index, int)
    with reader.open_valid_batches(Entry, batch_rows=2) as batches:
        assert_type(next(batches), list[dict[str, object]])
    assert_type(lc.csv.preview(b"1\n", rows=1).rows, list[list[str]])
    assert_type(lc.csv.sniff(b"x,y\n1,2\n").delimiter, str | None)
