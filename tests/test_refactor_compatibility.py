from dataclasses import asdict
from inspect import Parameter, getsource, isfunction, signature
import pickle

import pytest

import licanius


# Captured from the pre-tag 0.3.0 baseline wheel documented in docs/REFACTORING.md.
PHASE_03_EXPORTS = (
    "CompiledSchema", "ValidationModel",
    "UInt8", "UInt16", "UInt32", "UInt64", "Int8", "Int16", "Int32", "Int64",
    "Float32", "Float64", "Bool",
    "Gt", "Ge", "Lt", "Le", "Range", "Min", "Max", "Eq", "Ne", "MultipleOf", "Nullable", "Column",
    "PositiveFloat", "NegativeFloat", "NonNegativeFloat", "NonPositiveFloat",
    "PositiveInt", "NonNegativeInt", "NegativeInt", "NonPositiveInt",
    "ValidationReport", "ValidationIssue", "FailureCount", "SchemaReport", "SchemaIssue",
    "WorkspaceEstimate", "LicaniusError", "SchemaError", "InvalidOptionError",
    "UnsupportedInputError", "SchemaMismatchError", "MemoryBudgetError", "CountOverflowError",
    "ProducerError", "ValidationError", "LimitExceededError",
)
PHASE_03_METHODS = {
    "CompiledSchema": ("estimate_workspace", "check_schema", "validate_many", "validate_row",
                       "validate_rows", "coerce_rows"),
    "ValidationReport": ("raise_for_errors",),
}


class Model(licanius.ValidationModel):
    x: licanius.UInt8


def test_public_types_support_source_lookup_and_original_pickle_names():
    exports = (
        *PHASE_03_EXPORTS, "Dictionary", "RunEndEncoded", "Utf8", "LargeUtf8", "Binary", "LargeBinary",
        "MinLength", "MaxLength", "ExactLength", "MinByteLength", "MaxByteLength", "ExactByteLength",
        "StartsWith", "EndsWith", "Contains", "NonEmptyStr", "NotBlank", "Pattern", "OneOf",
        "Email", "Url", "Uuid", "JsonDocumentError",
    )
    assert sorted(licanius.__all__) == sorted(exports)
    for name in exports:
        value = getattr(licanius, name)
        if isinstance(value, type):
            assert value.__module__ == "licanius"
            assert value.__qualname__ == name
            assert f"class {name}" in getsource(value)
            assert pickle.loads(pickle.dumps(value)) is value


def test_unbound_public_methods_pickle_through_the_package():
    for owner_name, names in PHASE_03_METHODS.items():
        owner = getattr(licanius, owner_name)
        for name in names:
            method = getattr(owner, name)
            assert isfunction(method)
            assert method.__module__ == "licanius"
            assert pickle.loads(pickle.dumps(method)) is method


@pytest.mark.parametrize(
    ("saved", "method"),
    [
        (
            b"\x80\x04\x955\x00\x00\x00\x00\x00\x00\x00"
            b"\x8c\x10licanius._schema\x94\x8c\x1cCompiledSchema.validate_rows\x94\x93\x94.",
            licanius.CompiledSchema.validate_rows,
        ),
        (
            b"\x80\x04\x95;\x00\x00\x00\x00\x00\x00\x00"
            b"\x8c\x11licanius._results\x94\x8c!ValidationReport.raise_for_errors\x94\x93\x94.",
            licanius.ValidationReport.raise_for_errors,
        ),
    ],
)
def test_callables_saved_with_refactor_module_names_load(saved, method):
    assert pickle.loads(saved) is method


BASE_OPTIONS = (("max_errors", 100), ("memory_budget", 64 * 1024**2))
SUMMARY = ("summarize", False)


@pytest.mark.parametrize(
    ("method", "argument", "options"),
    [
        ("compile", None, ()),
        ("clear_schema_cache", None, ()),
        ("estimate_workspace", None, (("max_errors", 100), ("mode", "arrow"), ("workers", 1), SUMMARY)),
        ("check_schema", "metadata", BASE_OPTIONS),
        ("validate_many", "source", (*BASE_OPTIONS, ("max_batches", None), ("workers", 1), SUMMARY)),
        ("validate_row", "row", (*BASE_OPTIONS, ("coerce", False), SUMMARY)),
        ("validate_rows", "rows", (*BASE_OPTIONS, ("max_rows", None), ("coerce", False), SUMMARY)),
        ("coerce_rows", "rows", (*BASE_OPTIONS, ("max_rows", None), SUMMARY)),
    ],
)
def test_public_bound_method_signatures(method, argument, options):
    target = Model if method in {"compile", "clear_schema_cache"} else Model.compile()
    parameters = list(signature(getattr(target, method)).parameters.values())
    if argument is not None:
        positional = parameters.pop(0)
        assert (positional.name, positional.kind, positional.default) == (
            argument, Parameter.POSITIONAL_OR_KEYWORD, Parameter.empty,
        )
    assert [(item.name, item.default) for item in parameters] == list(options)
    assert all(item.kind == Parameter.KEYWORD_ONLY for item in parameters)


def test_row_report_fields_and_reservation_categories():
    schema = Model.compile()
    estimate = schema.estimate_workspace(mode="rows", max_errors=1, summarize=True)
    assert tuple(name for name, _ in estimate.categories) == (
        "report", "row_field_slots", "sample_records", "extra_key_samples",
        "schema_compatibility", "failure_summary",
    )
    assert sum(size for _, size in estimate.categories) == estimate.required_bytes
    options = dict(max_errors=1, summarize=True)
    rows = [{"x": -1}, {"x": 0, "extra": "secret"}]
    report = schema.validate_rows(rows, memory_budget=estimate.required_bytes, **options)
    assert asdict(report) == {
        "rows_examined": 2,
        "error_count": 2,
        "errors": ({"row": 0, "field_index": 0, "field": "x", "code": "out_of_range"},),
        "valid": False,
        "truncated": True,
        "managed_bytes": estimate.required_bytes,
        "capacities": estimate.categories,
        "requested_workers": 1,
        "effective_workers": 1,
        "simd_backends": (),
        "failure_summary": (
            {"field_index": 0, "field": "x", "code": "out_of_range", "count": 1},
            {"field_index": None, "field": None, "code": "extra_field", "count": 1},
        ),
    }
    budget = estimate.required_bytes - 1
    with pytest.raises(licanius.MemoryBudgetError) as error:
        schema.validate_rows(rows, memory_budget=budget, **options)
    assert (error.value.required_bytes, error.value.budget_bytes) == (estimate.required_bytes, budget)
    assert str(error.value) == f"managed workspace requires {estimate.required_bytes} bytes; budget is {budget} bytes"


def test_row_limit_preserves_payload_and_chains_native_error():
    with pytest.raises(licanius.LimitExceededError) as error:
        Model.compile().validate_rows(iter([{"x": 0}]), max_rows=0)
    assert (error.value.limit_name, error.value.limit) == ("max_rows", 0)
    assert error.value.args == ("max_rows exceeded (0)",)
    assert error.value.__cause__ is not None
    assert str(error.value.__cause__) == str(error.value)
