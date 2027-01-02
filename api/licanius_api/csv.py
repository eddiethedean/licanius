"""Streaming UTF-8 CSV. Settings are immutable, while each pass owns its scanner."""

from __future__ import annotations

import io
import os
import sys
from collections.abc import Generator, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from types import MappingProxyType
from dataclasses import dataclass
from typing import Annotated, Any, ClassVar, Generic, Literal, Protocol, Self, TypeVar, cast, overload

from . import _providers, _routes
from ._csv_options import CsvEvent, CsvProgress, Delivery, Tracker, compile_columns, mapping
from ._adapter_protocol import ListNode, ScalarNode, StructNode
from ._errors import (
    CountOverflowError, CsvDocumentError, InvalidOptionError, LicaniusError, LimitExceededError,
    MemoryBudgetError, ProducerError, ReaderExhaustedError, ReaderStateError, UnsupportedInputError,
)
from ._exact import DayTimeInterval, MonthDayNanoInterval, YearMonthInterval
from ._execution import Translator, data_header
from ._generated import DiagnosticCode as Code, DiagnosticScope as Scope, ValidationOperation as Op
from ._output import LIST_BASE, LIST_ITEM, OutputBudget, scalar_cost
from ._readers import BaseReader, ModelArg, Operation, _Builtin, _SettingsDefault, _state
from ._reports import (
    DEFAULT_MAX_OUTPUT_BYTES, FailureCount, SchemaMismatchError, SupportResult, UnsupportedOperationError, UnsupportedReason, ValidationIssue,
    ValidationOptions, ValidationReport, WorkspaceEstimate, WorkspaceUsage,
)
from ._schema import CompiledSchema, ValidationModel
from ._settings import BaseSettings, FormatMapping, Formats, Size, _Option, check_bool, check_size, settings_check


class BinarySource(Protocol):
    def read(self, size: int, /) -> bytes: ...


@dataclass(frozen=True)
class _Handle:
    source: BinarySource


Source = bytes | str | os.PathLike[str] | Iterable[bytes]
_Input = Source | _Handle
Rows = list[dict[str, object]]
_Result = tuple[ValidationReport, Rows | None, int, int]
_Window = tuple[object, bytes, int, int]
_Pass = Generator[bytes | dict[str, object] | CsvEvent | Rows | Tracker | _Window, int, _Result]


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
    quotechar: str | None = '"'
    escapechar: str | None = None
    doublequote: bool = True
    skipinitialspace: bool = False
    allow_bare_cr: bool = False
    allow_utf8_bom: bool = False
    skip_blank_lines: bool = False
    max_field_bytes: Size | None = None
    null_tokens: Annotated[Sequence[str], _Option(_strings)] = ()
    max_record_bytes: Size = 65536
    max_fields: Size = 4096
    chunk_bytes: Size = 65536
    max_rows: Size | None = None
    formats: Formats | None = None
    comment: str | None = None
    skip_rows: Size = 0
    skip_rows_after_header: Size = 0
    max_preamble_bytes: Size = 1048576
    trim: str = "none"
    header_trim: bool = False
    header_map: Annotated[Mapping[str, str] | None, _Option(mapping)] = None
    column_null_tokens: Annotated[Mapping[str, Sequence[str]] | None, _Option(mapping)] = None
    column_formats: Annotated[Mapping[str, Mapping[str, Any]] | None, _Option(mapping)] = None

    def _native_dialect(self) -> tuple[object, ...]:
        return (ord(self.delimiter), ord(self.quotechar) if self.quotechar else None,
                ord(self.escapechar) if self.escapechar else None, self.doublequote, self.skipinitialspace,
                self.allow_bare_cr, self.allow_utf8_bom, self.skip_blank_lines, self.max_field_bytes)

    def _imports(self) -> tuple[object, ...]:
        return (ord(self.comment) if self.comment else None, self.skip_rows, self.skip_rows_after_header,
                self.max_preamble_bytes, "" if self.trim == "none" else self.trim)

    def _names(self, header: list[str]) -> list[str]:
        names = [s.strip(" \t") for s in header] if self.header_trim else header
        if self.header_map:
            if not self.header_map.keys() <= set(names):
                raise InvalidOptionError("missing CSV header map key")
            names = [self.header_map.get(s, s) for s in names]
        return names

    @settings_check
    def _dialect(self) -> None:
        controls = [self.delimiter, *(c for c in (self.quotechar, self.escapechar, self.comment) if c is not None)]
        if (len(set(controls)) != len(controls)
                or any(len(c) != 1 or not c.isascii() or c in '\r\n' for c in controls)
                or (self.skipinitialspace and " " in controls)):
            raise ValueError("expected distinct ASCII CSV controls")
        if self.trim not in ("none", "both", "left", "right"):
            raise ValueError("invalid trim mode")
        if self.header is not True and (self.header_trim or self.header_map or self.skip_rows_after_header):
            raise ValueError("header options require a source header")
        if self.max_field_bytes == 0:
            raise ValueError("max_field_bytes must be positive")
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


