"""Strict, bounded validation of compatible CPU Arrow record batches."""

from __future__ import annotations

from dataclasses import MISSING, dataclass, field, fields
from typing import TYPE_CHECKING, Annotated, Literal, cast

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

    from . import _native
from . import _providers, _schema_cache
from . import _adapter_routes
from ._adapter_protocol import AdapterName, OperationName, SchemaDescription
from ._dataset import DatasetRule, GroupCount, GroupSum, Monotonic, SequenceStep, lower_dataset_rules
from ._predicates import AllOf, AnyOf, Compare, FieldRef, ItemPredicate, Not, RowPredicate, lower_predicates
from ._exact import (
    Date32, Date64, Time32, Time64, Timestamp, Duration, YearMonthInterval, DayTimeInterval,
    MonthDayNanoInterval, Decimal32, Decimal64, Decimal128, Decimal256, Ticks, Coefficient, Component,
)

_OrderedOperand = int | float | Ticks | Coefficient
_EqualityOperand = _OrderedOperand | YearMonthInterval | DayTimeInterval | MonthDayNanoInterval
from ._bridge import (
    _option_int,
    _report_from_native,
    _schema_report_from_native,
    _summary_option,
    _translate_native_error,
    _workers_option,
    _workspace_estimate_from_native,
)


class LicaniusError(Exception):
    """Base class for Licanius errors."""


class SchemaError(LicaniusError, ValueError):
    """A ValidationModel declaration is unsupported or inconsistent."""


class InvalidOptionError(LicaniusError, ValueError):
    """A validation cap or managed workspace budget is invalid."""


class LimitExceededError(LicaniusError):
    """An iterable contains more items than the caller's explicit limit."""

    def __init__(self, limit_name: str, limit: int):
        self.limit_name = limit_name
        self.limit = limit
        super().__init__(f"{limit_name} exceeded ({limit})")

    def __reduce__(self) -> tuple[type[object], tuple[object, ...], dict[str, object]]:
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.limit_name, self.limit), state


class JsonDocumentError(LicaniusError, ValueError):
    """A JSON document is malformed or violates its framing contract."""

    def __init__(self, code: str, byte_offset: int):
        self.code = code
        self.byte_offset = byte_offset
        super().__init__(f"{code} at byte {byte_offset}")

    def __reduce__(self) -> tuple[type[object], tuple[object, ...], dict[str, object]]:
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.code, self.byte_offset), state


class UnsupportedInputError(LicaniusError):
    """An input does not expose a supported Arrow or Python-row representation."""


@dataclass(frozen=True, slots=True)
class SchemaIssue:
    code: str
    name: str
    declaration_index: int | None = None
    source_index: int | None = None
    expected_type: str | None = None
    actual_type: str | None = None
    annotation_alias: str | None = None

    def __setstate__(self, state: list[object]) -> None:
        _restore_report_state(self, state)


@dataclass(frozen=True, slots=True)
class SchemaReport:
    issue_count: int
    issues: tuple[SchemaIssue, ...]
    valid: bool
    truncated: bool
    managed_bytes: int
    capacities: tuple[tuple[str, int], ...]


class SchemaMismatchError(UnsupportedInputError):
    """The input's Arrow names, order, or physical child types differ."""

    def __init__(self, report: SchemaReport):
        self.report = report
        super().__init__(f"Arrow schema has {report.issue_count} compatibility issue(s)")

    def __reduce__(self) -> tuple[type[object], tuple[object, ...], dict[str, object]]:
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.report,), state


class MemoryBudgetError(LicaniusError, MemoryError):
    """The planned native call workspace exceeds the explicit per-call budget."""

    def __init__(self, required_bytes: int | None, budget_bytes: int):
        self.required_bytes = required_bytes
        self.budget_bytes = budget_bytes
        detail = "unknown" if required_bytes is None else str(required_bytes)
        super().__init__(f"managed workspace requires {detail} bytes; budget is {budget_bytes} bytes")

    def __reduce__(self) -> tuple[type[object], tuple[object, ...], dict[str, object]]:
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.required_bytes, self.budget_bytes), state


class CountOverflowError(LicaniusError, OverflowError):
    """An exact row or validation error count exceeded its supported range."""


class ProducerError(LicaniusError):
    """An Arrow exporter, stream callback, or Python row producer failed."""


