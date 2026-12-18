from dataclasses import asdict
from inspect import Parameter, getsource, isfunction, signature
import pickle
from typing import Annotated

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
PUBLIC_METHODS = {
    "CompiledSchema": ("estimate_workspace", "check_schema", "validate_many", "validate_row",
                       "validate_rows", "coerce_rows", "validate_json", "coerce_json"),
    "ValidationReport": ("raise_for_errors",),
}


class Model(licanius.ValidationModel):
    x: licanius.UInt8


def test_public_types_support_source_lookup_and_original_pickle_names():
    exports = (
        *PHASE_03_EXPORTS, "Dictionary", "RunEndEncoded", "Utf8", "LargeUtf8", "Binary", "LargeBinary",
        "MinLength", "MaxLength", "ExactLength", "MinByteLength", "MaxByteLength", "ExactByteLength",
        "StartsWith", "EndsWith", "Contains", "NonEmptyStr", "NotBlank", "Pattern", "OneOf",
        "Email", "Url", "Uuid", "JsonDocumentError", "UnsupportedOperationError", "UnsupportedReason", "SupportResult",
    )
    exact_exports = (
        "Date32", "Date64", "Time32", "Time64", "Timestamp", "Duration",
        "YearMonthInterval", "DayTimeInterval", "MonthDayNanoInterval",
        "Decimal32", "Decimal64", "Decimal128", "Decimal256", "Ticks", "Coefficient", "Component",
    )
    predicate_exports = ("AllOf", "AnyOf", "Compare", "FieldRef", "ItemPredicate", "Not", "RowPredicate")
    dataset_exports = ("Monotonic", "SequenceStep", "GroupCount", "GroupSum")
    all_exports = exports + exact_exports + predicate_exports + dataset_exports
    assert sorted(licanius.__all__) == sorted(all_exports)
    for name in all_exports:
        value = getattr(licanius, name)
        if isinstance(value, type):
            owner = "licanius"
            if name in exact_exports:
                owner = "licanius._exact"
            elif name in predicate_exports:
                owner = "licanius._predicates"
            elif name in dataset_exports:
                owner = "licanius._dataset"
            assert value.__module__ == owner
            assert value.__qualname__ == name
            assert f"class {name}" in getsource(value)
            assert pickle.loads(pickle.dumps(value)) is value


def test_format_plan_types_are_separate_and_workspace_options_are_checked():
    from licanius_arrow import _plan as arrow_plan
    from licanius_json import _plan as json_plan
    from licanius_records import _plan as records_plan

    schema = Model.compile()
    description = schema._description
    assert type(arrow_plan(description)).__module__ == "licanius_arrow._arrow_native"
    assert type(json_plan(description)).__module__ == "licanius_json._json_native"
    assert type(records_plan(description, None)).__module__ == "licanius_records._records_native"
    for workers in (1, 2):
        with pytest.raises(licanius.InvalidOptionError, match="unknown workspace mode"):
            schema.estimate_workspace(mode="unknown", workers=workers)


def test_unbound_public_methods_pickle_through_the_package():
    for owner_name, names in PUBLIC_METHODS.items():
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
        ("compile", None, (("predicates", ()), ("dataset_rules", ()))),
        ("clear_schema_cache", None, ()),
        ("estimate_workspace", None, (("mode", Parameter.empty), ("max_errors", 100), ("workers", 1), SUMMARY, ("large_string_cache", False), ("text_sources", None))),
        ("check_schema", "metadata", BASE_OPTIONS),
        ("validate_many", "source", (*BASE_OPTIONS, ("max_batches", None), ("workers", 1), SUMMARY)),
        ("validate_arrow_text", "source", (("text_sources", Parameter.empty), *BASE_OPTIONS, ("max_batches", None), ("workers", 1), SUMMARY)),
        ("coerce_arrow_text", "source", (("text_sources", Parameter.empty), ("max_output_bytes", Parameter.empty), ("max_batches", Parameter.empty), *BASE_OPTIONS, ("workers", 1), SUMMARY)),
        ("validate_row", "row", (*BASE_OPTIONS, ("coerce", False), SUMMARY)),
        ("validate_rows", "rows", (*BASE_OPTIONS, ("max_rows", None), ("coerce", False), SUMMARY)),
        ("coerce_rows", "rows", (*BASE_OPTIONS, ("max_rows", None), SUMMARY)),
        ("validate_json", "source", (*BASE_OPTIONS, ("max_rows", None), ("coerce", False))),
        ("coerce_json", "source", (*BASE_OPTIONS, ("max_rows", None), ("large_string_cache", False))),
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
        "unsupported": None,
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


