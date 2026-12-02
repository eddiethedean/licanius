from __future__ import annotations

import sys

from . import _native, _schema_cache
from ._bridge import _capacities, _report_from_native, _schema_report_from_native, _translate_native_error
from ._compiler import compile_model
from ._results import InvalidOptionError, SchemaReport, UnsupportedInputError, ValidationReport, WorkspaceEstimate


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


class CompiledSchema:
    """Immutable compiled schema. Construct instances with ``Model.compile()``."""

    __module__ = "licanius"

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


class ValidationModel:
    """Base for ordered declarative schemas. Instances are not data models."""

    __module__ = "licanius"

    def __init__(self, *_: object, **__: object) -> None:
        raise TypeError("ValidationModel classes declare schemas and cannot be instantiated")

    @classmethod
    def compile(cls) -> CompiledSchema:
        return _schema_cache.get_or_compile(cls)

    @classmethod
    def _compile_uncached(cls) -> CompiledSchema:
        native, names = compile_model(cls, ValidationModel)
        return CompiledSchema(native, names, cls.__name__)

    @classmethod
    def clear_schema_cache(cls) -> None:
        """Forget this model's compiled snapshot; existing snapshots remain usable."""
        _schema_cache.clear(cls)