@contextmanager
def _chunk_stream(source: _Input, cursor: Any, chunk: int) -> Iterator[Iterator[bytes]]:
    chunks = _chunks(source, cursor, chunk)
    failure = None
    try:
        yield chunks
    except CsvDocumentError as error:
        failure = error
        raise
    finally:
        try:
            chunks.close()
        except ProducerError as cleanup:
            if failure is not None:
                raise failure from cleanup
            raise


def _chunks(source: _Input, cursor: Any, chunk: int) -> Generator[bytes, None, None]:
    # Signal EOF before releasing an owned source. The scanner still needs
    # to finish the last record, which may itself contain a document error.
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
                yield b""
        elif isinstance(source, _Handle):
            while True:
                size = 1 if cursor.at_limit else chunk
                block = source.source.read(size)
                if type(block) is not bytes or len(block) > size:
                    raise UnsupportedInputError("binary read must return at most the requested bytes")
                if not block:
                    break
                yield block
                del block
        elif type(source) is bytes:
            if source:
                yield source
        else:
            iterator = iter(cast(Iterable[bytes], source))
            try:
                while True:
                    try:
                        block = next(iterator)
                    except StopIteration:
                        break
                    if type(block) is not bytes:
                        raise UnsupportedInputError("CSV chunks must be exact bytes")
                    if block:
                        yield block
                    del block
                yield b""
            finally:
                close = getattr(iterator, "close", None)
                # Binary file handles remain caller-owned even in iterable mode.
                if callable(close) and not callable(getattr(iterator, "read", None)):
                    close()
    except UnsupportedInputError:
        raise
    except Exception as exc:
        raise ProducerError("CSV source failed") from exc


def _cursor_error(exc: ValueError | OverflowError) -> Exception:
    if isinstance(exc, OverflowError):
        return CountOverflowError("CSV count overflow")
    kind, name, value = exc.args
    if kind == "limit":
        return LimitExceededError(name, value)
    return CsvDocumentError(name, value)


