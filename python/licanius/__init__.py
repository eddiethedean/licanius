"""Strict, bounded validation of compatible CPU Arrow record batches."""

from __future__ import annotations

import inspect
import math
import re
import sys
import struct
import threading
import types
import typing
import weakref
from dataclasses import MISSING, dataclass, field, fields
from typing import Annotated, ClassVar, get_args, get_origin, get_type_hints

from . import _native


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

    def __reduce__(self):
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.limit_name, self.limit), state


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

    def __reduce__(self):
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.report,), state


class MemoryBudgetError(LicaniusError, MemoryError):
    """The planned native call workspace exceeds the explicit per-call budget."""

    def __init__(self, required_bytes: int | None, budget_bytes: int):
        self.required_bytes = required_bytes
        self.budget_bytes = budget_bytes
        detail = "unknown" if required_bytes is None else str(required_bytes)
        super().__init__(f"managed workspace requires {detail} bytes; budget is {budget_bytes} bytes")

    def __reduce__(self):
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

    def __reduce__(self):
        state = {**self.__dict__, "args": self.args}
        return type(self), (self.report,), state


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    row: int
    field_index: int | None
    field: str | None
    code: str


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
    error_count: int
    errors: tuple[ValidationIssue, ...]
    valid: bool
    truncated: bool
    managed_bytes: int
    capacities: tuple[tuple[str, int], ...]

    requested_workers: int = field(default=1, compare=False)
    effective_workers: int | None = field(default=None, compare=False)
    simd_backends: tuple[str, ...] = field(default=(), compare=False)
    failure_summary: tuple[FailureCount, ...] | None = None

    def __setstate__(self, state: list[object]) -> None:
        _restore_report_state(self, state)

    def raise_for_errors(self) -> None:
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


def _restore_report_state(report: ValidationReport | WorkspaceEstimate, state: list[object]) -> None:
    # Frozen, slotted dataclasses pickle field values in declaration order.
    # The published 0.2.0 objects omit the appended execution fields.
    for index, slot in enumerate(fields(report)):
        value = state[index] if index < len(state) else slot.default
        if value is MISSING:
            raise ValueError(f"serialized report is missing {slot.name}")
        object.__setattr__(report, slot.name, value)


class UInt8:
    """Exact Arrow uint8 values."""


class UInt16: """Exact Arrow uint16 values."""
class UInt32: """Exact Arrow uint32 values."""
class UInt64:
    """Exact Arrow uint64 values."""


class Int8: """Exact Arrow int8 values."""
class Int16: """Exact Arrow int16 values."""
class Int32: """Exact Arrow int32 values."""
class Int64: """Exact Arrow int64 values."""
class Float32: """Exact Arrow float32 values."""
class Float64:
    """Exact Arrow float64 values."""


class Bool: """Exact Arrow boolean values."""


class _NumericConstraint:
    __slots__ = ()

    def _key(self):
        # Annotated interning must not conflate bool, int and float endpoints.
        values = (getattr(self, field.name) for field in fields(self))
        return tuple((type(value), value) for value in values)

    def __eq__(self, other: object) -> bool:
        if type(self) is not type(other):
            return NotImplemented
        return self._key() == other._key()

    def __hash__(self) -> int:
        return hash((type(self), self._key()))


@dataclass(frozen=True, slots=True, eq=False)
class Gt(_NumericConstraint):
    value: int | float


@dataclass(frozen=True, slots=True, eq=False)
class Ge(_NumericConstraint):
    value: int | float


@dataclass(frozen=True, slots=True, eq=False)
class Lt(_NumericConstraint):
    value: int | float


@dataclass(frozen=True, slots=True, eq=False)
class Le(_NumericConstraint):
    value: int | float


@dataclass(frozen=True, slots=True, eq=False)
class Range(_NumericConstraint):
    lower: int | float
    upper: int | float


@dataclass(frozen=True, slots=True, eq=False)
class Min(_NumericConstraint):
    value: int | float


@dataclass(frozen=True, slots=True, eq=False)
class Max(_NumericConstraint):
    value: int | float


@dataclass(frozen=True, slots=True, eq=False)
class Eq(_NumericConstraint):
    value: int | float | bool


@dataclass(frozen=True, slots=True, eq=False)
class Ne(_NumericConstraint):
    value: int | float | bool


@dataclass(frozen=True, slots=True, eq=False)
class MultipleOf(_NumericConstraint):
    value: int | float


