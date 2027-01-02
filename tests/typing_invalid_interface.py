# pyright: strict
"""Each marked line must be rejected by both type checkers."""

from collections import UserDict
from collections.abc import Iterable, Mapping
from contextlib import AbstractContextManager, nullcontext
from typing import Annotated, ClassVar
from typing_extensions import TypedDict as BackportTypedDict

import licanius as lc
import licanius.arrow as arrow
import licanius.json as json
import licanius.records as records


class Entry(lc.ValidationModel):
    x: int


class BadBatch(records.Reader[lc.records.Settings, dict[str, object], list[dict[str, object]]]):  # error
    pass


class BadSingle(records.SingleReader[lc.records.Settings, Iterable[dict[str, object]]]):  # error
    pass


class BadLegacyBatch(records.Reader[lc.records.Settings, Iterable[dict[str, object]], list[dict[str, object]]]):  # error
    pass


class BatchReader(lc.records.Reader):
    def open_source(self) -> AbstractContextManager[Iterable[Mapping[str, object]]]:
        return nullcontext([{"x": 1}])


class SingleReader(lc.records.SingleReader):
    def open_source(self) -> AbstractContextManager[Mapping[str, object]]:
        return nullcontext({"x": 1})


class BadMixedReader(SingleReader, BatchReader):  # error
    pass


class BackportRow(BackportTypedDict):
    x: int


def check_remaining_contracts(row: BackportRow) -> None:
    lc.Struct(row)  # error
    lc.ValidationError({"x": 1})  # error
    lc.SchemaMismatchError("broken")  # error
    lc.UnsupportedOperationError(None)  # error
    lc.Component("days", lc.Ge(1.5))  # error
    formats = {("item", 1): json.JsonFormat()}
    lc.json.Settings(formats=formats)  # error
    lc.records.read([], formats=formats)  # error


def check_invalid(report: lc.ValidationReport, issue: lc.ValidationIssue) -> None:
    lc.Int64().where(lc.MinLength(1))  # error
    lc.Int64().where(lc.Gt(0.5))  # error
    lc.String().nullable().where(lc.Gt(1))  # error
    lc.String().where(object())  # error
    lc.String().where(lc.OneOf(b"x"))  # error
    lc.Bool().where(lc.Eq(1))  # error
    lc.Binary().where(lc.Pattern("x"))  # error
    lc.List(str).where(lc.MinByteLength(2))  # error
    lc.Struct(Entry).where(lc.MaxLength(2))  # error
    lc.Time32("s").where(lc.Gt(0))  # error
    lc.Time64("ns").where(lc.MultipleOf(lc.Ticks(2)))  # error
    lc.Decimal(precision=9, scale=2).where(lc.Min(lc.Ticks(1)))  # error
    lc.Int64().format("bad")  # error
    lc.Int64().format(json.JsonFormat())  # error
    lc.List(int).format("bad")  # error
    lc.extend(object())  # error
    lc.Time32("ns")  # error
    lc.Timestamp("seconds")  # error
    lc.Pattern("a", mode="typo")  # error
    ref = lc.FieldRef("x")
    lc.Compare(ref, "typo", ref)  # error
    expr = lc.Compare(ref, "==", ref)
    lc.RowPredicate("id", expr, on_null="typo")  # error
    lc.Monotonic("id", ref, on_null="typo")  # error
    records.read_one({"x": 1}, formats={"x": "bad"})  # error
    json.Settings(formats={1: json.JsonFormat()})  # error
    arrow.Settings(text_sources={"x": int})  # error
    json.read("[]")  # error
    lc.records.read_one({"x": 1}).validate(int)  # error
    lc.records.read_one({"x": 1}).normalize(Entry, names="typo")  # error
    lc.records.read([]).check_support(Entry, operation="typo")  # error
    lc.records.Settings(max_rows="fast")  # error
    lc.records.Settings().max_rows = 5  # error
    lc.ValidationReport()  # error
    lc.CompiledSchema()  # error
    lc.ValidationIssue()  # error
    Entry(x=1)  # error
    report.errors = ()  # error
    report.rows_examined = -1  # error
    report.failure_summary = ()  # error
    issue.code = lc.DiagnosticCode.MISSING_FIELD  # error
    lc.ValidationStatus.TYPO  # error


