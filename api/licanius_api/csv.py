"""Streaming UTF-8 CSV. Settings are immutable, while each pass owns its scanner."""

from __future__ import annotations

import io
import os
from collections.abc import Generator, Iterable, Sequence
from contextlib import closing
from typing import Annotated, Any, ClassVar, Generic, Literal, TypeVar, cast

from . import _providers, _routes
from ._adapter_protocol import ListNode, ScalarNode, StructNode
from ._errors import (
    CountOverflowError, CsvDocumentError, InvalidOptionError, LicaniusError, LimitExceededError,
    MemoryBudgetError, ProducerError, ReaderExhaustedError, ReaderStateError, UnsupportedInputError,
)
from ._exact import DayTimeInterval, MonthDayNanoInterval, YearMonthInterval
from ._execution import Translator, data_header
from ._generated import DiagnosticCode as Code, DiagnosticScope as Scope, ValidationOperation as Op
from ._output import LIST_BASE, LIST_ITEM, OutputBudget
from ._readers import BaseReader, ModelArg, _Builtin, _state
from ._reports import (
    FailureCount, SchemaMismatchError, UnsupportedOperationError, UnsupportedReason, ValidationIssue,
    ValidationOptions, ValidationReport, WorkspaceEstimate, WorkspaceUsage,
)
from ._schema import CompiledSchema, ValidationModel
from ._settings import BaseSettings, FormatMapping, Formats, Size, _Option, settings_check

Source = bytes | str | os.PathLike[str] | Iterable[bytes]
Rows = list[dict[str, object]]
_Result = tuple[ValidationReport, Rows | None, int]
_Pass = Generator[bytes, int, _Result]


def _strings(name: str, value: object) -> object:
    if name == "header" and value is True:
        return True
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise InvalidOptionError(f"{name} requires a sequence of strings")
    items = tuple(value)
    if name == "header" and not items:
        raise InvalidOptionError("supplied header cannot be empty")
    for item in items:
        if type(item) is not str:
            raise InvalidOptionError(f"{name} requires exact strings")
        try:
            item.encode("utf-8")
        except UnicodeError:
            raise InvalidOptionError(f"{name} requires Unicode scalar values") from None
    return items


class CsvSettings(BaseSettings):
    header: Annotated[Literal[True] | Sequence[str], _Option(_strings)] = True
    delimiter: str = ","
    null_tokens: Annotated[Sequence[str], _Option(_strings)] = ()
    max_record_bytes: Size = 65536
    max_fields: Size = 4096
    chunk_bytes: Size = 65536
    max_rows: Size | None = None
    formats: Formats | None = None

    @settings_check
    def _dialect(self) -> None:
        if len(self.delimiter) != 1 or not self.delimiter.isascii() or self.delimiter in '"\r\n':
            raise ValueError("expected one ASCII delimiter")
        if not self.max_record_bytes or not self.max_fields or not self.chunk_bytes:
            raise ValueError("CSV capacities must be positive")
        if self.header is not True and len(self.header) > self.max_fields:
            raise ValueError("supplied header exceeds max_fields")


class Model(ValidationModel):
    """CSV uses portable base declarations without a new wire family."""

    __licanius_family_base__ = True


def _header(names: Sequence[str], schema: CompiledSchema, req: _routes.Request,
            usage: WorkspaceUsage) -> list[int] | ValidationReport:
    # Reuse columns' name precedence after counting repeated physical names.
    from ._column_source import _display, inspect_columns

    columns: dict[str, tuple[int]] = {}
    duplicates: list[ValidationIssue] = []
    repeated = 0
    tr = Translator(schema._binding, "canonical", schema)
    for i, name in enumerate(names):
        if name in columns:
            repeated += 1
            if len(duplicates) < req.cap:
                duplicates.append(tr._make(Scope.SCHEMA, Code.DUPLICATE_FIELD, None, None, None,
                                           (), False, source_name=_display(name), source_index=i))
        else:
            columns[name] = (i,)
    result = inspect_columns(columns, schema._binding, req, None, usage.managed_bytes, compact=False)
    count = repeated
    groups: list[FailureCount] = []
    if isinstance(result, ValidationReport):
        count += result.error_count or 0
        duplicates.extend(result.errors[:req.cap - len(duplicates)])
        groups.extend(result.failure_summary or ())
    elif not count:
        return [cast(tuple[int], value)[0] for value in result[1]]
    if req.summarize and repeated:
        # Columns puts its unbound extra_field count last. Physical
        # duplicates precede it in code order, after all declared fields.
        position = len(groups)
        if groups and groups[-1].field_index is None:
            position -= 1
        groups.insert(position, FailureCount(None, None, Code.DUPLICATE_FIELD, repeated))
    return ValidationReport._metadata(
        req.operation, count, tuple(duplicates), tuple(groups) if req.summarize else None,
        max_errors=req.cap, summarize=req.summarize, requested_workers=1, workspace=usage,
    )