@dataclass(frozen=True, slots=True)
class Nullable:
    """Mark a field as accepting Arrow null slots."""


@dataclass(frozen=True, slots=True, eq=False)
class Column:
    """Map a declared field to an existing external column name."""

    name: str

    def __eq__(self, other: object) -> bool:
        if type(self) is not type(other):
            return NotImplemented
        if type(self.name) is str and type(other.name) is str:
            return self.name == other.name
        return self.name is other.name

    def __hash__(self) -> int:
        # Annotated caching must not let a non-exact name reuse a valid alias.
        return hash(self.name) if type(self.name) is str else id(self.name)


PositiveFloat = Annotated[Float64, Gt(0.0)]
NegativeFloat = Annotated[Float64, Lt(0.0)]
NonNegativeFloat = Annotated[Float64, Ge(0.0)]
NonPositiveFloat = Annotated[Float64, Le(0.0)]
PositiveInt = Annotated[Int64, Gt(0)]
NonNegativeInt = Annotated[Int64, Ge(0)]
NegativeInt = Annotated[Int64, Lt(0)]
NonPositiveInt = Annotated[Int64, Le(0)]


def _option_int(name: str, value: object) -> int:
    if type(value) is not int or value < 0 or value > sys.maxsize:
        raise InvalidOptionError(f"{name} must be a nonnegative Python int within the native size range")
    return value


def _workers_option(workers: object) -> int:
    if type(workers) is not int or not 1 <= workers <= 64:
        raise InvalidOptionError("workers must be a Python int between 1 and 64")
    return workers


def _summary_option(summarize: object) -> None:
    if type(summarize) is not bool:
        raise InvalidOptionError("summarize must be an exact bool")


def _capacities(data: dict[str, typing.Any], *, rows: bool) -> tuple[tuple[str, int], ...]:
    capacities = [
        ("report", data["report_bytes"]),
        ("row_field_slots" if rows else "primitive_field_views", data["field_view_bytes"]),
        ("sample_records", data["sample_bytes"]),
    ]
    if rows:
        capacities.append(("extra_key_samples", data["extra_sample_bytes"]))
        if data["conversion_bytes"]:
            capacities.append(("conversion_values", data["conversion_bytes"]))
    capacities.append(("schema_compatibility", data["schema_bytes"]))
    if data.get("partition_bytes"):
        capacities.append(("worker_partitions", data["partition_bytes"]))
        capacities.append(("worker_handles", data["scheduler_bytes"]))
    if data.get("summary_bytes"):
        capacities.append(("failure_summary", data["summary_bytes"]))
    return tuple(capacities)


def _report_from_native(data: dict[str, typing.Any]) -> ValidationReport:
    summary = data.get("failure_summary")
    return ValidationReport(
        rows_examined=data["rows_examined"],
        error_count=data["error_count"],
        errors=tuple(ValidationIssue(*item) for item in data["errors"]),
        valid=data["valid"],
        truncated=data["truncated"],
        managed_bytes=data["managed_bytes"],
        capacities=_capacities(data, rows=data.get("row_mode", False)),
        requested_workers=data.get("requested_workers", 1),
        effective_workers=data["effective_workers"],
        simd_backends=data.get("simd_backends", ()),
        failure_summary=None if summary is None else tuple(FailureCount(*item) for item in summary),
    )


def _schema_report_from_native(data: dict[str, typing.Any]) -> SchemaReport:
    capacities = (
        ("schema_report", data["report_bytes"]),
        ("schema_issue_samples", data["sample_bytes"]),
    )
    if data.get("schema_name_lookup_bytes"):
        capacities += (("schema_name_lookup", data["schema_name_lookup_bytes"]),)
    return SchemaReport(
        issue_count=data["issue_count"],
        issues=tuple(SchemaIssue(**item) for item in data["issues"]),
        valid=data["valid"],
        truncated=data["truncated"],
        managed_bytes=data["managed_bytes"],
        capacities=capacities,
    )


def _bounded_error_text(error: BaseException) -> str:
    # Native producer messages may be supplied by an external callback. Keep
    # the public exception bounded; the original error remains its cause.
    text = str(error)
    prefix = text[:1024].encode("utf-8", errors="replace")
    if len(text) <= 1024 and len(prefix) <= 1024:
        return prefix.decode("utf-8")
    return prefix[:1021].decode("utf-8", errors="ignore") + "…"