class InvalidProjection(Entry, project={"x": lc.Int64()}):  # error
    pass


class InvalidProjectionName(Entry, project={1: lc.exclude()}):  # error
    pass


def check_invalid_projection(entry: Entry) -> None:
    lc.extend()  # error
    lc.extend(from_=None)  # error
    lc.extend(from_=int)  # error
    lc.extend(from_=entry)  # error
    lc.exclude(if_present="bad")  # error
    lc.extend(arrow.Dictionary(1))  # error
    lc.Projection()  # error


wrong_named_operations = {"x": lc.exclude(), "label": lc.Int64()}


class InvalidNamedProjection(Entry, project=wrong_named_operations):  # error
    pass


wrong_custom_mapping: UserDict[int, lc.Projection] = UserDict({1: lc.exclude()})


class InvalidCustomMappingProjection(Entry, project=wrong_custom_mapping):  # error
    pass


def check_reader_contracts(reader: lc.records.SingleReader | lc.records.Reader) -> None:
    if isinstance(reader, lc.records.Reader):
        _, rows = reader.normalize(Entry)
        if rows is not None:
            rows["x"]  # error
    lc.records.Reader()  # error
    lc.records.SingleReader()  # error
    lc.json.Reader()  # error
    lc.arrow.Reader()  # error


def check_struct_and_storage() -> None:
    lc.Struct(int)  # error
    lc.Struct(dict)  # error
    lc.List(int).item = str  # error
    lc.Struct(Entry).model = Entry  # error
    arrow.Dictionary(lc.Float32)  # error
    arrow.RunEndEncoded(lc.UInt16)  # error
    lc.String().where(arrow.Dictionary(lc.Bool))  # error
    lc.Binary().where(arrow.RunEndEncoded(lc.Int8))  # error


def check_settings_and_signatures(settings: lc.arrow.Settings) -> None:
    settings.formats = {"key": json.JsonFormat()}  # error
    if settings.formats is not None:
        settings.formats["key"]  # error
    lc.records.Settings(formats={"key": object()})  # error
    lc.arrow.Settings(text_sources={"key": lc.Int64()})  # error
    Entry.compile(predicates=(lc.SequenceStep("x", lc.FieldRef("x")),))  # error
    lc.records.read([]).normalize({"x": 1})  # error
    _, rows = lc.records.read([]).normalize(Entry)
    rows[0]  # error


def reject_retired_interfaces(reader: lc.arrow.Reader, report: lc.ValidationReport) -> None:
    from licanius_api._adapter_protocol import ReportPayload

    def accept_report(raw: ReportPayload) -> None:
        pass

    accept_report((0, 0, (), 0, (), 1, 1, (), None))  # error
    accept_report(("data", 0, 0, (), 0, (), 1, 1, (), None))  # error
    lc.Column("qty")  # error
    schema = Entry.compile()
    schema.records.validate([])  # error
    schema.arrow.validate(None)  # error
    schema.json.validate(b"[]")  # error
    schema.estimate_workspace(mode="rows")  # error
    reader.normalize(schema, output_schema_bytes=64)  # error
    reader.validate(schema, max_output_bytes=100)  # error
    lc.records.read([]).validate(schema, memory_budget=1024)  # error
    report.managed_bytes  # error
    report.capacities  # error
    report.effective_workers  # error


def reject_removed_and_mismatched_reader_calls() -> None:
    lc.records([{"x": 1}])  # error
    lc.record({"x": 1})  # error
    lc.json(b"[]")  # error
    lc.arrow(None)  # error
    lc.RecordsReader  # error
    lc.JsonSettings  # error
    lc.ArrowTable  # error
    lc.records.read_one([{"x": 1}])  # error
    lc.json.read("[]")  # error
    lc.arrow.Settings(max_rows=5)  # error
    from licanius_records import records as old_records  # error
    from licanius_json import JsonFormat as old_format  # error
    from licanius_arrow import ArrowReader as old_arrow  # error