class _Execution:
    def __init__(self, schema: CompiledSchema, settings: CsvSettings, req: _routes.Request,
                 native: Any, plan: Any, config: tuple[object, ...], usage: WorkspaceUsage,
                 filtering: bool, embedded: _routes.Prepared | None, projection: _Projection, typed: bool,
                 delivery: Delivery, columns: list[tuple[Any, ...]]):
        self.schema, self.settings, self.req = schema, settings, req
        self.native, self.plan, self.config = native, plan, config
        self.usage, self.filtering, self.embedded = usage, filtering, embedded
        self.projection = projection
        self.delivery, self.columns = delivery, columns
        self.supplied_binding: list[int] | None = None
        self.typed = typed
        self.normalize = req.operation is Op.NORMALIZE
        self.root = schema._binding
        self.translator = Translator(self.root, "canonical", schema)

    def run(self, source: object) -> object:
        scan = self.scan(cast(_Input, source))
        try:
            next(scan)
        except StopIteration as done:
            report, rows, _, _ = done.value
            return (report, rows) if self.normalize else report
        raise RuntimeError("unexpected filtered output")

    def scan(self, source: _Input) -> _Pass:
        req, settings = self.req, self.settings
        embedded = self.embedded
        keys = [field.alias if (embedded or req.names == "alias") and field.alias else field.name
                for field in self.root.active]
        delivery = self.delivery
        dialect = settings._native_dialect()
        cursor = self.native.Cursor(
            self.plan, self.config, dialect, settings.null_tokens, keys, req.coerce,
            req.max_output_bytes if (self.normalize or self.typed) and not embedded else None, bool(embedded), self.typed,
            settings._imports(), self.columns, delivery.max_row_errors, delivery.reject, delivery.events,
        )
        if settings.header is not True:
            assert self.supplied_binding is not None
            cursor.bind(self.supplied_binding, len(settings.header))
        # A filtered pass is claimed immediately, before the first read.
        want = settings.chunk_bytes
        tracker = Tracker(cursor)
        if delivery.events or self.typed:
            yield tracker
        elif self.filtering:
            want = yield tracker
        nested = _EmbeddedRows(self) if embedded else None
        bound = settings.header is not True
        try:
            with _chunk_stream(source, cursor, settings.chunk_bytes) as chunks:
                while True:
                    block = next(chunks, b"")
                    eof = not block
                    start = 0
                    while True:
                        try:
                            if self.typed and bound and nested is None and not delivery.events:
                                # A caller-owned block may exceed the scanner window.
                                end = min(start + settings.chunk_bytes, len(block))
                                yield cursor, block, start, end
                                if end == len(block):
                                    break
                                start = end
                                continue
                            start, out, header, row, extra, pending_failure = cursor.feed(
                                block, start, eof, min(want, settings.chunk_bytes),
                            )
                        except (ValueError, OverflowError) as exc:
                            raise _cursor_error(exc) from None
                        if header is not None:
                            binding = _header(settings._names(header), self.schema, req, self.usage)
                            if isinstance(binding, ValidationReport):
                                if self.filtering:
                                    raise SchemaMismatchError(binding)
                                return binding, None, 0, 0
                            cursor.bind(binding, len(header))
                            bound = True
                        elif row is not None:
                            if nested is not None:
                                valid = nested.check(row, extra, cursor.rows - 1)
                                tracker.rejected = nested.skipped
                                if valid == delivery.reject:
                                    out = b""
                                row, nested.current = nested.current, None
                                count, local = nested.last_count, nested.local
                            else:
                                count, findings = cursor.local()
                                valid = count == 0
                                local = self._issues(findings)
                            if delivery.events:
                                if delivery.operation == "events" or valid != delivery.reject:
                                    first, end = cursor.location()
                                    yield CsvEvent("accepted" if valid else "rejected", cursor.rows - 1,
                                                   first, end, row if valid else None,
                                                   cursor.raw() if delivery.include_raw else None, count, tuple(local))
                            elif self.typed and row is not None:
                                yield row
                            del row
                        if out:
                            want = yield out
                            del out  # Release the forwarded window before the next feed.
                        # Drain any saved failure before pulling another block,
                        # including when the offending byte ended this one.
                        # A header completed by EOF stops the cursor for binding.
                        # Resume once bound to check any required post-header rows.
                        if start == len(block) and not pending_failure and not (eof and header is not None):
                            break
                    del block
                    if eof:
                        break
            if nested:
                return nested.finish(cursor.rows, cursor.blanks)
            rows, skipped, count, details, groups = cursor.totals()
            errors = self._issues(details)
            summary = tuple(FailureCount(i, self.schema.fields[i] if i is not None else None, Code(code), n)
                            for i, code, n in groups) if req.summarize else None
            return self.report(rows, count, errors, summary), cursor.output(), skipped, cursor.blanks
        except BaseException:
            # A retained traceback can keep the cursor and embedded decoder
            # alive. Detach provisional rows even when closing the source failed.
            if self.normalize:
                cursor.output()
                if nested is not None:
                    nested.output = None
            raise
        finally:
            tracker.finish()

    def _issues(self, details: Iterable[tuple[int, int | None, str, str | None]]) -> list[ValidationIssue]:
        errors = []
        for row, index, code, rule in details:
            name = self.schema.fields[index] if index is not None else None
            errors.append(self.translator._make(
                Scope.FIELD if name is not None else Scope.ROW, Code(code), row, name, index,
                (name,) if name is not None else (), False, rule_id=rule,
            ))
        return errors

    def report(self, rows: int, count: int, errors: list[ValidationIssue],
               summary: tuple[FailureCount, ...] | None) -> ValidationReport:
        header = data_header(self.req.operation, 1, int(rows > 0), (), self.usage.managed_bytes,
                             self.usage.categories, self.req.budget)
        return ValidationReport._data(rows, count, tuple(errors), summary, max_errors=self.req.cap,
                                      summarize=self.req.summarize, header=header)


class _Projection:
    def __init__(self, req: _routes.Request, typed: bool):
        self.typed = typed
        self.budget = OutputBudget(req.max_output_bytes)
        self.enabled = req.operation is Op.NORMALIZE

    def next_row(self) -> OutputBudget | None:
        if not self.enabled:
            return None
        if self.typed:
            return OutputBudget(self.budget.limit)
        self.budget.charge(LIST_ITEM)
        return self.budget