def _translate_native_error(error: BaseException) -> LicaniusError:
    if isinstance(error, _native.NativeLimitExceededError):
        match = re.search(r"(max_batches|max_rows) exceeded \((\d+)\)", str(error))
        return LimitExceededError(match.group(1), int(match.group(2))) if match else LimitExceededError("unknown", 0)
    if isinstance(error, _native.NativeMemoryBudgetError):
        return MemoryBudgetError(
            getattr(error, "required_bytes", None),
            getattr(error, "budget_bytes", 0),
        )
    if isinstance(error, _native.NativeUnsupportedInputError):
        return UnsupportedInputError(_bounded_error_text(error))
    if isinstance(error, _native.NativeSchemaMismatchError):
        report_data = getattr(error, "report", None)
        if report_data is not None:
            return SchemaMismatchError(_schema_report_from_native(report_data))
        return UnsupportedInputError(_bounded_error_text(error))
    if isinstance(error, _native.NativeProducerError):
        return ProducerError(_bounded_error_text(error))
    if isinstance(error, _native.NativeCountOverflowError):
        return CountOverflowError(str(error))
    if isinstance(error, _native.NativeInvalidOptionError):
        return InvalidOptionError(str(error))
    return ProducerError("producer or export callback failed")


class CompiledSchema:
    """Immutable compiled schema. Construct instances with ``Model.compile()``."""

    __slots__ = ("_native_schema", "fields", "model_name")

    def __init__(self, native_schema: _native.NativeSchema, fields: tuple[str, ...], model_name: str):
        if hasattr(self, "_native_schema"):
            raise AttributeError("CompiledSchema instances are immutable")
        object.__setattr__(self, "_native_schema", native_schema)
        object.__setattr__(self, "fields", fields)
        object.__setattr__(self, "model_name", model_name)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("CompiledSchema instances are immutable")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("CompiledSchema instances are immutable")

    def estimate_workspace(
        self,
        *,
        max_errors: int = 100,
        mode: str = "arrow",
        workers: int = 1,
        summarize: bool = False,
    ) -> WorkspaceEstimate:
        cap = _option_int("max_errors", max_errors)
        workers = _workers_option(workers)
        _summary_option(summarize)
        if type(mode) is not str or mode not in {"arrow", "rows", "rows_coerce", "rows_output"}:
            raise InvalidOptionError("mode must be arrow, rows, rows_coerce, or rows_output")
        if mode != "arrow" and workers != 1:
            raise InvalidOptionError("row modes require workers=1")
        try:
            data = self._native_schema.estimate_workspace(cap, mode=mode, workers=workers, summarize=summarize)
        except Exception as error:
            raise _translate_native_error(error) from error
        bound = data["effective_workers_upper_bound"]
        if mode != "arrow":
            assumptions = ("Python record traversal is serial",)
        elif workers == 1:
            assumptions = ("One requested Arrow partition",)
        elif bound == 1:
            assumptions = ("Arrow detail caps above 1024 use serial execution",)
        else:
            assumptions = (
                "Reserve for the requested maximum before Arrow export",
                "Effective Arrow partitions depend on host availability and per-batch work",
            )
        return WorkspaceEstimate(
            data["required_bytes"], _capacities(data, rows=mode != "arrow"),
            data["estimate"], workers, bound, assumptions,
        )

    def check_schema(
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
                self._native_schema.check_schema(metadata, max_errors=cap, memory_budget=budget)
            )
        except MemoryError:
            raise
        except Exception as error:
            raise _translate_native_error(error) from error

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
            raise _translate_native_error(error) from error
        return _report_from_native(data)

    def validate_row(self, row: object, *, max_errors: int = 100, memory_budget: int = 64 * 1024**2, coerce: bool = False, summarize: bool = False) -> ValidationReport:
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

    def validate_rows(self, rows: object, *, max_errors: int = 100, memory_budget: int = 64 * 1024**2, max_rows: int | None = None, coerce: bool = False, summarize: bool = False) -> ValidationReport:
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

    def coerce_rows(self, rows: object, *, max_errors: int = 100, memory_budget: int = 64 * 1024**2, max_rows: int | None = None, summarize: bool = False) -> tuple[ValidationReport, list[dict[str, object]] | None]:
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