def _chunks(source: Source, cursor: Any, chunk: int) -> Generator[bytes, None, None]:
    try:
        if isinstance(source, (str, os.PathLike)):
            path = os.fspath(source)
            if not isinstance(path, str):
                raise UnsupportedInputError("CSV paths require text")
            with open(path, "rb", buffering=0) as handle:
                while block := handle.read(1 if cursor.at_limit else chunk):
                    yield block
                    # Both producer and consumer release the window before read().
                    del block
        elif type(source) is bytes:
            if source:
                yield source
        else:
            for block in cast(Iterable[bytes], source):
                if type(block) is not bytes:
                    raise UnsupportedInputError("CSV chunks must be exact bytes")
                if block:
                    yield block
    except UnsupportedInputError:
        raise
    except Exception as exc:
        raise ProducerError("CSV source failed") from exc


def _feed(cursor: Any, block: bytes, start: int, eof: bool, want: int) -> Any:
    try:
        return cursor.feed(block, start, eof, want)
    except ValueError as exc:
        kind, name, value = exc.args
        if kind == "limit":
            raise LimitExceededError(name, value) from None
        raise CsvDocumentError(name, value) from None
    except OverflowError:
        raise CountOverflowError("CSV count overflow") from None


class _Execution:
    def __init__(self, schema: CompiledSchema, settings: CsvSettings, req: _routes.Request,
                 native: Any, plan: Any, config: tuple[object, ...], usage: WorkspaceUsage,
                 filtering: bool, embedded: _routes.Prepared | None, projection: _Projection):
        self.schema, self.settings, self.req = schema, settings, req
        self.native, self.plan, self.config = native, plan, config
        self.usage, self.filtering, self.embedded = usage, filtering, embedded
        self.projection = projection
        self.supplied_binding: list[int] | None = None
        self.normalize = req.operation is Op.NORMALIZE
        self.root = schema._binding
        self.translator = Translator(self.root, "canonical", schema)

    def run(self, source: object) -> object:
        scan = self.scan(cast(Source, source))
        try:
            next(scan)
        except StopIteration as done:
            report, rows, _ = done.value
            return (report, rows) if self.normalize else report
        raise RuntimeError("unexpected filtered output")

    def scan(self, source: Source) -> _Pass:
        req, settings = self.req, self.settings
        embedded = self.embedded
        keys = [field.alias if (embedded or req.names == "alias") and field.alias else field.name
                for field in self.root.active]
        cursor = self.native.Cursor(
            self.plan, self.config, ord(settings.delimiter), settings.null_tokens, keys, req.coerce,
            req.max_output_bytes if self.normalize and not embedded else None, bool(embedded),
        )
        if settings.header is not True:
            assert self.supplied_binding is not None
            cursor.bind(self.supplied_binding, len(settings.header))
        # A filtered pass is claimed immediately, before the first read.
        want = (yield b"") if self.filtering else settings.chunk_bytes
        nested = _EmbeddedRows(self) if embedded else None
        try:
            with closing(_chunks(source, cursor, settings.chunk_bytes)) as chunks:
                while True:
                    block = next(chunks, b"")
                    eof = not block
                    start = 0
                    while True:
                        start, out, header, row, extra, pending_failure = _feed(
                            cursor, block, start, eof, min(want, settings.chunk_bytes),
                        )
                        if header is not None:
                            binding = _header(header, self.schema, req, self.usage)
                            if isinstance(binding, ValidationReport):
                                if self.filtering:
                                    raise SchemaMismatchError(binding)
                                return binding, None, 0
                            cursor.bind(binding, len(header))
                        elif row is not None:
                            assert nested is not None
                            if not nested.check(row, extra):
                                out = b""
                        if out:
                            want = yield out
                            del out  # Release the forwarded window before the next feed.
                        # Drain any saved failure before pulling another block,
                        # including when the offending byte ended this one.
                        if start == len(block) and not pending_failure:
                            break
                    del block
                    if eof:
                        break
            if nested:
                return nested.finish()
            rows, skipped, count, details, groups = cursor.totals()
            errors = []
            for row, index, code, rule in details:
                name = self.schema.fields[index] if index is not None else None
                errors.append(self.translator._make(
                    Scope.FIELD if name is not None else Scope.ROW, Code(code), row, name, index,
                    (name,) if name is not None else (), False, rule_id=rule,
                ))
            summary = tuple(FailureCount(i, self.schema.fields[i] if i is not None else None, Code(code), n)
                            for i, code, n in groups) if req.summarize else None
            return self.report(rows, count, errors, summary), cursor.output(), skipped
        except BaseException:
            # A retained traceback can keep the cursor and embedded decoder
            # alive. Detach provisional rows even when closing the source failed.
            if self.normalize:
                cursor.output()
                if nested is not None:
                    nested.output = None
            raise

    def report(self, rows: int, count: int, errors: list[ValidationIssue],
               summary: tuple[FailureCount, ...] | None) -> ValidationReport:
        header = data_header(self.req.operation, 1, int(rows > 0), (), self.usage.managed_bytes,
                             self.usage.categories, self.req.budget)
        return ValidationReport._data(rows, count, tuple(errors), summary, max_errors=self.req.cap,
                                      summarize=self.req.summarize, header=header)


