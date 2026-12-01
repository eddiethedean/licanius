"""Strict, bounded validation of compatible CPU Arrow record batches."""

from __future__ import annotations

import inspect
import math
import re
import struct
import sys
import types
import typing
import weakref
from dataclasses import dataclass, fields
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


class UnsupportedInputError(LicaniusError):
    """An input does not expose a supported CPU Arrow representation."""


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


class MemoryBudgetError(LicaniusError, MemoryError):
    """The planned native call workspace exceeds the explicit per-call budget."""

    def __init__(self, required_bytes: int | None, budget_bytes: int):
        self.required_bytes = required_bytes
        self.budget_bytes = budget_bytes
        detail = "unknown" if required_bytes is None else str(required_bytes)
        super().__init__(f"managed workspace requires {detail} bytes; budget is {budget_bytes} bytes")


class CountOverflowError(LicaniusError, OverflowError):
    """An exact row or validation error count exceeded its supported range."""


class ProducerError(LicaniusError):
    """An Arrow exporter or stream callback failed."""


class ValidationError(LicaniusError):
    """Raised by ValidationReport.raise_for_errors()."""

    def __init__(self, report: ValidationReport):
        self.report = report
        super().__init__(f"validation found {report.error_count} issue(s)")


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    row: int
    field_index: int | None
    field: str | None
    code: str


@dataclass(frozen=True, slots=True)
class ValidationReport:
    rows_examined: int
    error_count: int
    errors: tuple[ValidationIssue, ...]
    valid: bool
    truncated: bool
    managed_bytes: int
    capacities: tuple[tuple[str, int], ...]

    def raise_for_errors(self) -> None:
        if not self.valid:
            raise ValidationError(self)


@dataclass(frozen=True, slots=True)
class WorkspaceEstimate:
    required_bytes: int
    categories: tuple[tuple[str, int], ...]
    estimate: str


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


@dataclass(frozen=True, slots=True)
class Column:
    """Map a declared field to an existing external column name."""

    name: str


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


def _bounded_display(text: str, limit: int = 256) -> str:
    if len(text) <= limit:
        try:
            encoded = text.encode("utf-8")
        except UnicodeEncodeError:
            encoded = b""
        if encoded and len(encoded) <= limit:
            return text
    suffix = "…"
    byte_limit = max(0, limit - len(suffix.encode("utf-8")))
    parts: list[str] = []
    used = 0
    truncated = False
    replaced = False
    for character in text:
        try:
            display_character = character
            size = len(character.encode("utf-8"))
        except UnicodeEncodeError:
            display_character = "�"
            size = len(display_character.encode("utf-8"))
            replaced = True
        if used + size > byte_limit:
            truncated = True
            break
        parts.append(display_character)
        used += size
    if not truncated:
        return "".join(parts) if replaced else text
    return "".join(parts) + suffix


def _coerce_python_value(kind: str, value: object) -> object:
    if type(value) is float and kind.startswith(("UInt", "Int")) and math.isfinite(value) and value.is_integer():
        return int(value)
    if type(value) is int and kind.startswith("Float"):
        try:
            converted = float(value)
        except OverflowError:
            return value
        return converted if int(converted) == value else value
    if type(value) is int and kind == "Bool" and value in (0, 1):
        return value == 1
    if type(value) is not str:
        return value
    token = value.strip(" \t\n\r\v\f")
    if len(value) > 128 or not token or not token.isascii():
        return value
    try:
        if kind.startswith(("UInt", "Int")):
            if re.fullmatch(r"[+-]?[0-9]+", token) is None:
                return value
            return int(token, 10)
        if kind.startswith("Float"):
            if re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", token) is None:
                return value
            return float(token)
        if kind == "Bool":
            if token.lower() in ("true", "false"):
                return token.lower() == "true"
            if token in ("0", "1"):
                return token == "1"
    except (ValueError, OverflowError):
        return value
    return value