class ValidationError(LicaniusError):
    """Raised by ValidationReport.raise_for_errors()."""

    def __init__(self, report: ValidationReport):
        self.report = report
        super().__init__(f"validation found {report.error_count} issue(s)")

    def __reduce__(self) -> tuple[type[object], tuple[object, ...], dict[str, object]]:
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.report,), state


class UnsupportedOperationError(UnsupportedInputError):
    """Raised when a report records an adapter capability gap."""

    def __init__(self, report: ValidationReport):
        self.report = report
        reason = report.unsupported
        super().__init__("validation unsupported" if reason is None else f"{reason.adapter} does not support {reason.feature}")

    def __reduce__(self) -> tuple[type[object], tuple[object, ...], dict[str, object]]:
        return type(self), (self.report,), {**self.__dict__, "args": self.args}


@dataclass(frozen=True, slots=True)
class UnsupportedReason:
    adapter: AdapterName
    operation: OperationName
    feature: str
    path: tuple[str | int, ...] | None = None
    rule_id: str | None = None


@dataclass(frozen=True, slots=True)
class SupportResult:
    supported: bool
    reason: UnsupportedReason | None = None


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    row: int
    field_index: int | None
    field: str | None
    code: str

    def __setstate__(self, state: list[object]) -> None:
        _restore_report_state(self, state)

    @property
    def path(self) -> tuple[str | int, ...]:
        """Typed nested path; flat-schema issues have an empty path."""
        return ()

    @property
    def path_truncated(self) -> bool:
        """Whether the retained nested path was shortened for diagnostics."""
        return False

    @property
    def component(self) -> str | None:
        """Name of the first failing interval component, when applicable."""
        return None

    @property
    def rule_id(self) -> str | None:
        """Declared ID for a predicate finding."""
        return None

    def render_path(self) -> str:
        """Render the typed path with escaping and a 256-byte UTF-8 limit."""
        from ._providers import render_issue_path

        return render_issue_path(self.path, self.path_truncated)


@dataclass(frozen=True, slots=True)
class _NestedValidationIssue(ValidationIssue):
    path: tuple[str | int, ...] = ()
    path_truncated: bool = False


@dataclass(frozen=True, slots=True)
class _PredicateValidationIssue(_NestedValidationIssue):
    rule_id: str | None = None


@dataclass(frozen=True, slots=True)
class _ComponentValidationIssue(_NestedValidationIssue):
    component: str | None = None


@dataclass(frozen=True, slots=True)
class FailureCount:
    """An exact count of a primary error code for one declared field or row shape."""

    field_index: int | None
    field: str | None
    code: str
    count: int


@dataclass(frozen=True, slots=True)
class ValidationReport:
    rows_examined: int
    error_count: int | None
    errors: tuple[ValidationIssue, ...]
    valid: bool
    truncated: bool
    managed_bytes: int
    capacities: tuple[tuple[str, int], ...]

    requested_workers: int = field(default=1, compare=False)
    effective_workers: int | None = field(default=None, compare=False)
    simd_backends: tuple[str, ...] = field(default=(), compare=False)
    failure_summary: tuple[FailureCount, ...] | None = None

    unsupported: UnsupportedReason | None = None

    @property
    def status(self) -> Literal["valid", "invalid", "unsupported"]:
        if self.unsupported is not None:
            return "unsupported"
        return "valid" if self.valid else "invalid"

    def __setstate__(self, state: list[object]) -> None:
        _restore_report_state(self, state)

    def __str__(self) -> str:
        return (
            f"ValidationReport(rows_examined={self.rows_examined}, "
            f"error_count={self.error_count}, retained_errors={len(self.errors)}, "
            f"truncated={self.truncated}, managed_bytes={self.managed_bytes})"
        )

    def raise_for_errors(self) -> None:
        if self.unsupported is not None:
            raise UnsupportedOperationError(self)
        if not self.valid:
            raise ValidationError(self)


@dataclass(frozen=True, slots=True)
class WorkspaceEstimate:
    required_bytes: int
    categories: tuple[tuple[str, int], ...]
    estimate: str
    requested_workers: int = 1
    effective_workers_upper_bound: int = 1
    worker_assumptions: tuple[str, ...] = ()

    def __setstate__(self, state: list[object]) -> None:
        _restore_report_state(self, state)