class _EmbeddedRows:
    """Use the existing embedded JSON decoder on one CSV record at a time."""

    def __init__(self, execution: _Execution):
        self.execution = execution
        self.current: dict[str, object] | None = None
        self.count = self.skipped = 0
        self.errors: list[ValidationIssue] = []
        self.output: Rows | None = [] if execution.normalize else None
        self.peak = self.last_count = 0
        self.local: list[ValidationIssue] = []
        if execution.normalize:
            execution.projection.budget.charge(LIST_BASE)

    def check(self, row: dict[str, object], extra: bool, index: int) -> bool:
        ex = self.execution
        assert ex.embedded is not None
        if ex.typed:
            ex.projection.enabled = True
        if extra:
            ex.projection.enabled = False
        try:
            result: Any = ex.embedded.run(row)
        except MemoryBudgetError as error:
            required = None if error.required_bytes is None else ex.usage.managed_bytes + error.required_bytes
            raise MemoryBudgetError(required, ex.req.budget) from error
        report, typed = result if ex.normalize or ex.typed else (result, None)
        self.peak = max(self.peak, report.workspace.managed_bytes)
        n = int(report.error_count) + int(extra)
        self.last_count = n
        self.local = []
        for issue in report.errors:
            if len(self.local) >= max(ex.req.cap - len(self.errors), ex.delivery.max_row_errors):
                break
            self.local.append(ValidationIssue._create(
                issue.scope, issue.code, row=index, field=issue.field, field_index=issue.field_index,
                path=issue.path, path_truncated=issue.path_truncated, rule_id=issue.rule_id,
                source_name=issue.source_name, description=issue._description,
            ))
        if extra and len(self.local) == report.error_count:
            self.local.append(ValidationIssue._create(Scope.ROW, Code.EXTRA_FIELD, row=index))
        self.errors.extend(self.local[:ex.req.cap - len(self.errors)])
        del self.local[ex.delivery.max_row_errors:]
        self.count += n
        if n:
            ex.projection.enabled = False
            self.skipped += 1
            self.output = None
        elif ex.typed:
            self.current = typed
        elif self.output is not None:
            self.output.append(cast(dict[str, object], typed))
        return n == 0

    def finish(self, rows: int, blanks: int) -> _Result:
        if self.peak:
            usage = self.execution.usage
            self.execution.usage = WorkspaceUsage(
                usage.managed_bytes + self.peak, self.execution.req.budget,
                (*usage.categories, ("embedded", self.peak)),
            )
        return self.execution.report(rows, self.count, self.errors, None), self.output, self.skipped, blanks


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
                 filtering: bool, *, typed: bool = False, delivery: Delivery = Delivery("default")) -> _routes.Prepared | UnsupportedReason:
    from dataclasses import replace

    def reject(feature: str, name: str | None = None) -> UnsupportedReason:
        return _routes._reason("csv", req.operation, feature, (name,) if name else None)

    _providers.adapter_for("csv")
    provider = _providers._provider_module("csv")
    if req.operation is Op.CHECK_SCHEMA:
        return reject("check_schema")
    if schema._dataset_rules:
        return reject("filter_dataset_rules" if filtering else "ordered_dataset")
    byte_filter = filtering and not typed and not delivery.events
    if byte_filter and settings.header is not True:
        return reject("filter_header")
    root = schema._binding
    columns = compile_columns(root, settings.column_null_tokens, settings.column_formats, req.coerce)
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
              req.cap, req.summarize, byte_filter)
    try:
        managed = provider._native.estimate(plan, config, len(root.active), typed and not formats)
    except OverflowError:
        raise InvalidOptionError("CSV workspace size overflow") from None
    managed += sum(32 + len(t.encode()) for t in settings.null_tokens)
    managed += 1024 * delivery.max_row_errors
    managed += sum(256 + len(k.encode()) + len(v.encode()) for k, v in (settings.header_map or {}).items())
    for _, nulls, yes, no, _, _, _ in columns:
        managed += 1024 + sum(64 + len(s.encode()) for s in (*(nulls or ()), *yes, *no))
    if managed > sys.maxsize:
        raise InvalidOptionError("CSV workspace size overflow")
    categories = (("csv", managed),)
    embedded = None
    projection = _Projection(req, typed)
    if formats:
        reduced = replace(req.options, max_errors=max(req.cap, delivery.max_row_errors), max_workspace_bytes=max(0, req.budget - managed))
        prepared = _routes.prepare_records(
            schema, settings, replace(req, options=reduced, operation=Op.NORMALIZE if typed else req.operation),
            single=True, adapter="csv",
            single_output=projection.next_row,
        )
        if isinstance(prepared, UnsupportedReason):
            return prepared
        embedded = prepared
    estimate = WorkspaceEstimate(None, (), "unknown") if embedded else WorkspaceEstimate(managed, categories, "exact")
    usage = WorkspaceUsage(managed, req.budget, categories)
    execution = _Execution(schema, settings, req, provider._native, plan, config, usage, filtering, embedded, projection, typed, delivery, columns)

    def check() -> ValidationReport | tuple[ValidationReport, None] | None:
        if managed > req.budget:
            raise MemoryBudgetError(managed, req.budget)
        if normalize and req.max_output_bytes < 64:
            raise LimitExceededError("max_output_bytes", req.max_output_bytes)
        if embedded and embedded.preflight:
            try:
                embedded.preflight()
            except MemoryBudgetError as error:
                required = None if error.required_bytes is None else managed + error.required_bytes
                raise MemoryBudgetError(required, req.budget) from error
        if settings.header is not True:
            binding = _header(settings.header, schema, req, usage)
            if isinstance(binding, ValidationReport):
                if filtering:
                    raise SchemaMismatchError(binding)
                return (binding, None) if normalize else binding
            execution.supplied_binding = binding
        return None

    return _routes.Prepared(
        (lambda source: execution.scan(cast(_Input, source))) if filtering else execution.run,
        lambda: estimate, check,
    )