def _bound_items(annotation: object) -> tuple[object, bool, list[object]]:
    nullable = False
    metadata: list[object] = []
    while True:
        origin = get_origin(annotation)
        if origin is Annotated:
            args = get_args(annotation)
            annotation = args[0]
            metadata.extend(args[1:])
            continue
        if origin in (typing.Union, types.UnionType):
            args = get_args(annotation)
            non_null = tuple(arg for arg in args if arg is not type(None))
            if len(non_null) != 1 or len(args) != 2:
                raise SchemaError("only T | None / Optional[T] unions are supported in 0.1")
            annotation = non_null[0]
            nullable = True
            continue
        break
    for item in metadata:
        if isinstance(item, Nullable):
            nullable = True
        elif type(item) is not Column and not isinstance(
            item, (Gt, Ge, Lt, Le, Range, Min, Max, Eq, Ne, MultipleOf)
        ):
            raise SchemaError(f"unsupported field metadata: {type(item).__name__}")
    return annotation, nullable, metadata


def _int_endpoint(value: object, primitive: type[object], name: str) -> int:
    if type(value) is not int:
        raise SchemaError(f"{name} bounds require an exact Python int")
    if primitive in (UInt8, UInt16, UInt32, UInt64):
        minimum, maximum = 0, (1 << {UInt8: 8, UInt16: 16, UInt32: 32, UInt64: 64}[primitive]) - 1
    else:
        bits = {Int8: 8, Int16: 16, Int32: 32, Int64: 64}[primitive]
        minimum, maximum = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    if value < minimum or value > maximum:
        raise SchemaError(f"{name} bound is outside the {primitive.__name__} domain")
    return value


def _float_endpoint(value: object, name: str, primitive: type[object]) -> float:
    if type(value) is float:
        result = value
    elif type(value) is int:
        try:
            result = float(value)
        except OverflowError as error:
            raise SchemaError(f"{name} bound integer is outside the Float64 domain") from error
        if int(result) != value:
            raise SchemaError(f"{name} bound integer is not losslessly representable as Float64")
    else:
        raise SchemaError(f"{name} bounds require an exact Python int or float")
    if not math.isfinite(result):
        raise SchemaError(f"{name} bound must be finite")
    if primitive is Float32:
        try:
            narrowed = struct.unpack("!f", struct.pack("!f", result))[0]
        except OverflowError as error:
            raise SchemaError(f"{name} bound is outside the Float32 domain") from error
        if narrowed != result:
            raise SchemaError(f"{name} bound is not exactly representable as Float32")
    return result