class UInt8:
    """Exact Arrow uint8 values."""


class UInt16:
    """Exact Arrow uint16 values."""


class UInt32:
    """Exact Arrow uint32 values."""


class UInt64:
    """Exact Arrow uint64 values."""


class Int8:
    """Exact Arrow int8 values."""


class Int16:
    """Exact Arrow int16 values."""


class Int32:
    """Exact Arrow int32 values."""


class Int64:
    """Exact Arrow int64 values."""


class Float32:
    """Exact Arrow float32 values."""


class Float64:
    """Exact Arrow float64 values."""


class Bool:
    """Exact Arrow boolean values."""


class _NumericConstraint:
    __slots__ = ()

    def _key(self) -> tuple[tuple[type[object], object], ...]:
        # Annotated interning must not conflate bool, int and float endpoints.
        values = (getattr(self, field.name) for field in fields(cast("DataclassInstance", self)))
        return tuple((type(value), value) for value in values)

    def __eq__(self, other: object) -> bool:
        if type(self) is not type(other) or not isinstance(other, _NumericConstraint):
            return NotImplemented
        return self._key() == other._key()

    def __hash__(self) -> int:
        return hash((type(self), self._key()))


@dataclass(frozen=True, slots=True, eq=False)
class Gt(_NumericConstraint):
    value: _OrderedOperand


@dataclass(frozen=True, slots=True, eq=False)
class Ge(_NumericConstraint):
    value: _OrderedOperand


@dataclass(frozen=True, slots=True, eq=False)
class Lt(_NumericConstraint):
    value: _OrderedOperand


@dataclass(frozen=True, slots=True, eq=False)
class Le(_NumericConstraint):
    value: _OrderedOperand


@dataclass(frozen=True, slots=True, eq=False)
class Range(_NumericConstraint):
    lower: _OrderedOperand
    upper: _OrderedOperand


@dataclass(frozen=True, slots=True, eq=False)
class Min(_NumericConstraint):
    value: _OrderedOperand


@dataclass(frozen=True, slots=True, eq=False)
class Max(_NumericConstraint):
    value: _OrderedOperand


@dataclass(frozen=True, slots=True, eq=False)
class Eq(_NumericConstraint):
    value: _EqualityOperand


@dataclass(frozen=True, slots=True, eq=False)
class Ne(_NumericConstraint):
    value: _EqualityOperand


@dataclass(frozen=True, slots=True, eq=False)
class MultipleOf(_NumericConstraint):
    value: _OrderedOperand


@dataclass(frozen=True, slots=True)
class Nullable:
    """Mark a field as accepting Arrow null slots."""


@dataclass(frozen=True, slots=True, eq=False)
class Dictionary:
    """Require dictionary-encoded Arrow storage with an explicit integer key type."""

    index_type: type


@dataclass(frozen=True, slots=True, eq=False)
class RunEndEncoded:
    """Require run-end-encoded Arrow storage with an explicit signed run-end type."""

    run_end_type: type


@dataclass(frozen=True, slots=True, eq=False)
class Column:
    """Map a declared field to an existing external column name."""

    name: str

    def __eq__(self, other: object) -> bool:
        if type(self) is not type(other) or not isinstance(other, Column):
            return NotImplemented
        if type(self.name) is str and type(other.name) is str:
            return self.name == other.name
        return self.name is other.name

    def __hash__(self) -> int:
        # Annotated caching must not let a non-exact name reuse a valid alias.
        return hash(self.name) if type(self.name) is str else id(self.name)


class Utf8:
    """Flat Arrow UTF-8 with signed 32-bit offsets."""


class LargeUtf8:
    """Flat Arrow UTF-8 with signed 64-bit offsets."""


class Binary:
    """Flat Arrow binary with signed 32-bit offsets."""


class LargeBinary:
    """Flat Arrow binary with signed 64-bit offsets."""


@dataclass(frozen=True, slots=True, eq=False)
class _Length:
    value: int


class MinLength(_Length):
    __slots__ = ()


class MaxLength(_Length):
    __slots__ = ()


class ExactLength(_Length):
    __slots__ = ()


class MinByteLength(_Length):
    __slots__ = ()


class MaxByteLength(_Length):
    __slots__ = ()


class ExactByteLength(_Length):
    __slots__ = ()


@dataclass(frozen=True, slots=True, eq=False)
class _Literal:
    value: str