class _StreamCounts:
    _tracker: Tracker

    @property
    def progress(self) -> CsvProgress:
        return self._tracker.snapshot()

    @property
    def rows_accepted(self) -> int | None:
        return self.progress.rows_accepted if getattr(self, "report") is not None else None

    @property
    def rows_rejected(self) -> int | None:
        return self.progress.rows_rejected if getattr(self, "report") is not None else None

    @property
    def comments_skipped(self) -> int | None:
        return self.progress.comments_skipped if getattr(self, "report") is not None else None

    @property
    def rows_skipped_after_header(self) -> int | None:
        return self.progress.rows_skipped_after_header if getattr(self, "report") is not None else None


class ValidCsv(_StreamCounts, io.RawIOBase):
    """Forward-only original records. Totals are available only after clean EOF."""

    def __init__(self, scan: _Pass):
        super().__init__()
        self._scan = scan
        self._pending = memoryview(b"")
        self._report: ValidationReport | None = None
        self._skipped: int | None = None
        self._blanks: int | None = None
        self._tracker = Tracker(None)  # close() is safe even when acquisition fails.
        self._tracker = cast(Tracker, next(scan))

    @property
    def report(self) -> ValidationReport | None:
        return self._report

    @property
    def rows_skipped(self) -> int | None:
        return self._skipped

    @property
    def blank_rows_skipped(self) -> int | None:
        return self._blanks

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
                self._pending = memoryview(cast(bytes, self._scan.send(len(target))))
            except StopIteration as done:
                self._report, _, self._skipped, self._blanks = done.value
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
                self._tracker.finish()
                self._pending = memoryview(b"")
                super().close()


_T = TypeVar("_T")


class RowStream(_StreamCounts, Generic[_T]):
    """A single pass over accepted, independently owned typed dictionaries."""

    def __init__(self, scan: _Pass):
        self._totals: _Result | None = None
        self._closed = False
        self._tracker = cast(Tracker, next(scan))
        self._scan = scan

    @property
    def report(self) -> ValidationReport | None:
        return self._totals[0] if self._totals else None

    @property
    def rows_skipped(self) -> int | None:
        return self._totals[2] if self._totals else None

    @property
    def blank_rows_skipped(self) -> int | None:
        return self._totals[3] if self._totals else None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        self._closed = True
        self._scan.close()
        self._tracker.finish()

    def __iter__(self) -> Self:
        return self

    def __next__(self) -> _T:
        return cast(_T, self._advance())

    def _advance(self, error: BaseException | None = None) -> object:
        # The installed adapter drives flat windows in its native __next__.
        # Keep the reader lease and all exception translation in this pass.
        if self._closed:
            raise StopIteration
        try:
            step = next(self._scan) if error is None else self._scan.throw(error)
            assert not isinstance(step, bytes)
            return step
        except StopIteration as done:
            self._closed = True
            self._totals = done.value
            raise StopIteration from None
        except LimitExceededError as exc:
            self._closed = True
            if exc.limit_name == "max_output_bytes":
                raise LimitExceededError("max_row_output_bytes", exc.limit) from None
            raise
        except BaseException:
            self._closed = True
            raise


class ValidRows(RowStream[dict[str, object]]):
    """An iterator of accepted typed dictionaries."""


def _cost(value: object) -> int:
    if type(value) is dict:
        return 64 + sum(48 + len(k.encode()) + _cost(v) for k, v in value.items())
    if type(value) is list:
        return LIST_BASE + sum(LIST_ITEM + _cost(item) for item in value)
    return scalar_cost(value)


def _batches(source: ValidRows, delivery: Delivery) -> _Pass:
    with source:
        yield source._tracker
        batch: Rows = []
        used = LIST_BASE
        for row in source:
            cost = LIST_ITEM + _cost(row)
            if LIST_BASE + cost > delivery.batch_bytes:
                raise LimitExceededError("max_batch_output_bytes", delivery.batch_bytes)
            if used + cost > delivery.batch_bytes:
                yield batch
                batch, used = [], LIST_BASE
            batch.append(row)
            used += cost
            if len(batch) == delivery.batch_rows:
                yield batch
                batch, used = [], LIST_BASE
        if batch:
            yield batch
        assert source._totals is not None
        return source._totals


_S = TypeVar("_S", bound=CsvSettings)
_CsvOperation = Operation | Literal["filter_rows", "invalid_csv", "invalid_rows", "events", "batches"]