def _compile_field(name: str, annotation: object) -> tuple[str, bool, tuple[str, bool] | None, tuple[str, bool] | None, tuple[tuple[str, str], ...]]:
    annotation, nullable, metadata = _bound_items(annotation)
    if annotation is float:
        primitive: type[object] = Float64
    elif annotation is int:
        primitive = Int64
    elif annotation is bool:
        primitive = Bool
    elif annotation in (UInt8, UInt16, UInt32, UInt64, Int8, Int16, Int32, Int64, Float32, Float64, Bool):
        primitive = annotation
    else:
        raise SchemaError(
            f"field {name!r} uses unsupported type {annotation!r}; phase 0.2 supports fixed-width integer, float, and Bool types"
        )

    lower: tuple[object, bool] | None = None
    upper: tuple[object, bool] | None = None
    compiled_rules: dict[str, object] = {}

    def add_lower(value: object, inclusive: bool) -> None:
        nonlocal lower
        if primitive is Bool:
            raise SchemaError(f"Bool field {name!r} does not support numeric comparison bounds")
        endpoint: object = _float_endpoint(value, name, primitive) if primitive in (Float32, Float64) else _int_endpoint(value, primitive, name)
        if lower is None or endpoint > lower[0] or (endpoint == lower[0] and not inclusive):
            lower = (endpoint, inclusive)

    def add_upper(value: object, inclusive: bool) -> None:
        nonlocal upper
        if primitive is Bool:
            raise SchemaError(f"Bool field {name!r} does not support numeric comparison bounds")
        endpoint: object = _float_endpoint(value, name, primitive) if primitive in (Float32, Float64) else _int_endpoint(value, primitive, name)
        if upper is None or endpoint < upper[0] or (endpoint == upper[0] and not inclusive):
            upper = (endpoint, inclusive)

    def add_rule(kind: str, value: object) -> None:
        if primitive is Bool:
            if kind == "multiple_of" or type(value) is not bool:
                raise SchemaError(f"Bool field {name!r} supports only exact Eq(bool) and Ne(bool)")
            endpoint: object = value
        elif primitive in (Float32, Float64):
            endpoint = _float_endpoint(value, name, primitive)
        else:
            endpoint = _int_endpoint(value, primitive, name)
        if kind == "multiple_of" and endpoint <= 0:
            raise SchemaError(f"MultipleOf for {name!r} must be strictly positive")
        previous = compiled_rules.get(kind)
        if previous is not None and (type(previous) is not type(endpoint) or previous != endpoint):
            raise SchemaError(f"field {name!r} has multiple distinct {kind} rules")
        compiled_rules[kind] = endpoint

    for rule in metadata:
        if isinstance(rule, Gt): add_lower(rule.value, False)
        elif isinstance(rule, Ge): add_lower(rule.value, True)
        elif isinstance(rule, Lt): add_upper(rule.value, False)
        elif isinstance(rule, Le): add_upper(rule.value, True)
        elif isinstance(rule, Range):
            add_lower(rule.lower, True)
            add_upper(rule.upper, True)
        elif isinstance(rule, Min): add_lower(rule.value, True)
        elif isinstance(rule, Max): add_upper(rule.value, True)
        elif isinstance(rule, Eq): add_rule("eq", rule.value)
        elif isinstance(rule, Ne): add_rule("ne", rule.value)
        elif isinstance(rule, MultipleOf): add_rule("multiple_of", rule.value)

    if primitive is Bool and (lower is not None or upper is not None):
        raise SchemaError(f"Bool field {name!r} does not support numeric comparison bounds")
    if "eq" in compiled_rules and "ne" in compiled_rules and compiled_rules["eq"] == compiled_rules["ne"]:
        raise SchemaError(f"Eq and Ne conflict for field {name!r}")
    if "eq" in compiled_rules:
        equal = compiled_rules["eq"]
        if lower is not None and (equal < lower[0] or (equal == lower[0] and not lower[1])):
            raise SchemaError(f"Eq for field {name!r} conflicts with its lower bound")
        if upper is not None and (equal > upper[0] or (equal == upper[0] and not upper[1])):
            raise SchemaError(f"Eq for field {name!r} conflicts with its upper bound")
        if "multiple_of" in compiled_rules:
            divisor = compiled_rules["multiple_of"]
            if primitive in (Float32, Float64):
                numerator, denominator = float(equal).as_integer_ratio()
                divisor_numerator, divisor_denominator = float(divisor).as_integer_ratio()
                divisible = (numerator * divisor_denominator) % (denominator * divisor_numerator) == 0
            else:
                divisible = equal % divisor == 0
            if not divisible:
                raise SchemaError(f"Eq for field {name!r} conflicts with MultipleOf")
    if "ne" in compiled_rules and lower is not None and upper is not None and lower == upper and compiled_rules["ne"] == lower[0]:
        raise SchemaError(f"bounds and Ne admit no value for field {name!r}")
    if "multiple_of" in compiled_rules and lower is not None and upper is not None and lower == upper:
        only = lower[0]
        divisor = compiled_rules["multiple_of"]
        if primitive in (Float32, Float64):
            numerator, denominator = float(only).as_integer_ratio()
            divisor_numerator, divisor_denominator = float(divisor).as_integer_ratio()
            divisible = (numerator * divisor_denominator) % (denominator * divisor_numerator) == 0
        else:
            divisible = only % divisor == 0
        if not divisible:
            raise SchemaError(f"bounds and MultipleOf admit no value for field {name!r}")
    encode = lambda item: None if item is None else (str(item[0]), item[1])
    encoded_rules = tuple(
        (kind, str(compiled_rules[kind]).lower() if type(compiled_rules[kind]) is bool else str(compiled_rules[kind]))
        for kind in ("eq", "ne", "multiple_of")
        if kind in compiled_rules
    )
    return primitive.__name__, nullable, encode(lower), encode(upper), encoded_rules