class StartsWith(_Literal):
    __slots__ = ()


class EndsWith(_Literal):
    __slots__ = ()


class Contains(_Literal):
    __slots__ = ()


@dataclass(frozen=True, slots=True)
class NotBlank:
    """Require a character outside the documented whitespace set."""


@dataclass(frozen=True, slots=True, eq=False)
class Pattern:
    """Declare a bounded Rust Unicode regex search or full match."""

    expr: str
    mode: str = field(default="search", kw_only=True)


@dataclass(frozen=True, slots=True, eq=False, init=False)
class OneOf:
    """Declare exact membership in a finite set of canonical scalar values."""

    _values: tuple[object, ...]
    _enum_type: object = field(default=None, repr=False)
    _from_enum: bool = field(default=False, repr=False)

    def __init__(self, *values: object):
        object.__setattr__(self, "_values", values)
        object.__setattr__(self, "_enum_type", None)
        object.__setattr__(self, "_from_enum", False)

    @classmethod
    def from_enum(cls, enum_type: type) -> "OneOf":
        rule = cls()
        object.__setattr__(rule, "_enum_type", enum_type)
        object.__setattr__(rule, "_from_enum", True)
        return rule


@dataclass(frozen=True, slots=True)
class Email:
    """Check the documented offline ASCII email syntax."""


@dataclass(frozen=True, slots=True)
class Url:
    """Check the documented absolute HTTP(S) URL syntax."""


@dataclass(frozen=True, slots=True)
class Uuid:
    """Check the hyphenated hexadecimal UUID spelling."""


NonEmptyStr = Annotated[Utf8, MinLength(1)]


PositiveFloat = Annotated[Float64, Gt(0.0)]
NegativeFloat = Annotated[Float64, Lt(0.0)]
NonNegativeFloat = Annotated[Float64, Ge(0.0)]
NonPositiveFloat = Annotated[Float64, Le(0.0)]
PositiveInt = Annotated[Int64, Gt(0)]
NonNegativeInt = Annotated[Int64, Ge(0)]
NegativeInt = Annotated[Int64, Lt(0)]
NonPositiveInt = Annotated[Int64, Le(0)]


def _text_source_layouts(mapping: object, field_count: int) -> dict[str, str]:
    if type(mapping) is not dict or not mapping:
        raise InvalidOptionError("text_sources must be a nonempty exact dict")
    if len(mapping) > field_count:
        raise InvalidOptionError("text_sources contains an unknown field")
    layouts: dict[str, str] = {}
    for key, descriptor in mapping.items():
        if type(key) is not str or (descriptor is not Utf8 and descriptor is not LargeUtf8):
            raise InvalidOptionError("text_sources requires exact field names and Utf8 or LargeUtf8")
        layouts[key] = "Utf8" if descriptor is Utf8 else "LargeUtf8"
    return layouts