def _check_python_value(
    kind: str,
    value: object,
    nullable: bool,
    lower: object,
    upper: object,
    rules: tuple[tuple[str, str], ...],
    coerce: bool,
    *,
    original: object | None = None,
    already_coerced: bool = False,
) -> str | None:
    if value is None:
        return None if nullable else "null_not_allowed"
    if original is None:
        original = value
    if coerce and not already_coerced:
        value = _coerce_python_value(kind, value)
    if kind == "Bool":
        if coerce and type(value) is int:
            if value not in (0, 1):
                return "out_of_range"
        if type(value) is not bool:
            return "invalid_token" if coerce and type(original) is str else "type_mismatch"
        for rule, encoded in rules:
            expected = encoded == "true"
            if rule == "eq" and value is not expected:
                return "not_equal"
            if rule == "ne" and value is expected:
                return "forbidden_value"
        return None
    if kind.startswith(("UInt", "Int")):
        if type(value) is float and coerce:
            if not math.isfinite(value):
                return "non_finite"
            if not value.is_integer():
                return "precision_loss"
            value = int(value)
        if type(value) is not int:
            return "invalid_token" if coerce and type(original) is str else "type_mismatch"
        bits = int(kind[4:] if kind.startswith("UInt") else kind[3:])
        lo, hi = (0, (1 << bits) - 1) if kind.startswith("UInt") else (-(1 << (bits - 1)), (1 << (bits - 1)) - 1)
        if not lo <= value <= hi:
            return "out_of_range"
        actual: int | float = value
    else:
        if type(value) is int and coerce:
            if not -(1 << 63) <= value <= (1 << 64) - 1:
                return "out_of_range"
            try:
                converted = float(value)
            except OverflowError:
                return "out_of_range"
            if int(converted) != value:
                return "precision_loss"
            value = converted
        if type(value) is not float:
            return "invalid_token" if coerce and type(original) is str else "type_mismatch"
        if not math.isfinite(value):
            return "non_finite"
        if kind == "Float32":
            try:
                as_f32 = struct.unpack("!f", struct.pack("!f", value))[0]
            except OverflowError:
                return "out_of_range"
            if as_f32 != value or (value == 0.0 and math.copysign(1.0, as_f32) != math.copysign(1.0, value)):
                if coerce and type(original) is str and as_f32 == 0.0:
                    value = as_f32
                else:
                    return "precision_loss"
            else:
                value = as_f32
        actual = value
    for bound, is_lower, inclusive in ((lower, True, None), (upper, False, None)):
        if bound is None:
            continue
        endpoint, inclusive = bound
        try:
            endpoint_value = float(endpoint) if kind.startswith("Float") else int(endpoint)
        except ValueError:
            continue
        if (actual < endpoint_value or (actual == endpoint_value and not inclusive)) if is_lower else (actual > endpoint_value or (actual == endpoint_value and not inclusive)):
            return "lower_bound" if is_lower else "upper_bound"
    for rule, encoded in rules:
        expected: int | float = float(encoded) if kind.startswith("Float") else int(encoded)
        if rule == "eq" and actual != expected:
            return "not_equal"
        if rule == "ne" and actual == expected:
            return "forbidden_value"
        if rule == "multiple_of":
            if kind.startswith("Float"):
                numerator, denominator = actual.as_integer_ratio()
                divisor_numerator, divisor_denominator = expected.as_integer_ratio()
                if (numerator * divisor_denominator) % (denominator * divisor_numerator):
                    return "not_multiple_of"
            elif actual % expected:
                return "not_multiple_of"
    return None


def _report_from_native(data: dict[str, typing.Any]) -> ValidationReport:
    return ValidationReport(
        rows_examined=data["rows_examined"],
        error_count=data["error_count"],
        errors=tuple(ValidationIssue(**item) for item in data["errors"]),
        valid=data["valid"],
        truncated=data["truncated"],
        managed_bytes=data["managed_bytes"],
        capacities=(
            ("report", data["report_bytes"]),
            ("primitive_field_views", data["field_view_bytes"]),
            ("sample_records", data["sample_bytes"]),
            ("schema_compatibility", data["schema_bytes"]),
        ),
    )


def _schema_report_from_native(data: dict[str, typing.Any]) -> SchemaReport:
    return SchemaReport(
        issue_count=data["issue_count"],
        issues=tuple(SchemaIssue(**item) for item in data["issues"]),
        valid=data["valid"],
        truncated=data["truncated"],
        managed_bytes=data["managed_bytes"],
        capacities=(
            ("schema_report", data["report_bytes"]),
            ("schema_issue_samples", data["sample_bytes"]),
        ),
    )