class CsvReader(BaseReader[_Input, Rows], Generic[_S]):
    _adapter: ClassVar[str] = "csv"
    _settings_type = CsvSettings
    _declares_settings = True
    settings: _S = cast(_S, _SettingsDefault(CsvSettings()))

    def _prepare(self, model: object, req: _routes.Request) -> _routes.Prepared | UnsupportedReason:
        return _prepare_csv(_routes.resolve_model(model), cast(CsvSettings, self._bound_settings()), req, False)

    def _prepare_filter(self, model: ModelArg, req: _routes.Request) -> _routes.Prepared | UnsupportedReason:
        return _prepare_csv(_routes.resolve_model(model), cast(CsvSettings, self._bound_settings()), req, True)

    def _prepare_filter_rows(self, model: ModelArg, req: _routes.Request) -> _routes.Prepared | UnsupportedReason:
        return _prepare_csv(_routes.resolve_model(model), cast(CsvSettings, self._bound_settings()), req, True, typed=True)

    def check_support(self, model: ModelArg, *, operation: _CsvOperation = "validate", coerce: bool = False,
                      options: ValidationOptions | None = None, max_row_errors: int | None = None) -> SupportResult:
        prepared = self._inspect(model, operation, coerce, options, max_row_errors)
        return SupportResult(prepared) if isinstance(prepared, UnsupportedReason) else SupportResult()

    def estimate_workspace(self, model: ModelArg, *, operation: _CsvOperation = "validate", coerce: bool = False,
                           options: ValidationOptions | None = None, max_row_errors: int | None = None,
                           ) -> WorkspaceEstimate | UnsupportedReason:
        prepared = self._inspect(model, operation, coerce, options, max_row_errors)
        return prepared if isinstance(prepared, UnsupportedReason) else prepared.estimate()

    def _inspect(self, model: ModelArg, operation: _CsvOperation, coerce: bool,
                 options: ValidationOptions | None, max_row_errors: int | None = None) -> _routes.Prepared | UnsupportedReason:
        local = type(operation) is str and operation in ("events", "invalid_rows")
        if max_row_errors is not None and not local:
            raise InvalidOptionError("max_row_errors requires events or invalid_rows")
        if type(operation) is str and operation in ("invalid_csv", "invalid_rows", "events", "batches"):
            delivery = Delivery(operation, max_row_errors=int(local) if max_row_errors is None else max_row_errors,
                                batch_rows=1, batch_bytes=DEFAULT_MAX_OUTPUT_BYTES)
            return self._prepare_stream(model, _routes.validation_request(coerce, options), delivery)
        if type(operation) is str and operation == "filter_rows":
            return self._prepare_filter_rows(model, _routes.validation_request(coerce, options))
        return super()._inspect(model, cast(Operation, operation), coerce, options)

    def _prepare_stream(self, model: ModelArg, req: _routes.Request,
                        delivery: Delivery) -> _routes.Prepared | UnsupportedReason:
        return _prepare_csv(_routes.resolve_model(model), cast(CsvSettings, self._bound_settings()), req, True,
                            typed=not delivery.reject, delivery=delivery)

    def _open(self, model: ModelArg, delivery: Delivery, coerce: bool, options: ValidationOptions | None,
              names: Literal["python", "alias"] = "python", limit: int = DEFAULT_MAX_OUTPUT_BYTES) -> _Pass:
        check_size("max_row_output_bytes", limit)
        req = _routes.request("validate", coerce, options, names=names, max_output_bytes=limit)
        prepared = self._prepare_stream(model, req, delivery)
        if isinstance(prepared, UnsupportedReason):
            raise UnsupportedOperationError(cast(ValidationReport, _routes.unsupported_result(req, prepared)))
        if prepared.preflight:
            prepared.preflight()
        return self._stream(prepared)

    def open_invalid_csv(self, model: ModelArg, *, coerce: bool = False,
                         options: ValidationOptions | None = None) -> ValidCsv:
        return ValidCsv(self._open(model, Delivery("invalid_csv"), coerce, options))

    def open_invalid_rows(self, model: ModelArg, *, coerce: bool = False, options: ValidationOptions | None = None,
                          include_raw: bool = False, max_row_errors: int = 1) -> RowStream[CsvEvent]:
        return RowStream(self._open(model, Delivery("invalid_rows", include_raw, max_row_errors), coerce, options))

    def open_csv_events(self, model: ModelArg, *, coerce: bool = False, options: ValidationOptions | None = None,
                        include_raw: bool = False, max_row_errors: int = 1, names: Literal["python", "alias"] = "python",
                        max_row_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES) -> RowStream[CsvEvent]:
        return RowStream(self._open(model, Delivery("events", include_raw, max_row_errors),
                                    coerce, options, names, max_row_output_bytes))

    def open_valid_batches(self, model: ModelArg, *, batch_rows: int, coerce: bool = False,
                           options: ValidationOptions | None = None, names: Literal["python", "alias"] = "python",
                           max_row_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
                           max_batch_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES) -> RowStream[Rows]:
        delivery = Delivery("batches", batch_rows=batch_rows, batch_bytes=max_batch_output_bytes)
        scan = self._open(model, delivery, coerce, options, names, max_row_output_bytes)
        source = cast(ValidRows, _providers._provider_module("csv")._ValidRows(scan))
        return RowStream(_batches(source, delivery))

    @overload
    def open_valid_rows(self, model: ModelArg, *, coerce: bool = False,
                        names: Literal["python", "alias"] = "python", options: ValidationOptions | None = None,
                        max_row_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
                        include_source_position: Literal[False] = False) -> ValidRows: ...

    @overload
    def open_valid_rows(self, model: ModelArg, *, coerce: bool = False,
                        names: Literal["python", "alias"] = "python", options: ValidationOptions | None = None,
                        max_row_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
                        include_source_position: Literal[True]) -> RowStream[CsvEvent]: ...

    def open_valid_rows(self, model: ModelArg, *, coerce: bool = False,
                        names: Literal["python", "alias"] = "python", options: ValidationOptions | None = None,
                        max_row_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
                        include_source_position: bool = False) -> ValidRows | RowStream[CsvEvent]:
        check_bool("include_source_position", include_source_position)
        if include_source_position:
            return RowStream(self._open(model, Delivery("located"), coerce, options, names, max_row_output_bytes))
        if type(max_row_output_bytes) is not int or not 0 <= max_row_output_bytes <= sys.maxsize:
            raise InvalidOptionError("max_row_output_bytes must be a nonnegative platform-sized integer")
        req = _routes.request("validate", coerce, options, names=names, max_output_bytes=max_row_output_bytes)
        prepared = self._prepare_filter_rows(model, req)
        if isinstance(prepared, UnsupportedReason):
            raise UnsupportedOperationError(cast(ValidationReport, _routes.unsupported_result(req, prepared)))
        if prepared.preflight:
            prepared.preflight()
        provider = _providers._provider_module("csv")
        return cast(ValidRows, provider._ValidRows(self._stream(prepared)))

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
         quotechar: str | None = '"', escapechar: str | None = None, doublequote: bool = True,
         skipinitialspace: bool = False, allow_bare_cr: bool = False, allow_utf8_bom: bool = False,
         skip_blank_lines: bool = False, max_field_bytes: int | None = None,
         null_tokens: Sequence[str] = (), max_rows: int | None = None, max_record_bytes: int = 65536,
         max_fields: int = 4096, chunk_bytes: int = 65536,
         formats: FormatMapping | None = None, comment: str | None = None, skip_rows: int = 0,
         skip_rows_after_header: int = 0, max_preamble_bytes: int = 1048576, trim: str = "none",
         header_trim: bool = False, header_map: Mapping[str, str] | None = None,
         column_null_tokens: Mapping[str, Sequence[str]] | None = None,
         column_formats: Mapping[str, Mapping[str, Any]] | None = None) -> CsvReader[CsvSettings]:
    """Read exact bytes, a text path or a one-pass iterable of byte chunks."""
    settings = CsvSettings(header=header, delimiter=delimiter, quotechar=quotechar, escapechar=escapechar,
                           doublequote=doublequote, skipinitialspace=skipinitialspace, allow_bare_cr=allow_bare_cr,
                           allow_utf8_bom=allow_utf8_bom, skip_blank_lines=skip_blank_lines,
                           max_field_bytes=max_field_bytes, null_tokens=null_tokens, max_rows=max_rows,
                           max_record_bytes=max_record_bytes, max_fields=max_fields,
                           chunk_bytes=chunk_bytes, formats=formats, comment=comment, skip_rows=skip_rows,
                           skip_rows_after_header=skip_rows_after_header, max_preamble_bytes=max_preamble_bytes,
                           trim=trim, header_trim=header_trim, header_map=header_map,
                           column_null_tokens=column_null_tokens, column_formats=column_formats)
    reusable = type(source) is bytes or isinstance(source, (str, os.PathLike))
    if not reusable and (isinstance(source, (bytes, bytearray, memoryview)) or not isinstance(source, Iterable)):
        raise UnsupportedInputError("expected CSV bytes, a path or an iterable of bytes")
    reader = _Csv()
    reader._init(source, settings, reusable)
    return reader


