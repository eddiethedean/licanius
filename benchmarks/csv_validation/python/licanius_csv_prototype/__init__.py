"""Streaming CSV validation and normalization for flat Licanius models."""

import csv
import sys
from io import RawIOBase
from os import PathLike

from licanius import (
    DEFAULT_MAX_OUTPUT_BYTES,
    CompiledSchema,
    InvalidOptionError,
    LimitExceededError,
    MemoryBudgetError,
    UnsupportedInputError,
    ValidationModel,
    ValidationOperation,
    ValidationOptions,
    ValidationReport,
)
from licanius_api._execution import Translator, prepare_validation_report
from licanius_api._output import (
    DICT_BASE,
    DICT_FIELD,
    LIST_BASE,
    LIST_ITEM,
    SMALL_SCALAR,
    TEXT_BASE,
)
from licanius_api._routes import DEFAULT_NORMALIZE_ROWS

from . import _native

DEFAULT_MAX_RECORD_BYTES = 65_536
DEFAULT_CHUNK_BYTES = 65_536
CsvDocumentError = _native.CsvDocumentError


class FilteredCsv(RawIOBase):
    """A forward-only binary CSV stream containing the source's valid records."""

    def __init__(self, reader, translate, max_record_bytes: int):
        super().__init__()
        self._reader = reader
        self._translate = translate
        self._max_record_bytes = max_record_bytes

    def readable(self) -> bool:
        if self.closed:
            raise ValueError("I/O operation on closed file")
        return True

    def readinto(self, buffer) -> int:
        self.readable()
        with memoryview(buffer).cast("B") as view:
            if view.readonly:
                raise TypeError("readinto() requires a writable buffer")
            try:
                data = _csv_call(self._max_record_bytes, self._reader.read, len(view))
            except BaseException:
                self.close()
                raise
            view[: len(data)] = data
            return len(data)

    @property
    def report(self) -> ValidationReport | None:
        """Validation report for the original CSV, available after EOF."""
        completed = self._reader.completed
        return None if completed is None else self._translate(completed[0])

    @property
    def rows_skipped(self) -> int | None:
        """Number of rejected data rows, available after EOF."""
        completed = self._reader.completed
        return None if completed is None else completed[1]

    def close(self) -> None:
        if not self.closed:
            self._reader.close()
            super().close()