def reject_namespace_contract_mismatches(single: lc.records.SingleReader, batch: lc.records.Reader) -> None:
    lc.Struct(Entry).format(lc.json.Settings())  # error
    lc.records.read(b"[]")  # error
    lc.json.read([{"x": 1}])  # error
    lc.arrow.read(None, large_string_cache=True)  # error
    lc.records.read_one({}, max_rows=2)  # error
    lc.json.Settings(max_batches=2)  # error
    batch.settings = lc.json.Settings()  # error
    single.settings = lc.arrow.Settings()  # error
    lc.records.read([]).check_schema(Entry, object())  # error
    lc.records.read_one({}, formats={"items": lc.json.Reader})  # error


def reject_mismatched_namespaced_sources() -> None:
    lc.records.read_one(b'{"payload":{"value":2}}')  # error
    lc.json.read(b"[]").normalize(Entry, formats={"payload": lc.json.JsonFormat()})  # error


def reject_json_coercion_and_canonical_output_arguments() -> None:
    lc.json.read(b"[]").validate(Entry, coerce="true")  # error
    lc.json.read(b"[]").normalize(Entry, names="external")  # error


def reject_unnarrowed_embedded_estimate_and_invalid_rows(estimate: lc.WorkspaceEstimate) -> None:
    lc.ValidationOptions(max_workspace_bytes=estimate.required_bytes)  # error
    lc.records.read(iter([b'{"payload":[1]}']))  # error


def reject_invalid_embedded_models_and_formats(row: dict[str, object] | None) -> None:
    lc.Struct(Entry).format(lc.json.Settings())  # error
    lc.records.read_one({}).validate(b'{"payload":[1]}')  # error
    lc.records.read_one(row).validate(Entry)  # error


def reject_obsolete_reader_names_in_roadmap() -> None:
    lc.columns.read({"x": range(3)})  # error
    lc.ndjson  # error
    lc.tuples  # error
    lc.objects  # error
    lc.parquet  # error


class NegativeSettingsParent(lc.records.Settings):
    size: Annotated[int, lc.Gt(0)] = 1


class NegativeSettingsChild(NegativeSettingsParent):
    size: int = 2


class NegativeJsonSettings(lc.json.Settings):
    label: Annotated[str, lc.MinLength(1)]


class NegativeScalarSettings(lc.records.Settings):
    count: int
    ratio: float
    label: str


def reject_reader_followup_types(estimate: lc.WorkspaceEstimate) -> None:
    reader = lc.json.read(b"[]")
    report = reader.validate(Entry)
    report.errors[0].path[0] = "alias"  # error
    reader.check_support(Entry, operation="check-json")  # error
    NegativeSettingsChild(size="2")  # error
    NegativeJsonSettings(label=b"text")  # error
    NegativeScalarSettings(count=1, ratio=0.0, label=b"text")  # error
    reader.validate(Entry, max_errors=1)  # error
    lc.FieldRef(("quantity",))  # error
    lc.ValidationOptions(max_workspace_bytes="unknown")  # error
    budget: int = estimate.required_bytes  # error


class InvalidBinaryJsonSettings(json.Settings):
    token: Annotated[bytes, lc.OneOf(b"yes", b"no")]


class MaskedReaderSettings(NegativeSettingsParent):
    size: ClassVar[int] = 0  # error


def reject_settings_and_diagnostic_types(issue: lc.ValidationIssue, reason: lc.UnsupportedReason,
                                         estimate: lc.WorkspaceEstimate | lc.UnsupportedReason) -> None:
    InvalidBinaryJsonSettings(token="yes")  # error
    issue.path = ["data", 0]  # error
    issue.source_name = b"unexpected"  # error
    extra_name: str = issue.source_name  # error
    reason.path = ("data",)  # error
    issue.rule_id = 17  # error
    lc.ValidationOptions(max_workspace_bytes=estimate.required_bytes)  # error


class ArrowReviewSettings(lc.BaseSettings):
    count: Annotated[int, lc.Gt(0)] = 1


def reject_invalid_arrow_review_calls(reader: arrow.Reader, issue: lc.ValidationIssue,
                                      reason: lc.UnsupportedReason, estimate: lc.WorkspaceEstimate,
                                      table: arrow.ArrowTable) -> None:
    ArrowReviewSettings(count=lc.Gt)  # error
    issue.path[1] = "wrong"  # error
    alias: str = reason.path  # error
    issue.source_index = "0"  # error
    reader.check_support(Entry, operation="coerce_text", coerce=True)  # error
    issue.path_truncated = "yes"  # error
    issue.rule_id = ("rule", 0)  # error
    lc.ValidationOptions(max_workspace_bytes=estimate.required_bytes)  # error
    table.to_pydict()  # error
    records.read([{"x": 0}]).validate_rows(Entry, summarize=True)  # error