def read_file(handle: BinarySource, **settings: Any) -> CsvReader[CsvSettings]:
    """Read bounded blocks from the current position. The caller owns the handle."""
    if not callable(getattr(handle, "read", None)):
        raise UnsupportedInputError("expected a binary source with read(size)")
    reader = _Csv()
    reader._init(_Handle(handle), CsvSettings(**settings), False)
    return reader


Reader = CsvReader
Settings = CsvSettings
__all__ = ["CSV", "TSV", "CsvEvent", "CsvProgress", "RowStream", "StringRows", "Preview", "Suggestion",
           "open_rows", "preview", "sniff", "BinarySource", "CsvDocumentError", "CsvReader", "CsvSettings", "Model", "Reader", "Settings", "ValidCsv", "ValidRows", "read", "read_file"]


CSV: Mapping[str, str] = MappingProxyType({"delimiter": ","})
TSV: Mapping[str, str] = MappingProxyType({"delimiter": "\t"})


@dataclass(frozen=True)
class Suggestion:
    delimiter: str | None
    records: int
    candidates: tuple[str, ...]
    quotechar: str | None
    escapechar: str | None

    @property
    def inconclusive(self) -> bool:
        return self.delimiter is None


def sniff(sample: bytes) -> Suggestion:
    """Suggest a delimiter from complete records in a caller-owned byte prefix."""
    if type(sample) is not bytes:
        raise UnsupportedInputError("sniff requires exact bytes")
    _providers.adapter_for("csv")
    try:
        guesses = _providers._provider_module("csv")._native.sniff(sample)
    except (ValueError, OverflowError) as exc:
        raise _cursor_error(exc) from None
    delimiters = tuple(dict.fromkeys(chr(g[0]) for g in guesses))

    def agreed(i: int) -> str | None:
        values = {g[i] for g in guesses}
        return chr(next(iter(values))) if len(values) == 1 and None not in values else None

    return Suggestion(delimiters[0] if len(delimiters) == 1 else None,
                      guesses[0][1] if guesses else 0, delimiters, agreed(3), agreed(4))