class _Projection:
    def __init__(self, req: _routes.Request):
        self.budget = OutputBudget(req.max_output_bytes)
        self.enabled = req.operation is Op.NORMALIZE

    def next_row(self) -> OutputBudget | None:
        if not self.enabled:
            return None
        self.budget.charge(LIST_ITEM)
        return self.budget


class _EmbeddedRows:
    """Use the existing embedded JSON decoder on one CSV record at a time."""

    def __init__(self, execution: _Execution):
        self.execution = execution
        self.rows = self.count = self.skipped = 0
        self.errors: list[ValidationIssue] = []
        self.output: Rows | None = [] if execution.normalize else None
        self.peak = 0
        if execution.normalize:
            execution.projection.budget.charge(LIST_BASE)

    def check(self, row: dict[str, object], extra: bool) -> bool:
        ex = self.execution
        assert ex.embedded is not None
        if extra:
            ex.projection.enabled = False
        result: Any = ex.embedded.run(row)
        report, typed = result if ex.normalize else (result, None)
        self.peak = max(self.peak, report.workspace.managed_bytes)
        n = int(report.error_count) + int(extra)
        for issue in report.errors:
            if len(self.errors) == ex.req.cap:
                break
            self.errors.append(ValidationIssue._create(
                issue.scope, issue.code, row=self.rows, field=issue.field, field_index=issue.field_index,
                path=issue.path, path_truncated=issue.path_truncated, rule_id=issue.rule_id,
                source_name=issue.source_name, description=issue._description,
            ))
        if extra and len(self.errors) < ex.req.cap:
            self.errors.append(ValidationIssue._create(Scope.ROW, Code.EXTRA_FIELD, row=self.rows))
        self.rows += 1
        self.count += n
        if n:
            ex.projection.enabled = False
            self.skipped += 1
            self.output = None
        elif self.output is not None:
            self.output.append(cast(dict[str, object], typed))
        return n == 0

    def finish(self) -> _Result:
        if self.peak:
            usage = self.execution.usage
            self.execution.usage = WorkspaceUsage(
                usage.managed_bytes + self.peak, self.execution.req.budget,
                (*usage.categories, ("embedded", self.peak)),
            )
        return self.execution.report(self.rows, self.count, self.errors, None), self.output, self.skipped


def _leaf_path(node: StructNode | ListNode | ScalarNode, index: int) -> tuple[str, ...] | None:
    """Resolve a scalar slot through canonical names, including list items."""
    if node[0] == "scalar":
        return () if node[1] == index else None
    if node[0] == "list":
        return _leaf_path(node[3][2], index)
    for name, child in node[1]:
        path = _leaf_path(child[2], index)
        if path is not None:
            return (name, *path)
    return None