class ValidationModel:
    """Base for ordered declarative schemas. Instances are not data models."""

    def __init__(self, *_: object, **__: object) -> None:
        raise TypeError("ValidationModel classes declare schemas and cannot be instantiated")

    @classmethod
    def compile(cls) -> CompiledSchema:
        key = _ModelRef(cls)
        cached = _SCHEMA_CACHE.get(key)
        if cached is not None:
            return cached
        with _SCHEMA_CACHE_LOCK:
            cached = _SCHEMA_CACHE.get(key)
            if cached is not None:
                return cached
            return cls._compile_uncached()

    @classmethod
    def _compile_uncached(cls) -> CompiledSchema:
        if cls is ValidationModel:
            raise SchemaError("ValidationModel itself has no fields")
        if cls.__bases__ != (ValidationModel,):
            raise SchemaError("phase 0.1 permits direct ValidationModel subclasses only")
        # Python 3.14 stores annotations lazily (PEP 649), so they may not
        # appear as a literal entry in cls.__dict__.  inspect.get_annotations
        # reads both the eager and deferred representations without inheriting
        # annotations from a base class.
        try:
            declared = inspect.get_annotations(cls, eval_str=False)
        except (NameError, TypeError, SyntaxError) as error:
            raise SchemaError(f"could not inspect schema annotations: {error}") from error
        if not declared:
            raise SchemaError("a ValidationModel must declare at least one field")
        try:
            resolved = get_type_hints(cls, include_extras=True)
        except (NameError, TypeError, SyntaxError) as error:
            raise SchemaError(f"could not resolve schema annotations: {error}") from error
        fields = []
        declared_names = []
        for name in declared:
            annotation = resolved.get(name)
            if annotation is None:
                raise SchemaError(f"could not resolve annotation for field {name!r}")
            if get_origin(annotation) is ClassVar:
                continue
            if name in cls.__dict__:
                raise SchemaError(f"defaults are not supported for validation field {name!r}")
            _base, _nullable, metadata = _bound_items(annotation)
            mapped = [item.name for item in metadata if type(item) is Column] or [name]
            for mapped_name in mapped:
                if type(mapped_name) is not str or not mapped_name:
                    raise SchemaError(f"Column mapping for {name!r} must be a nonempty exact str")
                try:
                    mapped_name.encode("utf-8")
                except UnicodeEncodeError as error:
                    raise SchemaError(f"Column mapping for {name!r} must be valid UTF-8") from error
            external = mapped[0]
            if any(item != external for item in mapped[1:]):
                raise SchemaError(f"field {name!r} has conflicting Column mappings")
            fields.append((external, *_compile_field(name, annotation)))
            declared_names.append(name)
        if not fields:
            raise SchemaError("a ValidationModel must declare at least one supported field")
        try:
            native = _native.NativeSchema(fields)
        except MemoryError:
            raise
        except Exception as error:
            raise SchemaError(str(error)) from error
        external_names = [item[0] for item in fields]
        if len(set(external_names)) != len(external_names):
            raise SchemaError("Column mappings must be unique within a model")
        compiled = CompiledSchema(native, tuple(declared_names), cls.__name__)
        _SCHEMA_CACHE[_ModelRef(cls, _discard_schema)] = compiled
        return compiled

    @classmethod
    def clear_schema_cache(cls) -> None:
        """Forget this model's compiled snapshot; existing snapshots remain usable."""
        with _SCHEMA_CACHE_LOCK:
            _SCHEMA_CACHE.pop(_ModelRef(cls), None)


class _ModelRef(weakref.ref):
    """A cache key that never calls the model's metaclass comparison methods."""

    __slots__ = ("_identity",)

    def __new__(cls, model: type[ValidationModel], on_collect=None):
        ref = super().__new__(cls, model, on_collect)
        ref._identity = id(model)
        return ref

    def __hash__(self) -> int:
        return self._identity

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, _ModelRef):
            return NotImplemented
        if self is other:
            return True
        model = self()
        # A collected reference only compares equal to itself. Its callback
        # cannot evict a newer key even if Python reuses the model's address.
        return model is not None and model is other()


_SCHEMA_CACHE_LOCK = threading.RLock()
_SCHEMA_CACHE: dict[_ModelRef, CompiledSchema] = {}


def _discard_schema(key: _ModelRef) -> None:
    _SCHEMA_CACHE.pop(key, None)


__all__ = [
    "CompiledSchema", "ValidationModel", "UInt8", "UInt16", "UInt32", "UInt64", "Int8", "Int16", "Int32", "Int64", "Float32", "Float64", "Bool", "Gt", "Ge",
    "Lt", "Le", "Range", "Min", "Max", "Eq", "Ne", "MultipleOf", "Nullable", "Column", "PositiveFloat",
    "NegativeFloat", "NonNegativeFloat", "NonPositiveFloat", "PositiveInt", "NonNegativeInt",
    "NegativeInt", "NonPositiveInt", "ValidationReport",
    "ValidationIssue", "FailureCount", "SchemaReport", "SchemaIssue", "WorkspaceEstimate", "LicaniusError",
    "SchemaError", "InvalidOptionError", "UnsupportedInputError", "SchemaMismatchError",
    "MemoryBudgetError", "CountOverflowError", "ProducerError", "ValidationError", "LimitExceededError",
]