@dataclass(frozen=True)
class Preview:
    header: list[str] | None
    rows: list[list[str]]
    locations: list[tuple[int, int, int]]
    eof: bool


class StringRows:
    """Positional strings, optionally separating the first source record."""

    def __init__(self, source: _Input, settings: CsvSettings, header: bool, budget: int):
        _providers.adapter_for("csv")
        native = _providers._provider_module("csv")._native
        config = (settings.max_record_bytes, settings.max_fields, settings.max_rows,
                  settings.chunk_bytes, 0, False, False)
        try:
            need = native.positional_bytes(config)
            if need > budget:
                raise MemoryBudgetError(need, budget)
            cursor = native.Strings(config, settings._native_dialect(), settings._imports(), header)
        except (ValueError, OverflowError) as exc:
            if isinstance(exc, LicaniusError):
                raise
            raise _cursor_error(exc) from None
        self._tracker = Tracker(cursor)
        self.header: list[str] | None = None
        self._location: tuple[int, int, int] | None = None
        self._iterator = self._read(source, settings.chunk_bytes, header)

    @property
    def location(self) -> tuple[int, int, int] | None:
        cursor = self._tracker.cursor
        if cursor is not None:
            self._location = cursor.location
        return self._location

    @property
    def progress(self) -> CsvProgress:
        return self._tracker.snapshot()

    def __iter__(self) -> Self:
        return self

    def __next__(self) -> list[str]:
        return next(self._iterator)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        self._iterator.close()
        self._tracker.finish()

    def _read(self, source: _Input, size: int, header: bool) -> Generator[list[str], None, None]:
        cursor = self._tracker.cursor
        assert cursor is not None
        try:
            with _chunk_stream(source, cursor, size) as chunks:
                while True:
                    block = next(chunks, b"")
                    cursor.feed(block)
                    try:
                        if header:
                            self.header = next(cursor, None)
                            header = self.header is None
                        yield from cursor
                    except (ValueError, OverflowError) as exc:
                        raise _cursor_error(exc) from None
                    if not block:
                        break
                    del block
        finally:
            self._location = cursor.location
            self._tracker.finish()


def open_rows(source: Source | BinarySource, *, header: bool = False,
              max_workspace_bytes: int = 64 * 1024**2, **settings: Any) -> StringRows:
    """Parse positional strings without model conversion or validation."""
    check_bool("header", header)
    check_size("max_workspace_bytes", max_workspace_bytes)
    if {"formats", "column_formats", "null_tokens", "column_null_tokens", "header_map", "header_trim"} & settings.keys():
        raise InvalidOptionError("positional reads accept only lexical settings")
    if not header and settings.get("skip_rows_after_header"):
        raise InvalidOptionError("skip_rows_after_header requires a source header")
    options = CsvSettings(**settings)
    if callable(getattr(source, "read", None)):
        return StringRows(_Handle(cast(BinarySource, source)), options, header, max_workspace_bytes)
    if type(source) is not bytes and (isinstance(source, (bytes, bytearray, memoryview))
                                     or not isinstance(source, (str, os.PathLike, Iterable))):
        raise UnsupportedInputError("expected CSV bytes, path or byte stream")
    return StringRows(source, options, header, max_workspace_bytes)


def preview(source: Source | BinarySource, *, rows: int, max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
            **settings: Any) -> Preview:
    """Return a bounded prefix. EOF is true only after observing exhaustion."""
    check_size("rows", rows)
    check_size("max_output_bytes", max_output_bytes)
    budget = OutputBudget(max_output_bytes)
    output: list[list[str]] = []
    locations: list[tuple[int, int, int]] = []
    with open_rows(source, **settings) as stream:
        if settings.get("max_rows") is not None and rows > settings["max_rows"]:
            raise InvalidOptionError("preview exceeds max_rows")
        budget.charge(LIST_BASE)
        eof = False
        for _ in range(rows):
            cells = next(stream, None)
            if not output and stream.header is not None:
                budget.charge(_cost(stream.header))
            if cells is None:
                eof = True
                break
            budget.charge(LIST_ITEM + _cost(cells) + 3 * 32)
            assert stream.location is not None
            locations.append(stream.location)
            output.append(cells)
        return Preview(stream.header, output, locations, eof)