class PositiveValue(licanius.ValidationModel):
    x: Annotated[licanius.UInt8, licanius.Ge(1)]


@pytest.mark.parametrize("cap", [0, 1, 100, 1025])
def test_row_and_json_plans_match_reserved_capacities(cap):
    schema = PositiveValue.compile()
    rows = [{"x": 0} for _ in range(1_100)]
    payload = b"[" + b",".join(b'{"x":0}' for _ in rows) + b"]"

    row_estimate = schema.estimate_workspace(mode="rows", max_errors=cap)
    row_report = schema.validate_rows(rows, max_errors=cap, memory_budget=row_estimate.required_bytes)
    assert row_report.managed_bytes == row_estimate.required_bytes
    assert row_report.capacities == row_estimate.categories
    assert (row_report.error_count, len(row_report.errors), row_report.truncated) == (
        len(rows), min(cap, len(rows)), cap < len(rows),
    )
    assert [issue.row for issue in row_report.errors] == list(range(min(cap, len(rows))))
    assert all(issue.code == "lower_bound" for issue in row_report.errors)

    json_estimate = schema.estimate_workspace(mode="json", max_errors=cap)
    json_report = schema.validate_json(payload, max_errors=cap, memory_budget=json_estimate.required_bytes)
    assert json_report.managed_bytes == json_estimate.required_bytes
    assert json_report.capacities == json_estimate.categories
    assert (json_report.error_count, len(json_report.errors), json_report.truncated) == (
        len(rows), min(cap, len(rows)), cap < len(rows),
    )
    assert [issue.row for issue in json_report.errors] == list(range(min(cap, len(rows))))
    assert all(issue.code == "lower_bound" for issue in json_report.errors)


def test_short_workspace_fails_before_row_iteration_or_arrow_export():
    schema = PositiveValue.compile()
    estimate = schema.estimate_workspace(mode="rows", max_errors=1)

    class Rows:
        iterated = False

        def __iter__(self):
            self.iterated = True
            return iter([{"x": 1}])

    rows = Rows()
    with pytest.raises(licanius.MemoryBudgetError) as error:
        schema.validate_rows(rows, max_errors=1, memory_budget=estimate.required_bytes - 1)
    assert error.value.required_bytes == estimate.required_bytes
    assert not rows.iterated

    pa = pytest.importorskip("pyarrow")
    arrow_estimate = schema.estimate_workspace(mode="arrow", max_errors=1)

    class ArrowSource:
        exported = False

        def __arrow_c_stream__(self, requested_schema=None):
            self.exported = True
            return pa.table({"x": pa.array([1], type=pa.uint8())}).__arrow_c_stream__(requested_schema)

    source = ArrowSource()
    with pytest.raises(licanius.MemoryBudgetError) as error:
        schema.validate_many(source, max_errors=1, memory_budget=arrow_estimate.required_bytes - 1)
    assert error.value.required_bytes == arrow_estimate.required_bytes
    assert not source.exported


@pytest.mark.parametrize("cap", [0, 1, 100, 1025])
def test_arrow_workspace_plan_matches_reserved_prefix_at_cap_boundaries(cap):
    pa = pytest.importorskip("pyarrow")
    schema = PositiveValue.compile()
    rows = 1_300
    source = pa.table({"x": pa.array([0] * rows, type=pa.uint8())})
    estimate = schema.estimate_workspace(mode="arrow", max_errors=cap)
    report = schema.validate_many(source, max_errors=cap, memory_budget=estimate.required_bytes)
    assert report.managed_bytes == estimate.required_bytes
    assert report.capacities == estimate.categories
    assert report.error_count == rows
    assert len(report.errors) == cap
    assert report.truncated is (cap < rows)
    assert [issue.row for issue in report.errors] == list(range(cap))
    assert all(issue.code == "lower_bound" for issue in report.errors)