class CompiledSchema:
    """Immutable compiled schema. Construct instances with ``Model.compile()``."""

    __slots__ = ("_description", "_plans", "fields", "model_name", "_annotation_aliases", "__weakref__")

    _description: SchemaDescription
    _plans: _providers.PlanCache
    if TYPE_CHECKING:
        @property
        def fields(self) -> tuple[str, ...]: ...
        @property
        def model_name(self) -> str: ...

    _annotation_aliases: tuple[str | None, ...]

    def __init__(
        self,
        description: SchemaDescription,
        fields: tuple[str, ...],
        model_name: str,
        *,
        annotation_aliases: tuple[str | None, ...] = (),
    ):
        if hasattr(self, "_description"):
            raise AttributeError("CompiledSchema instances are immutable")
        object.__setattr__(self, "_description", description)
        object.__setattr__(self, "_plans", _providers.PlanCache())
        object.__setattr__(self, "fields", fields)
        object.__setattr__(self, "model_name", model_name)
        object.__setattr__(self, "_annotation_aliases", annotation_aliases)

    @property
    def _native_schema(self) -> _native.NativeSchema:
        return self._plans.get(
            _providers.COMBINED_PLAN, lambda: _providers.prepare_combined(self._description),
        )

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("CompiledSchema instances are immutable")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("CompiledSchema instances are immutable")

    @property
    def records(self) -> _adapter_routes.RecordsOperations:
        return _adapter_routes.RecordsOperations(self)

    @property
    def arrow(self) -> _adapter_routes.ArrowOperations:
        return _adapter_routes.ArrowOperations(self)

    @property
    def json(self) -> _adapter_routes.JsonOperations:
        return _adapter_routes.JsonOperations(self)

    def check_support(
        self, *, adapter: AdapterName, operation: OperationName = "validate", **options: object,
    ) -> SupportResult:
        """Check schema and operation support without consulting any source."""
        return _adapter_routes.check_support(self, adapter, operation, options)

    def estimate_workspace(
        self,
        *,
        mode: str,
        max_errors: int = 100,
        workers: int = 1,
        summarize: bool = False,
        large_string_cache: bool = False,
        text_sources: dict[str, type[Utf8] | type[LargeUtf8]] | None = None,
    ) -> WorkspaceEstimate:
        return _adapter_routes.estimate_workspace(
            self, mode, max_errors, workers, summarize, large_string_cache, text_sources,
        )

    def check_schema(
        self,
        metadata: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
    ) -> SchemaReport:
        return self.arrow.check_schema(metadata, max_errors=max_errors, memory_budget=memory_budget)

    def validate_many(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
        max_batches: int | None = None,
        workers: int = 1,
        summarize: bool = False,
    ) -> ValidationReport:
        return self.arrow.validate(source, max_errors=max_errors, memory_budget=memory_budget, max_batches=max_batches, workers=workers, summarize=summarize)

    def validate_arrow_text(
        self,
        source: object,
        *,
        text_sources: dict[str, type[Utf8] | type[LargeUtf8]],
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
        max_batches: int | None = None,
        workers: int = 1,
        summarize: bool = False,
    ) -> ValidationReport:
        """Check explicitly selected Arrow text columns without materializing output."""
        return self.arrow.validate_text(source, text_sources=text_sources, max_errors=max_errors, memory_budget=memory_budget, max_batches=max_batches, workers=workers, summarize=summarize)

    def coerce_arrow_text(
        self,
        source: object,
        *,
        text_sources: dict[str, type[Utf8] | type[LargeUtf8]],
        max_output_bytes: int,
        max_batches: int,
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
        workers: int = 1,
        summarize: bool = False,
    ) -> tuple[ValidationReport, object | None]:
        """Return a report and an atomically validated PyArrow table, or None on findings."""
        return self.arrow.coerce_text(source, text_sources=text_sources, max_output_bytes=max_output_bytes, max_batches=max_batches, max_errors=max_errors, memory_budget=memory_budget, workers=workers, summarize=summarize)

    def validate_row(self, row: object, *, max_errors: int = 100, memory_budget: int = 64 * 1024**2, coerce: bool = False, summarize: bool = False) -> ValidationReport:
        return self.records.validate_one(row, max_errors=max_errors, memory_budget=memory_budget, coerce=coerce, summarize=summarize)

    def validate_rows(self, rows: object, *, max_errors: int = 100, memory_budget: int = 64 * 1024**2, max_rows: int | None = None, coerce: bool = False, summarize: bool = False) -> ValidationReport:
        return self.records.validate(rows, max_errors=max_errors, memory_budget=memory_budget, max_rows=max_rows, coerce=coerce, summarize=summarize)

    def coerce_rows(self, rows: object, *, max_errors: int = 100, memory_budget: int = 64 * 1024**2, max_rows: int | None = None, summarize: bool = False) -> tuple[ValidationReport, list[dict[str, object]] | None]:
        return self.records.coerce(rows, max_errors=max_errors, memory_budget=memory_budget, max_rows=max_rows, summarize=summarize)

    def validate_json(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
        max_rows: int | None = None,
        coerce: bool = False,
    ) -> ValidationReport:
        return self.json.validate(source, max_errors=max_errors, memory_budget=memory_budget, max_rows=max_rows, coerce=coerce)

    def coerce_json(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
        max_rows: int | None = None,
        large_string_cache: bool = False,
    ) -> tuple[ValidationReport, list[dict[str, object]] | None]:
        return self.json.coerce(source, max_errors=max_errors, memory_budget=memory_budget, max_rows=max_rows, large_string_cache=large_string_cache)

    def _combined_estimate_workspace(
        self,
        *,
        max_errors: int = 100,
        mode: str,
        workers: int = 1,
        summarize: bool = False,
        large_string_cache: bool = False,
        text_sources: dict[str, type[Utf8] | type[LargeUtf8]] | None = None,
    ) -> WorkspaceEstimate:
        cap = _option_int("max_errors", max_errors)
        workers = _workers_option(workers)
        _summary_option(summarize)
        if type(large_string_cache) is not bool:
            raise InvalidOptionError("large_string_cache must be an exact bool")
        if type(mode) is not str or mode not in {
            "arrow", "arrow_text", "arrow_text_output", "rows", "rows_coerce", "rows_output",
            "json", "json_coerce", "json_output",
        }:
            raise InvalidOptionError("unknown workspace mode")
        if mode.startswith("json") and summarize:
            raise InvalidOptionError("summarize is unavailable for JSON workspace modes")
        if mode in ("arrow_text", "arrow_text_output"):
            if large_string_cache:
                raise InvalidOptionError("large_string_cache requires nested JSON output")
            layouts = _text_source_layouts(text_sources, len(self.fields))
            try:
                data = self._native_schema.estimate_arrow_text(
                    layouts, mode, cap, workers, summarize,
                )
            except MemoryError:
                raise
            except Exception as error:
                raise _translate_native_error(error) from error
            return _workspace_estimate_from_native(data, mode, workers)
        if text_sources is not None:
            raise InvalidOptionError("text_sources requires an Arrow text workspace mode")
        if mode != "arrow" and workers != 1:
            raise InvalidOptionError("row modes require workers=1")
        try:
            data = self._native_schema.estimate_workspace(
                cap, mode=mode, workers=workers, summarize=summarize,
                large_string_cache=large_string_cache,
            )
        except Exception as error:
            raise _translate_native_error(error) from error
        return _workspace_estimate_from_native(data, mode, workers)

    def _combined_check_schema(
        self,
        metadata: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
    ) -> SchemaReport:
        cap = _option_int("max_errors", max_errors)
        budget = _option_int("memory_budget", memory_budget)
        try:
            return _schema_report_from_native(
                self._native_schema.check_schema(metadata, max_errors=cap, memory_budget=budget),
                self._annotation_aliases,
            )
        except MemoryError:
            raise
        except Exception as error:
            raise _translate_native_error(error, annotation_aliases=self._annotation_aliases) from error

    def _combined_validate_many(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
        max_batches: int | None = None,
        workers: int = 1,
        summarize: bool = False,
    ) -> ValidationReport:
        cap = _option_int("max_errors", max_errors)
        budget = _option_int("memory_budget", memory_budget)
        workers = _workers_option(workers)
        _summary_option(summarize)
        if max_batches is not None:
            max_batches = _option_int("max_batches", max_batches)
        try:
            data = self._native_schema.validate_many(
                source, max_errors=cap, memory_budget=budget, max_batches=max_batches,
                workers=workers, summarize=summarize
            )
        except MemoryError:
            raise
        except Exception as error:
            raise _translate_native_error(error, annotation_aliases=self._annotation_aliases) from error
        return _report_from_native(data)

    def _combined_validate_arrow_text(
        self,
        source: object,
        *,
        text_sources: dict[str, type[Utf8] | type[LargeUtf8]],
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
        max_batches: int | None = None,
        workers: int = 1,
        summarize: bool = False,
    ) -> ValidationReport:
        """Check explicitly selected Arrow text columns without materializing output."""
        report, _ = self._arrow_text(
            source, text_sources, max_errors, memory_budget, max_batches, workers, summarize, None,
        )
        return report

    def _combined_coerce_arrow_text(
        self,
        source: object,
        *,
        text_sources: dict[str, type[Utf8] | type[LargeUtf8]],
        max_output_bytes: int,
        max_batches: int,
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
        workers: int = 1,
        summarize: bool = False,
    ) -> tuple[ValidationReport, object | None]:
        """Return a report and an atomically validated PyArrow table, or None on findings."""
        return self._arrow_text(
            source, text_sources, max_errors, memory_budget,
            _option_int("max_batches", max_batches), workers, summarize,
            _option_int("max_output_bytes", max_output_bytes),
        )

    def _arrow_text(
        self,
        source: object,
        text_sources: dict[str, type[Utf8] | type[LargeUtf8]],
        max_errors: int,
        memory_budget: int,
        max_batches: int | None,
        workers: int,
        summarize: bool,
        max_output_bytes: int | None,
    ) -> tuple[ValidationReport, object | None]:
        cap = _option_int("max_errors", max_errors)
        budget = _option_int("memory_budget", memory_budget)
        workers = _workers_option(workers)
        _summary_option(summarize)
        if max_batches is not None:
            max_batches = _option_int("max_batches", max_batches)
        layouts = _text_source_layouts(text_sources, len(self.fields))
        try:
            data, output = self._native_schema.arrow_text(
                source, layouts, cap, budget, max_batches, workers, summarize, max_output_bytes,
            )
        except (MemoryError, ImportError):
            raise
        except Exception as error:
            raise _translate_native_error(error, annotation_aliases=self._annotation_aliases) from error
        return _report_from_native(data), output

    def _combined_validate_row(self, row: object, *, max_errors: int = 100, memory_budget: int = 64 * 1024**2, coerce: bool = False, summarize: bool = False) -> ValidationReport:
        _summary_option(summarize)
        cap = _option_int("max_errors", max_errors)
        budget = _option_int("memory_budget", memory_budget)
        if type(coerce) is not bool:
            raise InvalidOptionError("coerce must be an exact bool")
        try:
            data = self._native_schema.validate_row(
                row, max_errors=cap, memory_budget=budget, coerce=coerce, summarize=summarize
            )
        except MemoryError:
            raise
        except Exception as error:
            raise _translate_native_error(error) from error
        return _report_from_native(data)

    def _combined_validate_rows(self, rows: object, *, max_errors: int = 100, memory_budget: int = 64 * 1024**2, max_rows: int | None = None, coerce: bool = False, summarize: bool = False) -> ValidationReport:
        _summary_option(summarize)
        cap = _option_int("max_errors", max_errors)
        budget = _option_int("memory_budget", memory_budget)
        if max_rows is not None:
            max_rows = _option_int("max_rows", max_rows)
        if type(coerce) is not bool:
            raise InvalidOptionError("coerce must be an exact bool")
        try:
            data = self._native_schema.validate_rows(
                rows,
                max_errors=cap,
                memory_budget=budget,
                max_rows=max_rows,
                coerce=coerce,
                summarize=summarize,
            )
        except MemoryError:
            raise
        except Exception as error:
            raise _translate_native_error(error) from error
        return _report_from_native(data)

    def _combined_coerce_rows(self, rows: object, *, max_errors: int = 100, memory_budget: int = 64 * 1024**2, max_rows: int | None = None, summarize: bool = False) -> tuple[ValidationReport, list[dict[str, object]] | None]:
        if type(rows) is not list:
            raise UnsupportedInputError("coerce_rows requires an exact list of dictionaries")
        _summary_option(summarize)
        cap = _option_int("max_errors", max_errors)
        budget = _option_int("memory_budget", memory_budget)
        if max_rows is not None:
            max_rows = _option_int("max_rows", max_rows)
        try:
            data, output = self._native_schema.coerce_rows(
                rows,
                max_errors=cap,
                memory_budget=budget,
                max_rows=max_rows,
                summarize=summarize,
            )
        except MemoryError:
            raise
        except Exception as error:
            raise _translate_native_error(error) from error
        return _report_from_native(data), output

    def _combined_validate_json(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
        max_rows: int | None = None,
        coerce: bool = False,
    ) -> ValidationReport:
        cap = _option_int("max_errors", max_errors)
        budget = _option_int("memory_budget", memory_budget)
        if max_rows is not None:
            max_rows = _option_int("max_rows", max_rows)
        if type(coerce) is not bool:
            raise InvalidOptionError("coerce must be an exact bool")
        try:
            data = self._native_schema.validate_json(
                source,
                max_errors=cap,
                memory_budget=budget,
                max_rows=max_rows,
                coerce=coerce,
            )
        except MemoryError:
            raise
        except Exception as error:
            raise _translate_native_error(error) from error
        return _report_from_native(data)

    def _combined_coerce_json(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
        max_rows: int | None = None,
        large_string_cache: bool = False,
    ) -> tuple[ValidationReport, list[dict[str, object]] | None]:
        cap = _option_int("max_errors", max_errors)
        budget = _option_int("memory_budget", memory_budget)
        if type(large_string_cache) is not bool:
            raise InvalidOptionError("large_string_cache must be an exact bool")
        if max_rows is not None:
            max_rows = _option_int("max_rows", max_rows)
        try:
            data, output = self._native_schema.coerce_json(
                source,
                max_errors=cap,
                memory_budget=budget,
                max_rows=max_rows,
                large_string_cache=large_string_cache,
            )
        except MemoryError:
            raise
        except Exception as error:
            raise _translate_native_error(error) from error
        return _report_from_native(data), output