def _translate_native_error(error: BaseException) -> LicaniusError:
    if isinstance(error, _native.NativeLimitExceededError):
        match = re.search(r"max_batches exceeded \((\d+)\)", str(error))
        return LimitExceededError("max_batches", int(match.group(1)) if match else 0)
    if isinstance(error, _native.NativeMemoryBudgetError):
        return MemoryBudgetError(
            getattr(error, "required_bytes", None),
            getattr(error, "budget_bytes", 0),
        )
    if isinstance(error, _native.NativeUnsupportedInputError):
        return UnsupportedInputError(str(error))
    if isinstance(error, _native.NativeSchemaMismatchError):
        report_data = getattr(error, "report", None)
        if report_data is not None:
            return SchemaMismatchError(_schema_report_from_native(report_data))
        return UnsupportedInputError(str(error))
    if isinstance(error, _native.NativeProducerError):
        return ProducerError(str(error))
    if isinstance(error, _native.NativeCountOverflowError):
        return CountOverflowError(str(error))
    if isinstance(error, _native.NativeInvalidOptionError):
        return InvalidOptionError(str(error))
    return ProducerError(str(error))


class CompiledSchema:
    """Immutable compiled schema. Construct instances with ``Model.compile()``."""

    __slots__ = ("_native_schema", "fields", "model_name")

    def __init__(self, native_schema: _native.NativeSchema, fields: tuple[str, ...], model_name: str):
        object.__setattr__(self, "_native_schema", native_schema)
        object.__setattr__(self, "fields", fields)
        object.__setattr__(self, "model_name", model_name)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("CompiledSchema instances are immutable")

    def estimate_workspace(self, *, max_errors: int = 100) -> WorkspaceEstimate:
        cap = _option_int("max_errors", max_errors)
        try:
            data = self._native_schema.estimate_workspace(cap)
        except BaseException as error:
            raise _translate_native_error(error) from error
        categories = (
            ("report", data["report_bytes"]),
            ("primitive_field_views", data["field_view_bytes"]),
            ("sample_records", data["sample_bytes"]),
            ("schema_compatibility", data["schema_bytes"]),
        )
        return WorkspaceEstimate(data["required_bytes"], categories, data["estimate"])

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
        except BaseException as error:
            raise _translate_native_error(error) from error

    def validate_many(
        self,
        source: object,
        *,
        max_errors: int = 100,
        memory_budget: int = 64 * 1024**2,
        max_batches: int | None = None,
    ) -> ValidationReport:
        cap = _option_int("max_errors", max_errors)
        budget = _option_int("memory_budget", memory_budget)
        if max_batches is not None:
            max_batches = _option_int("max_batches", max_batches)
        try:
            data = self._native_schema.validate_many(
                source, max_errors=cap, memory_budget=budget, max_batches=max_batches
            )
        except BaseException as error:
            raise _translate_native_error(error) from error
        return _report_from_native(data)

    def validate_row(self, row: object, *, max_errors: int = 100, memory_budget: int = 64 * 1024**2, coerce: bool = False) -> ValidationReport:
        report = self.validate_rows([row], max_errors=max_errors, memory_budget=memory_budget, max_rows=1, coerce=coerce)
        return report

    def validate_rows(self, rows: object, *, max_errors: int = 100, memory_budget: int = 64 * 1024**2, max_rows: int | None = None, coerce: bool = False) -> ValidationReport:
        return self._validate_rows_impl(
            rows,
            max_errors=max_errors,
            memory_budget=memory_budget,
            max_rows=max_rows,
            coerce=coerce,
            build_output=False,
        )[0]

    def _validate_rows_impl(
        self,
        rows: object,
        *,
        max_errors: int,
        memory_budget: int,
        max_rows: int | None,
        coerce: bool,
        build_output: bool,
    ) -> tuple[ValidationReport, list[dict[str, object]] | None]:
        cap = _option_int("max_errors", max_errors)
        budget = _option_int("memory_budget", memory_budget)
        if max_rows is not None:
            max_rows = _option_int("max_rows", max_rows)
        if type(coerce) is not bool:
            raise InvalidOptionError("coerce must be an exact bool")
        fields = self._native_schema.field_descriptors()
        required = 256 + len(fields) * 64 + cap * 48
        if required > budget:
            raise MemoryBudgetError(required, budget)
        if type(rows) in (str, bytes, dict):
            raise UnsupportedInputError("rows must be an iterable of exact dictionaries")
        if build_output and type(rows) is not list:
            raise UnsupportedInputError("coerce_rows requires an exact list of dictionaries")
        if type(rows) is list and max_rows is not None and len(rows) > max_rows:
            raise LimitExceededError("max_rows", max_rows)
        try:
            iterator = iter(rows)
        except TypeError as error:
            raise UnsupportedInputError("rows must be iterable") from error
        samples: list[ValidationIssue] = []
        error_count = 0
        examined = 0
        external_index = {descriptor[0]: index for index, descriptor in enumerate(fields)}
        output_active = build_output
        normalized: list[dict[str, object]] | None = None

        def emit(row_number: int, index: int | None, name: str | None, code: str) -> None:
            nonlocal error_count
            error_count += 1
            if error_count > (1 << 64) - 1:
                raise CountOverflowError("validation error count overflow")
            if len(samples) < cap:
                samples.append(ValidationIssue(row_number, index, _bounded_display(name) if name is not None else None, code))

        while max_rows is None or examined < max_rows:
            try:
                row = next(iterator)
            except StopIteration:
                break
            except Exception as error:
                raise ProducerError("row producer failed") from error
            if type(row) is not dict:
                emit(examined, None, None, "invalid_row")
                row_invalid = True
                output_active = False
                normalized = None
            else:
                missing = object()
                present: list[object] = [missing] * len(fields)
                for key, value in row.items():
                    if type(key) is str:
                        field_index = external_index.get(key)
                        if field_index is not None:
                            present[field_index] = value
                row_invalid = False
                changed_values: list[object] | None = [None] * len(fields) if output_active else None
                changed = False
                for index, descriptor in enumerate(fields):
                    name, kind, nullable, lower, upper, rules = descriptor
                    value = present[index]
                    if value is missing:
                        emit(examined, index, name, "missing_field")
                        row_invalid = True
                        continue
                    candidate = _coerce_python_value(kind, value) if output_active and coerce else value
                    code = _check_python_value(
                        kind,
                        candidate,
                        nullable,
                        lower,
                        upper,
                        rules,
                        coerce,
                        original=value,
                        already_coerced=output_active and coerce,
                    )
                    if code:
                        emit(examined, index, name, code)
                        row_invalid = True
                    elif changed_values is not None:
                        changed_values[index] = candidate
                        changed |= type(candidate) is not type(value) or (candidate is not value and candidate != value)
                for key in row:
                    if type(key) is not str:
                        emit(examined, None, None, "invalid_key")
                        row_invalid = True
                    elif key not in external_index:
                        emit(examined, None, key, "extra_field")
                        row_invalid = True
                key = None
                if row_invalid:
                    output_active = False
                    normalized = None
                elif output_active and changed:
                    if normalized is None:
                        normalized = rows.copy()
                    copied = dict(row)
                    for index, candidate in enumerate(changed_values or ()):
                        name = fields[index][0]
                        original_value = present[index]
                        if type(candidate) is not type(original_value) or (candidate is not original_value and candidate != original_value):
                            copied[name] = candidate
                    normalized[examined] = copied
                    del copied
                del present
                if changed_values is not None:
                    del changed_values
                value = None
                candidate = None
            examined += 1
            del row
        if max_rows is not None and examined == max_rows and type(rows) is not list:
            try:
                next(iterator)
            except StopIteration:
                pass
            except Exception as error:
                raise ProducerError("row producer failed while checking max_rows") from error
            else:
                raise LimitExceededError("max_rows", max_rows)
        report = ValidationReport(examined, error_count, tuple(samples), error_count == 0, error_count > len(samples), required, (("row_report", 256), ("schema_slots", len(fields) * 64), ("sample_records", cap * 48)))
        if not build_output or not report.valid:
            return report, None
        return report, rows if normalized is None else normalized

    def coerce_rows(self, rows: object, *, max_errors: int = 100, memory_budget: int = 64 * 1024**2, max_rows: int | None = None) -> tuple[ValidationReport, list[dict[str, object]] | None]:
        if type(rows) is not list:
            raise UnsupportedInputError("coerce_rows requires an exact list of dictionaries")
        return self._validate_rows_impl(
            rows,
            max_errors=max_errors,
            memory_budget=memory_budget,
            max_rows=max_rows,
            coerce=True,
            build_output=True,
        )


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
        elif not isinstance(item, (Gt, Ge, Lt, Le, Range, Min, Max, Eq, Ne, MultipleOf, Column)):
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