class CheckedSettings(arrow.Settings):
    window: Annotated[int, lc.Gt(0)]


class OverridesSettingsHook(CheckedSettings):
    def __post_init__(self) -> None:  # error
        pass


def reject_stream_integrity_types(source: object, metadata: object, issue: lc.ValidationIssue) -> None:
    reader = arrow.read(source)
    reader.check_schema(Entry, schema=metadata, names="alias")  # error
    output: arrow.ArrowTable = reader.normalize(Entry)[1]  # error
    source_index: int = issue.source_index  # error
    duplicate_owner: str = issue.field_index  # error
    path: tuple[str, ...] = issue.path  # error
    constraint: lc.Gt[int] = lc.Gt[int]  # error
    CheckedSettings(2)  # error
    records.read([{"x": 2}]).estimate_workspace(Entry, summarize=True)  # error
    records.read([{"x": 2}]).validate(Entry, summarize=True)  # error


def reject_arrow_schema_arguments(reader: arrow.Reader, metadata: object) -> None:
    reader.validate(metadata)  # error
    reader.check_schema(Entry, metadata, max_errors=0)  # error
    failure: lc.UnsupportedInputError = UnicodeDecodeError("utf-8", b"", 0, 0, "invalid")  # error
    reason: lc.UnsupportedReason = reader.check_support(Entry, operation="normalize")  # error
    estimate: lc.WorkspaceEstimate = reader.estimate_workspace(Entry, operation="check_schema")  # error
    constraint: lc.Gt[int] = lc.PositiveInt  # error
    CheckedSettings(window=1, __post_init__=lambda: None)  # error


class ProjectedCount(lc.ValidationModel, extra="ignore"):
    count: int


class ArrowBoundarySettings(arrow.Settings):
    count: Annotated[int | None, lc.Gt(0)] = None


def reject_arrow_source_boundary_types(reader: arrow.Reader, metadata: object) -> None:
    reader.check_schema(metadata, ProjectedCount)  # error
    reader.check_schema(ProjectedCount, metadata, ignore_root_extension=True)  # error
    code: lc.DiagnosticCode = "physical_type"  # error
    interrupt: lc.ProducerError = KeyboardInterrupt()  # error
    null_root: lc.ProducerError = lc.UnsupportedInputError("null root")  # error
    ArrowBoundarySettings(count="1")  # error
    report = reader.check_schema(ProjectedCount, metadata)
    name: str = report.errors[0].source_name  # error


def reject_arrow_capsule_projection_types(reader: arrow.Reader, metadata: object) -> None:
    structural_error: lc.ProducerError = lc.UnsupportedInputError("invalid name")  # error
    reader.check_schema(ProjectedCount, schema=metadata, trust_schema_attribute=True)  # error
    arrow.read(metadata, max_batches="1")  # error
    lc.Alias("number", accept=("COUNT", 1))  # error
    reader.check_schema(ProjectedCount, metadata, max_workspace_bytes=512)  # error
    normalized: arrow.ArrowTable = reader.normalize(ProjectedCount)  # error


def reject_arrow_normalization_boundary_types(reader: arrow.Reader, metadata: object) -> None:
    output_rows: list[dict[str, int]] = reader.normalize(ProjectedCount)[1]  # error
    invalid_layout: lc.ValidationError = lc.UnsupportedInputError("invalid Arrow child")  # error
    reader.check_schema(ProjectedCount, metadata, options=lc.ValidationOptions(max_workspace_bytes="1024"))  # error
    failed_projection: lc.ValidationReport = MemoryError("could not allocate typed Arrow output")  # error
    reader.validate(ProjectedCount, options=reader.estimate_workspace(ProjectedCount))  # error

visit_limit: int = arrow.Settings().max_logical_visits  # error

lc.csv.read(b"").open_valid_batches(Entry)  # error
lc.csv.read(b"").open_invalid_rows(Entry, names="alias")  # error
lc.csv.read(b"").open_csv_events(Entry, include_raw="yes")  # error
lc.csv.sniff("x,y")  # error