class ValidationModel:
    """Base for ordered declarative schemas. Instances are not data models."""

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        if "." in cls.__qualname__:
            from ._annotations import _record_declaration_scope

            _record_declaration_scope(cls)

    def __init__(self, *_: object, **__: object) -> None:
        raise TypeError("ValidationModel classes declare schemas and cannot be instantiated")

    @classmethod
    def compile(
        cls, *, predicates: tuple[RowPredicate | ItemPredicate, ...] = (),
        dataset_rules: tuple[DatasetRule, ...] = (),
    ) -> CompiledSchema:
        if type(predicates) is tuple and not predicates and type(dataset_rules) is tuple and not dataset_rules:
            return _schema_cache.get_or_compile(cls)
        from ._compiler import compile_model

        rules = lower_dataset_rules(dataset_rules)
        description = compile_model(cls, ValidationModel, lower_predicates(predicates), rules)
        return CompiledSchema(description, description.names, cls.__name__, annotation_aliases=description.annotation_aliases)

    @classmethod
    def _compile_uncached(cls) -> CompiledSchema:
        from ._compiler import compile_model

        description = compile_model(cls, ValidationModel)
        return CompiledSchema(description, description.names, cls.__name__, annotation_aliases=description.annotation_aliases)

    @classmethod
    def clear_schema_cache(cls) -> None:
        """Forget this model's compiled snapshot; existing snapshots remain usable."""
        _schema_cache.clear(cls)