def _float_endpoint(value: object, name: str) -> float:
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
        endpoint: object = _float_endpoint(value, name) if primitive in (Float32, Float64) else _int_endpoint(value, primitive, name)
        if lower is None or endpoint > lower[0] or (endpoint == lower[0] and not inclusive):
            lower = (endpoint, inclusive)

    def add_upper(value: object, inclusive: bool) -> None:
        nonlocal upper
        endpoint: object = _float_endpoint(value, name) if primitive in (Float32, Float64) else _int_endpoint(value, primitive, name)
        if upper is None or endpoint < upper[0] or (endpoint == upper[0] and not inclusive):
            upper = (endpoint, inclusive)

    def add_rule(kind: str, value: object) -> None:
        if primitive is Bool:
            if kind == "multiple_of" or type(value) is not bool:
                raise SchemaError(f"Bool field {name!r} supports only exact Eq(bool) and Ne(bool)")
            endpoint: object = value
        elif primitive in (Float32, Float64):
            endpoint = _float_endpoint(value, name)
            if primitive is Float32:
                try:
                    narrowed = struct.unpack("!f", struct.pack("!f", endpoint))[0]
                except OverflowError as error:
                    raise SchemaError(f"{kind} value is outside the Float32 domain for {name!r}") from error
                if narrowed != endpoint or (endpoint == 0.0 and math.copysign(1.0, narrowed) != math.copysign(1.0, endpoint)):
                    raise SchemaError(f"{kind} value is not exactly representable as Float32 for {name!r}")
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
        cached = _SCHEMA_CACHE.get(cls)
        if cached is not None:
            return cached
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
            mapped = [item.name for item in metadata if isinstance(item, Column)]
            if len(mapped) > 1 and any(item != mapped[0] for item in mapped[1:]):
                raise SchemaError(f"field {name!r} has conflicting Column mappings")
            external = mapped[0] if mapped else name
            if type(external) is not str or not external:
                raise SchemaError(f"Column mapping for {name!r} must be a nonempty exact str")
            try:
                external.encode("utf-8")
            except UnicodeEncodeError as error:
                raise SchemaError(f"Column mapping for {name!r} must be valid UTF-8") from error
            fields.append((external, *_compile_field(name, annotation)))
            declared_names.append(name)
        if not fields:
            raise SchemaError("a ValidationModel must declare at least one supported field")
        try:
            native = _native.NativeSchema(fields)
        except BaseException as error:
            raise SchemaError(str(error)) from error
        external_names = [item[0] for item in fields]
        if len(set(external_names)) != len(external_names):
            raise SchemaError("Column mappings must be unique within a model")
        compiled = CompiledSchema(native, tuple(declared_names), cls.__name__)
        _SCHEMA_CACHE[cls] = compiled
        return compiled

    @classmethod
    def clear_schema_cache(cls) -> None:
        """Forget this model's compiled snapshot; existing snapshots remain usable."""
        _SCHEMA_CACHE.pop(cls, None)


_SCHEMA_CACHE: weakref.WeakKeyDictionary[type[ValidationModel], CompiledSchema] = weakref.WeakKeyDictionary()


__all__ = [
    "CompiledSchema", "ValidationModel", "UInt8", "UInt16", "UInt32", "UInt64", "Int8", "Int16", "Int32", "Int64", "Float32", "Float64", "Bool", "Gt", "Ge",
    "Lt", "Le", "Range", "Min", "Max", "Eq", "Ne", "MultipleOf", "Nullable", "Column", "PositiveFloat",
    "NegativeFloat", "NonNegativeFloat", "NonPositiveFloat", "PositiveInt", "NonNegativeInt",
    "NegativeInt", "NonPositiveInt", "ValidationReport",
    "ValidationIssue", "SchemaReport", "SchemaIssue", "WorkspaceEstimate", "LicaniusError",
    "SchemaError", "InvalidOptionError", "UnsupportedInputError", "SchemaMismatchError",
    "MemoryBudgetError", "CountOverflowError", "ProducerError", "ValidationError", "LimitExceededError",
]