class CsvValidator:
    """Prepare one flat model for repeated CSV scans."""

    def __init__(
        self,
        model: type[ValidationModel] | CompiledSchema,
        *,
        coerce: bool = False,
        options: ValidationOptions | None = None,
        max_record_bytes: int = DEFAULT_MAX_RECORD_BYTES,
    ):
        if type(coerce) is not bool:
            raise InvalidOptionError("coerce must be an exact bool")
        if (
            type(max_record_bytes) is not int
            or not 1 <= max_record_bytes <= 16 * 1024**2
        ):
            raise InvalidOptionError(
                "max_record_bytes must be an exact int between 1 and 16 MiB"
            )
        if options is None:
            options = ValidationOptions()
        elif type(options) is not ValidationOptions:
            raise InvalidOptionError("options must be a ValidationOptions instance")
        if type(model) is CompiledSchema:
            schema = model
        elif isinstance(model, type) and issubclass(model, ValidationModel):
            schema = model.compile()
        else:
            raise UnsupportedInputError(
                "expected a Licanius ValidationModel or CompiledSchema"
            )

        binding = schema._binding
        if not binding.simple or schema._family not in (None, "records"):
            raise UnsupportedInputError(
                "CSV prototype requires a plain flat records model"
            )
        description = schema._wire("direct").description
        if (
            description.nested_tree is not None
            or description.predicates
            or description.dataset_rules
            or description.rejected_names
            or any(description.exact_rules)
            or any(description.storage)
        ):
            raise UnsupportedInputError("CSV prototype supports only flat scalar rules")
        rules = [dict(rule) if rule else None for rule in description.scalar_rules]
        native = _native.Plan(description.fields, rules if any(rules) else None)
        required = native.required_bytes(
            max_record_bytes, options.max_errors, options.summarize
        )
        if required > options.max_workspace_bytes:
            raise MemoryBudgetError(required, options.max_workspace_bytes)

        self._native = native
        self._coerce = coerce
        self._options = options
        self._max_record_bytes = max_record_bytes
        translator = Translator(binding, "direct", schema)
        self._report = prepare_validation_report(
            translator,
            options.max_errors,
            1,
            options.max_workspace_bytes,
            summarize=options.summarize,
        )
        self._normalized_report = prepare_validation_report(
            translator,
            options.max_errors,
            1,
            options.max_workspace_bytes,
            summarize=options.summarize,
            operation=ValidationOperation.NORMALIZE,
        )
        self._row_base = (
            LIST_ITEM
            + DICT_BASE
            + sum(DICT_FIELD + len(name.encode("utf-8")) for name in schema.fields)
        )

    def validate(self, source: bytes) -> ValidationReport:
        """Parse a CSV document and return Licanius's immutable ValidationReport."""
        if type(source) is not bytes:
            raise UnsupportedInputError("CSV source must be exact bytes")
        return self._report(self._scan(self._native.validate, source))

    def validate_file(
        self, path: str | PathLike[str], *, chunk_bytes: int = DEFAULT_CHUNK_BYTES
    ) -> ValidationReport:
        """Open a CSV file and validate it with bounded sequential reads."""
        _check_chunk_bytes(chunk_bytes)
        return self._report(self._scan(self._native.validate_file, path, chunk_bytes))

    def open_valid_csv(
        self, path: str | PathLike[str], *, chunk_bytes: int = DEFAULT_CHUNK_BYTES
    ) -> FilteredCsv:
        """Open a binary file-like stream that skips invalid data records."""
        _check_chunk_bytes(chunk_bytes)
        reader = self._scan(self._native.open_valid_csv, path, chunk_bytes)
        return FilteredCsv(reader, self._report, self._max_record_bytes)

    def normalize_file(
        self,
        path: str | PathLike[str],
        *,
        chunk_bytes: int = DEFAULT_CHUNK_BYTES,
        max_rows: int = DEFAULT_NORMALIZE_ROWS,
        max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
    ) -> tuple[ValidationReport, list[dict[str, object]] | None]:
        """Stream a CSV file and return schema-ordered, independently owned rows on success."""
        _check_chunk_bytes(chunk_bytes)
        for name, value in (
            ("max_rows", max_rows),
            ("max_output_bytes", max_output_bytes),
        ):
            if type(value) is not int or not 0 <= value <= sys.maxsize:
                raise InvalidOptionError(
                    f"{name} must be an exact int between 0 and {sys.maxsize}"
                )
        limits = {
            "max_rows": max_rows,
            "max_output_bytes": max_output_bytes,
            "list_base": LIST_BASE,
            "row_base": self._row_base,
            "small_scalar": SMALL_SCALAR,
            "text_base": TEXT_BASE,
        }
        wire, rows = self._scan(self._native.normalize_file, path, chunk_bytes, limits)
        return self._normalized_report(wire), rows

    def _scan(self, scan, source, *input_options):
        opts = self._options
        return _csv_call(
            self._max_record_bytes,
            scan,
            source,
            self._coerce,
            opts.max_errors,
            opts.summarize,
            self._max_record_bytes,
            opts.max_workspace_bytes,
            csv.field_size_limit(),
            *input_options,
        )


def _csv_call(max_record_bytes, operation, *args):
    try:
        return operation(*args)
    except _native.RecordLimit as error:
        raise LimitExceededError("max_record_bytes", max_record_bytes) from error
    except _native.WorkspaceLimit as error:
        raise MemoryBudgetError(*error.args) from error
    except _native.OutputLimit as error:
        raise LimitExceededError("max_output_bytes", error.args[0]) from error
    except _native.RowLimit as error:
        raise LimitExceededError("max_rows", error.args[0]) from error


def _check_chunk_bytes(chunk_bytes: int) -> None:
    if type(chunk_bytes) is not int or not 1 <= chunk_bytes <= 16 * 1024**2:
        raise InvalidOptionError(
            "chunk_bytes must be an exact int between 1 and 16 MiB"
        )