def test_row_limit_preserves_payload_and_chains_native_error():
    with pytest.raises(licanius.LimitExceededError) as error:
        Model.compile().validate_rows(iter([{"x": 0}]), max_rows=0)
    assert (error.value.limit_name, error.value.limit) == ("max_rows", 0)
    assert error.value.args == ("max_rows exceeded (0)",)
    assert error.value.__cause__ is not None
    assert str(error.value.__cause__) == str(error.value)


class JsonRecord(licanius.ValidationModel):
    ident: licanius.UInt64
    quantity: Annotated[licanius.UInt16, licanius.Ge(1)]
    label: str


def _issue_rows(report):
    return [
        (issue.row, issue.field_index, issue.field, issue.code)
        for issue in report.errors
    ]


def _semantic_report(report):
    return (
        report.rows_examined,
        report.error_count,
        _issue_rows(report),
        report.valid,
        report.truncated,
    )


def test_json_reports_match_python_rows_against_independent_expectations():
    schema = JsonRecord.compile()
    rows = [
        {"ident": 9007199254740993, "quantity": 0, "label": "ok", "rogue": True},
        {"ident": 9007199254740994, "quantity": "2"},
    ]
    payload = (
        b'[{"ident":9007199254740993,"quantity":0,"label":"ok","rogue":true},'
        b'{"ident":9007199254740994,"quantity":"2"}]'
    )
    expected_strict = [
        (0, 1, "quantity", "lower_bound"),
        (0, None, "rogue", "extra_field"),
        (1, 1, "quantity", "type_mismatch"),
    ]
    expected_strict_full = [
        *expected_strict,
        (1, 2, "label", "missing_field"),
    ]
    expected_coercible = [
        (0, 1, "quantity", "lower_bound"),
        (0, None, "rogue", "extra_field"),
        (1, 2, "label", "missing_field"),
    ]

    row_strict = schema.validate_rows(rows, max_errors=3, summarize=True)
    json_strict = schema.validate_json(payload, max_errors=3)
    assert _issue_rows(row_strict) == expected_strict
    assert row_strict.error_count == json_strict.error_count == 4
    assert row_strict.truncated and json_strict.truncated
    assert _semantic_report(row_strict) == _semantic_report(json_strict)
    assert row_strict.failure_summary is not None
    assert sum(item.count for item in row_strict.failure_summary) == 4

    row_strict_full = schema.validate_rows(rows, max_errors=5, summarize=True)
    json_strict_full = schema.validate_json(payload, max_errors=5)
    assert _issue_rows(row_strict_full) == expected_strict_full
    assert _semantic_report(row_strict_full) == _semantic_report(json_strict_full)
    assert not row_strict_full.truncated and not json_strict_full.truncated

    row_coercible = schema.validate_rows(rows, max_errors=3, coerce=True, summarize=True)
    json_coercible = schema.validate_json(payload, max_errors=3, coerce=True)
    assert _issue_rows(row_coercible) == expected_coercible
    assert _semantic_report(row_coercible) == _semantic_report(json_coercible)
    assert row_coercible.failure_summary is not None
    assert sum(item.count for item in row_coercible.failure_summary) == 3

    row_output_report, row_output = schema.coerce_rows(rows, max_errors=3, summarize=True)
    json_output_report, json_output = schema.coerce_json(payload, max_errors=3)
    assert row_output is json_output is None
    assert _semantic_report(row_output_report) == _semantic_report(json_output_report)
    assert _issue_rows(json_output_report) == expected_coercible