def _prepare_csv(schema: CompiledSchema, settings: CsvSettings, req: _routes.Request,
                 filtering: bool) -> _routes.Prepared | UnsupportedReason:
    from dataclasses import replace

    def reject(feature: str, name: str | None = None) -> UnsupportedReason:
        return _routes._reason("csv", req.operation, feature, (name,) if name else None)

    _providers.adapter_for("csv")
    provider = _providers._provider_module("csv")
    if req.operation is Op.CHECK_SCHEMA:
        return reject("check_schema")
    if schema._dataset_rules:
        return reject("filter_dataset_rules" if filtering else "ordered_dataset")
    if filtering and settings.header is not True:
        return reject("filter_header")
    root = schema._binding
    formats = _routes.effective_formats(root, cast(Any, settings.formats))
    if formats and req.summarize:
        return reject("embedded_summary")
    for field in root.active:
        if field.node.kind != "scalar" and (field.name,) not in formats:
            return reject("csv_target", field.name)
    wire = schema._wire("canonical")
    if any(wire.description.storage) or _routes._arrow_only_path(root):
        return reject("csv_storage")
    plan = provider._plan(wire.description, (YearMonthInterval, DayTimeInterval, MonthDayNanoInterval))
    blocked = provider._native.unsupported(plan)
    if blocked is not None:
        tree = wire.description.nested_tree
        path = _leaf_path(tree, blocked) if tree else (root.active[blocked].name,)
        return _routes._reason("csv", req.operation, "csv_target", path)
    normalize = req.operation is Op.NORMALIZE
    limit = settings.max_rows
    if limit is None and normalize:
        limit = _routes.DEFAULT_NORMALIZE_ROWS
    config = (settings.max_record_bytes, settings.max_fields, limit, settings.chunk_bytes,
              req.cap, req.summarize, filtering)
    try:
        managed = provider._native.estimate(plan, config, len(root.active))
    except OverflowError:
        raise InvalidOptionError("CSV workspace size overflow") from None
    managed += sum(32 + len(t.encode()) for t in settings.null_tokens)
    categories = (("csv", managed),)
    embedded = None
    projection = _Projection(req)
    if formats:
        reduced = replace(req.options, max_workspace_bytes=max(0, req.budget - managed))
        prepared = _routes.prepare_records(
            schema, settings, replace(req, options=reduced), single=True, adapter="csv",
            single_output=projection.next_row,
        )
        if isinstance(prepared, UnsupportedReason):
            return prepared
        embedded = prepared
    estimate = WorkspaceEstimate(None, (), "unknown") if embedded else WorkspaceEstimate(managed, categories, "exact")
    usage = WorkspaceUsage(managed, req.budget, categories)
    execution = _Execution(schema, settings, req, provider._native, plan, config, usage, filtering, embedded, projection)

    def check() -> ValidationReport | tuple[ValidationReport, None] | None:
        if managed > req.budget:
            raise MemoryBudgetError(managed, req.budget)
        if normalize and req.max_output_bytes < 64:
            raise LimitExceededError("max_output_bytes", req.max_output_bytes)
        if embedded and embedded.preflight:
            embedded.preflight()
        if settings.header is not True:
            binding = _header(settings.header, schema, req, usage)
            if isinstance(binding, ValidationReport):
                return (binding, None) if normalize else binding
            execution.supplied_binding = binding
        return None

    return _routes.Prepared(
        (lambda source: execution.scan(cast(Source, source))) if filtering else execution.run,
        lambda: estimate, check,
    )


class ValidCsv(io.RawIOBase):
    """Forward-only accepted records. Totals are available only after clean EOF."""

    def __init__(self, scan: _Pass):
        super().__init__()
        self._scan = scan
        self._pending = memoryview(b"")
        self._report: ValidationReport | None = None
        self._skipped: int | None = None
        next(scan)

    @property
    def report(self) -> ValidationReport | None:
        return self._report

    @property
    def rows_skipped(self) -> int | None:
        return self._skipped

    def readable(self) -> bool:
        return True

    def readinto(self, b: Any, /) -> int:
        if self.closed:
            raise ValueError("read of closed CSV stream")
        target = memoryview(b).cast("B")
        if target.readonly:
            raise TypeError("readinto needs a writable buffer")
        if not len(target) or self._report is not None:
            return 0
        if not self._pending:
            try:
                self._pending = memoryview(self._scan.send(len(target)))
            except StopIteration as done:
                self._report, _, self._skipped = done.value
                return 0
            except BaseException:
                self.close()
                raise
        n = min(len(target), len(self._pending))
        target[:n] = self._pending[:n]
        # Even an empty slice would keep the previous bytes alive during refill.
        self._pending = self._pending[n:] if n < len(self._pending) else memoryview(b"")
        return n

    def close(self) -> None:
        if not self.closed:
            try:
                self._scan.close()
            finally:
                self._pending = memoryview(b"")
                super().close()


