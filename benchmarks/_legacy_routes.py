"""Oracle harness for the engine conformance suites and benchmarks written before 0.13.

Phase 0.13 removed the schema-first entry points. These suites still encode
the engine guarantees (rows, paths, codes, counts, limits and output). This
module runs each historical call through the 0.13 readers and converts the
unified report back to the flat 0.12 shape the assertions use. It is not part
of any distribution and adds no public API.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from importlib import import_module
from typing import Any


class _Licanius:
    """Import licanius on first use, after a benchmark worker selects its installation."""

    def __getattr__(self, name: str) -> Any:
        # A worker chooses its installation before the first lookup. Keep
        # the actual module from then on, as an ordinary import would.
        global lc
        lc = import_module("licanius")
        return getattr(lc, name)


lc: Any = _Licanius()

_BUDGET = 64 * 1024**2


@dataclass(frozen=True)
class Issue:
    row: int | None
    field_index: int | None
    field: str | None
    code: str
    path: tuple[str | int, ...] = ()
    path_truncated: bool = False
    rule_id: str | None = None
    component: str | None = None

    _source: Any = field(default=None, compare=False, repr=False)

    def __str__(self) -> str:
        return str(self._source)

    def render_path(self) -> str:
        from licanius_api._diagnostics import render_issue_path

        return render_issue_path(self.path, self.path_truncated)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__") or name == "_source":
            raise AttributeError(name)
        return getattr(self._source, name)


@dataclass(frozen=True)
class Report:
    rows_examined: int
    error_count: int | None
    errors: tuple[Issue, ...]
    valid: bool
    truncated: bool
    managed_bytes: int
    capacities: tuple[tuple[str, int], ...]
    requested_workers: int = field(default=1, compare=False)
    effective_workers: int | None = field(default=None, compare=False)
    simd_backends: tuple[str, ...] = field(default=(), compare=False)
    failure_summary: tuple[lc.FailureCount, ...] | None = None
    unsupported: lc.UnsupportedReason | None = None
    report: Any = field(default=None, compare=False, repr=False)

    def raise_for_errors(self) -> None:
        """Raise like 0.12, with this legacy report attached to the exception."""
        try:
            self.report.raise_for_errors()
        except lc.LicaniusError as error:
            error.report = self  # type: ignore[attr-defined]
            raise

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__") or name == "report":
            raise AttributeError(name)
        return getattr(self.report, name)


@dataclass(frozen=True)
class SchemaIssue:
    code: str
    name: str
    declaration_index: int | None = None
    source_index: int | None = None
    expected_type: str | None = None
    actual_type: str | None = None
    annotation_alias: str | None = None


@dataclass(frozen=True)
class SchemaReport:
    issue_count: int
    issues: tuple[SchemaIssue, ...]
    valid: bool
    truncated: bool
    managed_bytes: int
    capacities: tuple[tuple[str, int], ...]


def _issue(item: lc.ValidationIssue, flat: bool = True, fields: tuple[str, ...] = ()) -> Issue:
    code = str(item.code)
    if code in ("extra_field", "invalid_key") and item.source_name is not None:
        # 0.12 attributed a nested extra key to its top-level field.
        index = item.field_index
        if index is None and item.path and item.path[0] in fields:
            index = fields.index(item.path[0])  # type: ignore[arg-type]
        return Issue(item.row, index, item.source_name, code, (*item.path, item.source_name),
                     item.path_truncated, _source=item)
    if code == "invalid_row":
        return Issue(item.row, None, None, code, item.path, item.path_truncated, _source=item)
    top = item.field is not None and item.path == (item.field,)
    # 0.12 left flat cells and dataset findings without a path.
    path = () if top and (flat or str(item.scope) == "dataset") else item.path
    return Issue(
        item.row, item.field_index, item.field, code, path, item.path_truncated,
        item.rule_id, item.component, _source=item,
    )


def _schema_issue(item: lc.ValidationIssue) -> SchemaIssue:
    name = item.source_name if item.source_name is not None else item.field
    return SchemaIssue(
        str(item.code), name or "", item.field_index, item.source_index,
        item.expected_type, item.actual_type, item.annotation_alias,
    )


def report(new: lc.ValidationReport, flat: bool = True, fields: tuple[str, ...] = ()) -> Report:
    if new.status == "unsupported":
        return Report(0, None, (), False, False, 0, (), new.execution.requested_workers, None, (), None,
                      new.unsupported, new)
    if new.stage == "metadata":
        raise _mismatch(new)
    return Report(
        new.rows_examined, new.error_count, tuple(_issue(item, flat, fields) for item in new.errors), new.valid,
        new.truncated, new.workspace.managed_bytes, new.workspace.categories,
        new.execution.requested_workers, new.execution.effective_workers, new.execution.simd_backends,
        new.failure_summary, None, new,
    )


def _mismatch(new: lc.ValidationReport) -> BaseException:
    error = lc.SchemaMismatchError(new)
    error.report = schema_report(new)  # type: ignore[assignment]
    error.args = (f"Arrow schema has {new.error_count} compatibility issue(s)",)
    return error


def schema_report(new: lc.ValidationReport) -> SchemaReport:
    # The 0.12 SchemaReport exposed the schema reservation alone, even
    # when emitted by a scan that also reserved data workspace.
    categories = tuple((name, size) for name, size in new.workspace.categories if name != "concurrent_workspace")
    return SchemaReport(
        new.error_count or 0, tuple(_schema_issue(item) for item in new.errors), new.valid, new.truncated,
        sum(size for _, size in categories), categories,
    )


def _pair(result: tuple[lc.ValidationReport, Any], flat: bool = True,
          fields: tuple[str, ...] = ()) -> tuple[Report, Any]:
    new, output = result
    return report(new, flat, fields), output


def _fields(schema: Any) -> tuple[str, ...]:
    compiled = schema if isinstance(schema, lc.CompiledSchema) else schema.compile()
    return compiled.fields  # type: ignore[no-any-return]


def report_for(schema: Any, new: lc.ValidationReport) -> Report:
    return report(new, _flat(schema), _fields(schema))


def pair_for(schema: Any, result: tuple[lc.ValidationReport, Any]) -> tuple[Report, Any]:
    return _pair(result, _flat(schema), _fields(schema))


def _flat(schema: Any) -> bool:
    compiled = schema if isinstance(schema, lc.CompiledSchema) else schema.compile()
    return all(item.node.kind == "scalar" for item in compiled._binding.fields)


class Legacy:
    """Historical schema-first calls, executed through 0.13 readers."""

    def __init__(self, schema: Any, *, raw: bool = False):
        self.schema = schema
        # Benchmarks time the reader call alone and convert its result afterwards.
        self.raw = raw
        self._defaults = lc.ValidationOptions()

    def _options(
        self, max_errors: int, memory_budget: int, summarize: bool = False,
    ) -> lc.ValidationOptions | None:
        # Use the selected installation's own defaults only on an exact
        # match. bool and int compare equal, but their contracts differ.
        defaults = self._defaults
        if (type(max_errors) is int and max_errors == defaults.max_errors
                and type(memory_budget) is int and memory_budget == defaults.max_workspace_bytes
                and summarize is defaults.summarize):
            return None
        return lc.ValidationOptions(max_workspace_bytes=memory_budget, max_errors=max_errors, summarize=summarize)

    def _report(self, new: lc.ValidationReport) -> Any:
        return new if self.raw else report_for(self.schema, new)

    def _pair(self, result: tuple[lc.ValidationReport, Any]) -> Any:
        return result if self.raw else pair_for(self.schema, result)

    @property
    def records(self) -> _Records:
        return _Records(self)

    @property
    def arrow(self) -> _Arrow:
        return _Arrow(self)

    @property
    def json(self) -> _Json:
        return _Json(self)

    def validate_row(self, row: object, *, max_errors: int = 100, memory_budget: int = _BUDGET,
                     coerce: bool = False, summarize: bool = False) -> Report:
        return self._report(lc.record(row).validate(  # type: ignore[arg-type]
            self.schema, coerce=coerce, options=self._options(max_errors, memory_budget, summarize)))

    def validate_rows(self, rows: object, *, max_errors: int = 100, memory_budget: int = _BUDGET,
                      max_rows: int | None = None, coerce: bool = False, summarize: bool = False) -> Report:
        return self._report(lc.records(rows, max_rows=max_rows).validate(  # type: ignore[arg-type]
            self.schema, coerce=coerce, options=self._options(max_errors, memory_budget, summarize)))

    def coerce_rows(self, rows: object, *, max_errors: int = 100, memory_budget: int = _BUDGET,
                    max_rows: int | None = None, summarize: bool = False) -> tuple[Report, Any]:
        return self._pair(lc.records(rows, max_rows=max_rows).normalize(
            self.schema, coerce=True, options=self._options(max_errors, memory_budget, summarize),
            names="alias", max_output_bytes=2**62))

    def validate_json(self, source: object, *, max_errors: int = 100, memory_budget: int = _BUDGET,
                      max_rows: int | None = None, coerce: bool = False) -> Report:
        return self._report(lc.json(source, max_rows=max_rows).validate(  # type: ignore[arg-type]
            self.schema, coerce=coerce, options=self._options(max_errors, memory_budget)))

    def coerce_json(self, source: object, *, max_errors: int = 100, memory_budget: int = _BUDGET,
                    max_rows: int | None = None, large_string_cache: bool = False) -> tuple[Report, Any]:
        return self._pair(lc.json(source, max_rows=max_rows, large_string_cache=large_string_cache).normalize(  # type: ignore[arg-type]
            self.schema, coerce=True, names="alias", options=self._options(max_errors, memory_budget), max_output_bytes=2**62))

    def validate_many(self, source: object, *, max_errors: int = 100, memory_budget: int = _BUDGET,
                      max_batches: int | None = None, workers: int = 1, summarize: bool = False) -> Report:
        return self._report(lc.arrow(source, max_batches=max_batches, workers=workers).validate(
            self.schema, options=self._options(max_errors, memory_budget, summarize)))

    def validate_arrow_text(self, source: object, *, text_sources: Any, max_errors: int = 100,
                            memory_budget: int = _BUDGET, max_batches: int | None = None, workers: int = 1,
                            summarize: bool = False) -> Report:
        return self._report(lc.arrow(source, max_batches=max_batches, workers=workers, text_sources=text_sources).validate(
            self.schema, coerce=True, options=self._options(max_errors, memory_budget, summarize)))

    def coerce_arrow_text(self, source: object, *, text_sources: Any, max_output_bytes: int, max_batches: int,
                          max_errors: int = 100, memory_budget: int = _BUDGET, workers: int = 1,
                          summarize: bool = False) -> tuple[Report, Any]:
        # 0.12 charged max_output_bytes to converted values only. The native
        # converter still enforces that budget. Skip 0.13 table accounting,
        # including the minimum table cost checked before reading the source.
        routes = import_module("licanius_api._routes")
        check = routes._check_arrow_output
        native = routes._native

        def prepare(schema, mode, adapter, operation, options):
            if adapter == "arrow" and operation == "coerce_text" and "output_schema_bytes" in options:
                options = dict(options)
                del options["output_schema_bytes"]
            return native(schema, mode, adapter, operation, options)

        routes._check_arrow_output = lambda table_or_minimum, limit: None
        routes._native = prepare
        try:
            return self._pair(lc.arrow(source, max_batches=max_batches, workers=workers, text_sources=text_sources).normalize(
                self.schema, coerce=True, options=self._options(max_errors, memory_budget, summarize),
                names="alias", max_output_bytes=max_output_bytes))
        finally:
            routes._native = native
            routes._check_arrow_output = check

    def check_schema(self, metadata: object, *, max_errors: int = 100, memory_budget: int = _BUDGET) -> SchemaReport:
        new = lc.arrow(None).check_schema(self.schema, metadata, options=self._options(max_errors, memory_budget))
        if new.status == "unsupported":
            raise lc.UnsupportedOperationError(new)
        return schema_report(new)

    check_arrow_schema = check_schema

    def estimate_workspace(self, *, mode: str, max_errors: int = 100, workers: int = 1, summarize: bool = False,
                           large_string_cache: bool = False, text_sources: Any = None) -> Any:
        options = lc.ValidationOptions(max_errors=max_errors, summarize=summarize)
        coerce = mode in ("rows_coerce", "rows_output", "json_coerce", "json_output", "arrow_text", "arrow_text_output")
        operation = "normalize" if mode.endswith("_output") else "validate"
        if mode.startswith("rows"):
            reader: Any = lc.records([])
        elif mode.startswith("json"):
            reader = lc.json(b"[]", large_string_cache=large_string_cache)
        elif mode.startswith("arrow"):
            reader = lc.arrow(None, workers=workers, text_sources=text_sources)
        else:
            raise lc.InvalidOptionError("unknown workspace mode")
        result = reader.estimate_workspace(self.schema, operation=operation, coerce=coerce, options=options)
        if isinstance(result, lc.UnsupportedReason):
            raise lc.UnsupportedOperationError(lc.ValidationReport._unsupported(result.operation, result))
        return result

    def check_support(self, *, adapter: str, operation: str = "validate", **options: Any) -> Any:
        coerce = bool(options.pop("coerce", False)) or operation in ("coerce", "coerce_text", "validate_text")
        summarize = bool(options.pop("summarize", False))
        name = "normalize" if operation in ("coerce", "coerce_text") else (
            "check_schema" if operation == "check_schema" else "validate")
        text = options.pop("text_sources", None)
        if adapter == "records":
            reader: Any = lc.records([])
        elif adapter == "json":
            reader = lc.json(b"[]")
        elif adapter == "arrow":
            reader = lc.arrow(None, text_sources=text)
        else:
            raise lc.InvalidOptionError("unknown adapter")
        return reader.check_support(self.schema, operation=name, coerce=coerce,
                                    options=lc.ValidationOptions(summarize=summarize))


class _Ops:
    def __init__(self, legacy: Legacy):
        self.legacy = legacy


class _Records(_Ops):
    def validate_one(self, row: object, **kw: Any) -> Report:
        return self.legacy.validate_row(row, **kw)

    def validate(self, rows: object, **kw: Any) -> Report:
        return self.legacy.validate_rows(rows, **kw)

    def coerce(self, rows: object, **kw: Any) -> tuple[Report, Any]:
        return self.legacy.coerce_rows(rows, **kw)


class _Json(_Ops):
    def validate(self, source: object, **kw: Any) -> Report:
        return self.legacy.validate_json(source, **kw)

    def coerce(self, source: object, **kw: Any) -> tuple[Report, Any]:
        return self.legacy.coerce_json(source, **kw)


class _Arrow(_Ops):
    def validate(self, source: object, **kw: Any) -> Report:
        return self.legacy.validate_many(source, **kw)

    def validate_text(self, source: object, **kw: Any) -> Report:
        return self.legacy.validate_arrow_text(source, **kw)

    def coerce_text(self, source: object, **kw: Any) -> tuple[Report, Any]:
        return self.legacy.coerce_arrow_text(source, **kw)

    def check_schema(self, metadata: object, **kw: Any) -> SchemaReport:
        return self.legacy.check_schema(metadata, **kw)


def legacy(schema: Any, *, raw: bool = False) -> Legacy:
    return Legacy(schema, raw=raw)