def _restore_report_state(
    report: SchemaIssue | ValidationIssue | ValidationReport | WorkspaceEstimate,
    state: list[object],
) -> None:
    # Frozen, slotted dataclasses pickle field values in declaration order.
    # Reports saved by older versions can omit fields added later.
    for index, slot in enumerate(fields(report)):
        value = state[index] if index < len(state) else slot.default
        if value is MISSING:
            raise ValueError(f"serialized report is missing {slot.name}")
        object.__setattr__(report, slot.name, value)


__all__ = [
    "AllOf", "AnyOf", "Compare", "FieldRef", "ItemPredicate", "Not", "RowPredicate",
    "Date32", "Date64", "Time32", "Time64", "Timestamp", "Duration", "YearMonthInterval",
    "DayTimeInterval", "MonthDayNanoInterval", "Decimal32", "Decimal64", "Decimal128",
    "Monotonic", "SequenceStep", "GroupCount", "GroupSum",
    "Decimal256", "Ticks", "Coefficient", "Component",
    "CompiledSchema", "ValidationModel", "UInt8", "UInt16", "UInt32", "UInt64", "Int8", "Int16", "Int32", "Int64", "Float32", "Float64", "Bool", "Gt", "Ge",
    "Lt", "Le", "Range", "Min", "Max", "Eq", "Ne", "MultipleOf", "Nullable", "Column", "PositiveFloat",
    "Dictionary", "RunEndEncoded", "Utf8", "LargeUtf8", "Binary", "LargeBinary",
    "MinLength", "MaxLength", "ExactLength", "MinByteLength", "MaxByteLength", "ExactByteLength",
    "StartsWith", "EndsWith", "Contains", "NonEmptyStr", "NotBlank", "Pattern", "OneOf",
    "Email", "Url", "Uuid", "JsonDocumentError",
    "NegativeFloat", "NonNegativeFloat", "NonPositiveFloat", "PositiveInt", "NonNegativeInt",
    "NegativeInt", "NonPositiveInt", "ValidationReport",
    "ValidationIssue", "FailureCount", "SchemaReport", "SchemaIssue", "WorkspaceEstimate", "LicaniusError",
    "SchemaError", "InvalidOptionError", "UnsupportedInputError", "UnsupportedOperationError", "UnsupportedReason", "SupportResult", "SchemaMismatchError",
    "MemoryBudgetError", "CountOverflowError", "ProducerError", "ValidationError", "LimitExceededError",
]