def test_json_workspace_modes_and_normalized_output_are_pinned():
    schema = JsonRecord.compile()
    modes = (
        "arrow", "rows", "rows_coerce", "rows_output",
        "json", "json_coerce", "json_output",
    )
    estimates = {
        mode: schema.estimate_workspace(max_errors=3, mode=mode)
        for mode in modes
    }
    for estimate in estimates.values():
        assert sum(size for _, size in estimate.categories) == estimate.required_bytes
    assert tuple(name for name, _ in estimates["json"].categories) == (
        "report", "json_field_state", "sample_records", "extra_key_samples",
        "schema_compatibility", "json_string_scratch", "json_duplicate_keys",
        "json_parser_state",
    )
    assert tuple(name for name, _ in estimates["json_output"].categories) == (
        "report", "json_field_state", "sample_records", "extra_key_samples",
        "conversion_values", "schema_compatibility", "json_string_scratch",
        "json_duplicate_keys", "json_parser_state",
    )
    assert estimates["json_coerce"].categories == estimates["json"].categories

    valid_rows = [{"label": "ready", "quantity": "2", "ident": 9007199254740993}]
    valid_json = b'[{"label":"ready","quantity":"2","ident":9007199254740993}]'
    row_report, row_output = schema.coerce_rows(valid_rows, max_errors=3)
    json_report, json_output = schema.coerce_json(valid_json, max_errors=3)
    assert row_report.valid and json_report.valid
    assert row_output == json_output == [
        {"ident": 9007199254740993, "quantity": 2, "label": "ready"},
    ]
    assert list(row_output[0]) == ["label", "quantity", "ident"]
    assert list(json_output[0]) == ["ident", "quantity", "label"]
    assert row_report.managed_bytes == estimates["rows_output"].required_bytes
    assert json_report.managed_bytes == estimates["json_output"].required_bytes
    assert row_report.capacities == estimates["rows_output"].categories
    assert json_report.capacities == estimates["json_output"].categories


def test_arrow_report_and_estimate_stay_on_the_public_baseline():
    pa = pytest.importorskip("pyarrow")
    schema = JsonRecord.compile()
    estimate = schema.estimate_workspace(mode="arrow", max_errors=3, summarize=True)
    source = pa.table({
        "ident": pa.array([9007199254740993, 9007199254740994], type=pa.uint64()),
        "quantity": pa.array([0, 1], type=pa.uint16()),
        "label": pa.array(["ok", "ready"], type=pa.string()),
    })
    report = schema.validate_many(source, max_errors=3, summarize=True)
    assert _issue_rows(report) == [(0, 1, "quantity", "lower_bound")]
    assert report.rows_examined == 2 and report.error_count == 1
    assert report.managed_bytes == estimate.required_bytes
    assert report.capacities == estimate.categories
    assert sum(size for _, size in estimate.categories) == estimate.required_bytes


@pytest.mark.parametrize("route", ["rows", "arrow"])
def test_nested_summary_groups_codes_in_lexicographic_order(route):
    class Nested(licanius.ValidationModel):
        values: list[licanius.PositiveInt]

    schema = Nested.compile()
    if route == "arrow":
        pa = pytest.importorskip("pyarrow")
        source = pa.record_batch({"values": [[None, 0]]})
        report = schema.validate_many(source, max_errors=1, summarize=True)
    else:
        report = schema.validate_rows([{"values": [None, 0]}], max_errors=1, summarize=True)

    assert report.error_count == 2
    assert [(issue.path, issue.code) for issue in report.errors] == [
        (("values", 0), "null_not_allowed")
    ]
    assert [(item.field_index, item.code, item.count) for item in report.failure_summary] == [
        (0, "lower_bound", 1),
        (0, "null_not_allowed", 1),
    ]


@pytest.mark.parametrize(("module", "name"), [
    ("licanius_records", "validate_row"),
    ("licanius_records", "validate_rows"),
    ("licanius_records", "coerce_rows"),
    ("licanius_json", "validate_json"),
    ("licanius_json", "coerce_json"),
    ("licanius_arrow", "validate_many"),
    ("licanius_arrow", "check_schema"),
    ("licanius_arrow", "arrow_text"),
])
def test_native_memory_budget_default_is_visible(module, name):
    from importlib import import_module

    arguments = (Model.compile()._description,)
    if module == "licanius_records":
        arguments += (None,)
    native = import_module(module)._plan(*arguments)
    assert signature(getattr(native, name)).parameters["memory_budget"].default == 67_108_864


@pytest.mark.parametrize("mode", ["json", "json_coerce", "json_output"])
def test_json_workspace_rejects_summary_before_preparation(mode):
    with pytest.raises(licanius.InvalidOptionError, match="summarize is unavailable"):
        Model.compile().estimate_workspace(mode=mode, summarize=True)
