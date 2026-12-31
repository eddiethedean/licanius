"""Shared reader-first API for Licanius: models, rules, reports and reader sessions.

Install ``licanius`` for the facade with the records adapter. This package is
pure Python and imports no native adapter until a reader prepares a request.
"""

from __future__ import annotations

from . import arrow as arrow, columns as columns, csv as csv, json as json, records as records
from ._contracts import RuntimeField, compile_schema, export_contract, load_contract
from ._contract_limits import ContractLimits
from ._dataset import GroupCount, GroupSum, Monotonic, SequenceStep
from ._errors import (
    CsvDocumentError, ColumnLengthError,
    AdapterProtocolError, CountOverflowError, InvalidOptionError, JsonDocumentError,
    LicaniusError, LimitExceededError, MemoryBudgetError, ProducerError, ReaderExhaustedError,
    ReaderStateError, SchemaError, UnsupportedInputError,
)
from ._exact import (
    Coefficient, Date32, Date64, DayTimeInterval, MonthDayNanoInterval, Ticks,
    YearMonthInterval,
)
from ._field import Alias, Field, Nullable, Projection, exclude
from ._generated import (
    DiagnosticCode, DiagnosticScope, ValidationOperation, ValidationStage, ValidationStatus,
)
from ._predicates import AllOf, AnyOf, Compare, FieldRef, ItemPredicate, Not, RowPredicate
from ._readers import BaseReader
from ._reports import (
    DEFAULT_MAX_OUTPUT_BYTES, SchemaMismatchError, UnsupportedOperationError, ValidationError, ExecutionStats, FailureCount, SupportResult, UnsupportedReason,
    ValidationIssue, ValidationOptions, ValidationReport, WorkspaceEstimate, WorkspaceUsage,
)
from ._schema import CompiledSchema, ValidationModel
from ._settings import BaseSettings, settings_check
from ._types import (
    Binary, Bool, Component, Contains, Decimal, Duration, Email, EndsWith, Eq, ExactByteLength, ExactLength,
    Float32, Float64, Ge, Gt, Int8, Int16, Int32, Int64, Le, List, Lt, Max, MaxByteLength,
    MaxLength, Min, MinByteLength, MinLength, MultipleOf, Ne, NegativeFloat, NegativeInt,
    NonEmptyStr, NonNegativeFloat, NonNegativeInt, NonPositiveFloat, NonPositiveInt, NotBlank,
    OneOf, Pattern, PositiveFloat, PositiveInt, Range, StartsWith, String, Struct, Time32,
    Time64, Timestamp, UInt8, UInt16, UInt32, UInt64, Url, Utf8, Uuid, extend,
)

__version__ = "0.20.0"

__all__ = [
    "CsvDocumentError", "csv", "ColumnLengthError", "columns",
    "ContractLimits", "RuntimeField", "compile_schema", "export_contract", "load_contract",
    "DEFAULT_MAX_OUTPUT_BYTES", "AdapterProtocolError", "Alias", "AllOf", "AnyOf",
    "BaseReader", "BaseSettings", "Binary", "Bool", "Coefficient", "Compare",
    "CompiledSchema", "Component", "Contains", "CountOverflowError", "Date32", "Date64",
    "DayTimeInterval", "Decimal", "DiagnosticCode", "DiagnosticScope", "Duration", "Email",
    "EndsWith", "Eq", "ExactByteLength", "ExactLength", "ExecutionStats", "FailureCount", "Field",
    "FieldRef", "Float32", "Float64", "Ge", "GroupCount", "GroupSum", "Gt", "Int8", "Int16",
    "Int32", "Int64", "InvalidOptionError", "ItemPredicate", "JsonDocumentError",
    "Le", "LicaniusError", "LimitExceededError", "List", "Lt", "Max",
    "MaxByteLength", "MaxLength", "MemoryBudgetError", "Min", "MinByteLength", "MinLength",
    "Monotonic", "MonthDayNanoInterval", "MultipleOf", "Ne", "NegativeFloat", "NegativeInt",
    "NonEmptyStr", "NonNegativeFloat", "NonNegativeInt", "NonPositiveFloat", "NonPositiveInt",
    "Not", "NotBlank", "Nullable", "OneOf", "Pattern", "PositiveFloat", "PositiveInt",
    "ProducerError", "Projection", "Range", "ReaderExhaustedError", "ReaderStateError",
    "RowPredicate", "SchemaError", "SchemaMismatchError", "SequenceStep",
    "StartsWith", "String", "Struct", "SupportResult", "Ticks", "Time32", "Time64", "Timestamp",
    "UInt8", "UInt16", "UInt32", "UInt64", "UnsupportedInputError", "UnsupportedOperationError",
    "UnsupportedReason", "Url", "Utf8", "Uuid", "ValidationError", "ValidationIssue",
    "ValidationModel", "ValidationOperation", "ValidationOptions", "ValidationReport",
    "ValidationStage", "ValidationStatus", "WorkspaceEstimate", "WorkspaceUsage", "YearMonthInterval",
    "arrow", "exclude", "extend", "json", "records", "settings_check",
]