_S = TypeVar("_S", bound=CsvSettings)


class CsvReader(BaseReader[Source, Rows], Generic[_S]):
    _adapter: ClassVar[str] = "csv"
    _settings_type = CsvSettings
    _declares_settings = True
    settings: _S

    def _prepare(self, model: object, req: _routes.Request) -> _routes.Prepared | UnsupportedReason:
        return _prepare_csv(_routes.resolve_model(model), cast(CsvSettings, self._bound_settings()), req, False)

    def _prepare_filter(self, model: ModelArg, req: _routes.Request) -> _routes.Prepared | UnsupportedReason:
        return _prepare_csv(_routes.resolve_model(model), cast(CsvSettings, self._bound_settings()), req, True)

    def open_valid_csv(self, model: ModelArg, *, coerce: bool = False,
                       options: ValidationOptions | None = None) -> ValidCsv:
        req = _routes.validation_request(coerce, options)
        prepared = self._prepare_filter(model, req)
        if isinstance(prepared, UnsupportedReason):
            raise UnsupportedOperationError(cast(ValidationReport, _routes.unsupported_result(req, prepared)))
        if prepared.preflight:
            prepared.preflight()
        return ValidCsv(self._stream(prepared))

    def _stream(self, prepared: _routes.Prepared) -> _Pass:
        # Hold the reader lease across consumer reads, including pending output.
        state = _state(self)
        with state.lock:
            automatic = state.phase == "closed"
            if not automatic:
                if state.phase != "open" or state.poisoned:
                    raise ReaderStateError("CSV reader is busy or failed")
                if state.passes and not self.reusable:
                    raise ReaderExhaustedError("the reader's single pass is spent")
                state.passes += 1
                state.phase = "busy"
        if automatic:
            self._acquire(state, False, start_pass=True)
        try:
            result = yield from cast(_Pass, prepared.run(self._pass_source(state.source)))
        except BaseException as error:
            # Closing a partial stream sends GeneratorExit to the automatic
            # source manager. Only clean exhaustion is a successful pass.
            if isinstance(error, ProducerError) or not isinstance(error, (LicaniusError, GeneratorExit)):
                with state.lock:
                    state.poisoned = True
            if automatic:
                self._finish_automatic(state, error)
            raise
        finally:
            if not automatic:
                with state.lock:
                    state.phase = "open"
        if automatic:
            with state.lock:
                state.phase = "closing"
            self._release(state, claimed=True)
        return result


class _Csv(_Builtin, CsvReader[CsvSettings]):
    pass


def read(source: Source, *, header: Literal[True] | Sequence[str] = True, delimiter: str = ",",
         null_tokens: Sequence[str] = (), max_rows: int | None = None, max_record_bytes: int = 65536,
         max_fields: int = 4096, chunk_bytes: int = 65536,
         formats: FormatMapping | None = None) -> CsvReader[CsvSettings]:
    """Read exact bytes, a text path or a one-pass iterable of byte chunks."""
    settings = CsvSettings(header=header, delimiter=delimiter, null_tokens=null_tokens, max_rows=max_rows,
                           max_record_bytes=max_record_bytes, max_fields=max_fields,
                           chunk_bytes=chunk_bytes, formats=formats)
    reusable = type(source) is bytes or isinstance(source, (str, os.PathLike))
    if not reusable and (isinstance(source, (bytes, bytearray, memoryview)) or not isinstance(source, Iterable)):
        raise UnsupportedInputError("expected CSV bytes, a path or an iterable of bytes")
    reader = _Csv()
    reader._init(source, settings, reusable)
    return reader


Reader = CsvReader
Settings = CsvSettings
__all__ = ["CsvDocumentError", "CsvReader", "CsvSettings", "Model", "Reader", "Settings", "ValidCsv", "read"]
