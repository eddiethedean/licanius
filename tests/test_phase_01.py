from __future__ import annotations

import gc
import ctypes
import math
import random
import weakref
from typing import Annotated, ClassVar

import pyarrow as pa
import pytest

from licanius import (
    CountOverflowError,
    Float64,
    Ge,
    Gt,
    Le,
    Lt,
    Max,
    MemoryBudgetError,
    Min,
    Nullable,
    PositiveFloat,
    ProducerError,
    Range,
    SchemaError,
    SchemaMismatchError,
    UInt8,
    UInt64,
    ValidationError,
    ValidationModel,
    InvalidOptionError,
)


class Employee(ValidationModel):
    employee_id: Annotated[UInt64, Ge(1), Le(1_000_000_000)]
    age: Annotated[UInt8, Range(18, 120)]
    salary: PositiveFloat | None


@pytest.fixture
def employee_schema():
    return Employee.compile()


def employee_table(ids=None, ages=None, salaries=None):
    ids = [1, 2, 3] if ids is None else ids
    ages = [30, 20, 41] if ages is None else ages
    salaries = [10.0, 20.0, None] if salaries is None else salaries
    return pa.table(
        {
            "employee_id": pa.array(ids, type=pa.uint64()),
            "age": pa.array(ages, type=pa.uint8()),
            "salary": pa.array(salaries, type=pa.float64()),
        }
    )


def test_declarative_schema_aliases_rules_and_good_arrow_input(employee_schema):
    table = employee_table()
    before = table.to_pydict()
    schema_report = employee_schema.check_schema(table.schema)
    report = employee_schema.validate_many(table)

    assert schema_report.valid
    assert schema_report.issue_count == 0
    assert report.valid
    assert report.rows_examined == 3
    assert report.error_count == 0
    assert report.errors == ()
    assert report.managed_bytes == employee_schema.estimate_workspace().required_bytes
    assert table.to_pydict() == before


def test_deterministic_row_major_capped_errors_and_complete_counts(employee_schema):
    table = employee_table(
        ids=[0, 2, 3, 0],
        ages=[30, 17, 121, 10],
        salaries=[float("nan"), None, -1.0, float("inf")],
    )
    report = employee_schema.validate_many(table, max_errors=5)

    assert report.rows_examined == 4
    assert report.error_count == 8
    assert report.truncated
    assert [(e.row, e.field, e.code) for e in report.errors] == [
        (0, "employee_id", "lower_bound"),
        (0, "salary", "non_finite"),
        (1, "age", "lower_bound"),
        (2, "age", "upper_bound"),
        (2, "salary", "lower_bound"),
    ]
    with pytest.raises(ValidationError) as error:
        report.raise_for_errors()
    assert error.value.report is report


def test_zero_error_cap_counts_without_retaining_samples(employee_schema):
    report = employee_schema.validate_many(
        employee_table(ids=[0, 0], ages=[1, 1], salaries=[float("inf"), -1.0]),
        max_errors=0,
    )
    assert report.error_count == 6
    assert report.errors == ()
    assert report.truncated
    assert report.managed_bytes == employee_schema.estimate_workspace(max_errors=0).required_bytes


def test_nullable_null_skips_payload_checks_and_required_null_is_reported(employee_schema):
    table = employee_table(ids=[None, 1], ages=[18, None], salaries=[None, None])
    report = employee_schema.validate_many(table)
    assert [(e.row, e.field, e.code) for e in report.errors] == [
        (0, "employee_id", "null_not_allowed"),
        (1, "age", "null_not_allowed"),
    ]


def test_signed_zero_nan_and_infinity_rules():
    class Model(ValidationModel):
        positive: PositiveFloat
        nonnegative: Annotated[Float64, Ge(0)]

    schema = Model.compile()
    table = pa.table(
        {
            "positive": pa.array([0.0, -0.0, 1.0, float("nan")], type=pa.float64()),
            "nonnegative": pa.array([-0.0, -1.0, float("inf"), 0.0], type=pa.float64()),
        }
    )
    report = schema.validate_many(table)
    assert [(error.row, error.field, error.code) for error in report.errors] == [
        (0, "positive", "lower_bound"),
        (1, "positive", "lower_bound"),
        (1, "nonnegative", "lower_bound"),
        (2, "nonnegative", "non_finite"),
        (3, "positive", "non_finite"),
    ]


def test_arrow_table_chunks_and_sliced_validity_bitmaps(employee_schema):
    full = employee_table(
        ids=list(range(1, 130)),
        ages=[30] * 129,
        salaries=[None if i % 2 else 1.0 for i in range(129)],
    )
    sliced = full.slice(63, 64)
    chunks = pa.Table.from_arrays(
        [
            pa.chunked_array([sliced.column(i).chunk(0).slice(0, 17), sliced.column(i).chunk(0).slice(17)])
            for i in range(sliced.num_columns)
        ],
        schema=sliced.schema,
    )
    report = employee_schema.validate_many(chunks)
    assert report.valid
    assert report.rows_examined == 64


@pytest.mark.parametrize("offset", range(64))
def test_validity_bitmap_offsets_zero_through_sixty_three(employee_schema, offset):
    rows = 8
    ids = list(range(1, offset + rows + 1))
    ages = [30] * (offset + rows)
    salaries = [1.0] * (offset + rows)
    ids[offset] = None
    ages[offset + 2] = None
    salaries[offset + 5] = None
    batch = pa.RecordBatch.from_arrays(
        [
            pa.array(ids, type=pa.uint64()).slice(offset, rows),
            pa.array(ages, type=pa.uint8()).slice(offset, rows),
            pa.array(salaries, type=pa.float64()).slice(offset, rows),
        ],
        names=["employee_id", "age", "salary"],
    )

    report = employee_schema.validate_many(batch)

    assert [array.offset for array in batch.columns] == [offset] * 3
    assert report.rows_examined == rows
    assert [(item.row, item.field, item.code) for item in report.errors] == [
        (0, "employee_id", "null_not_allowed"),
        (2, "age", "null_not_allowed"),
    ]


def test_unequal_chunk_boundaries_preserve_global_error_rows(employee_schema):
    ids = pa.chunked_array(
        [pa.array([1, 0], type=pa.uint64()), pa.array([3, 0, 5], type=pa.uint64())]
    )
    ages = pa.chunked_array(
        [pa.array([30], type=pa.uint8()), pa.array([30, 17, 30, 30], type=pa.uint8())]
    )
    salaries = pa.chunked_array(
        [pa.array([1.0, 1.0, 1.0], type=pa.float64()), pa.array([1.0, 1.0], type=pa.float64())]
    )
    table = pa.Table.from_arrays(
        [ids, ages, salaries], names=["employee_id", "age", "salary"]
    )

    report = employee_schema.validate_many(table)

    assert report.rows_examined == 5
    assert [(item.row, item.field, item.code) for item in report.errors] == [
        (1, "employee_id", "lower_bound"),
        (2, "age", "lower_bound"),
        (3, "employee_id", "lower_bound"),
    ]


def test_empty_matching_input_is_valid_but_empty_mismatch_is_structural(employee_schema):
    empty = pa.table(
        {
            "employee_id": pa.array([], type=pa.uint64()),
            "age": pa.array([], type=pa.uint8()),
            "salary": pa.array([], type=pa.float64()),
        }
    )
    report = employee_schema.validate_many(empty)
    assert report.valid and report.rows_examined == report.error_count == 0

    wrong = pa.table({"employee_id": pa.array([], type=pa.uint64())})
    with pytest.raises(SchemaMismatchError):
        employee_schema.validate_many(wrong)


def test_seeded_independent_python_oracle_matches_counts_and_error_prefix():
    class Model(ValidationModel):
        quantity: Annotated[UInt8, Gt(3), Le(250)]
        value: Annotated[float, Ge(-1.5), Lt(8.25)] | None

    schema = Model.compile()
    rng = random.Random(0x11C0A)
    quantities = [rng.choice([None, 0, 3, 4, 128, 250, 251, 255]) for _ in range(257)]
    values = [
        rng.choice([None, -2.0, -1.5, -0.0, 0.25, 8.0, 8.25, 9.0, float("nan"), float("inf")])
        for _ in range(257)
    ]
    table = pa.table(
        {
            "quantity": pa.array(quantities, type=pa.uint8()),
            "value": pa.array(values, type=pa.float64()),
        }
    )
    expected = []
    for row, (quantity, value) in enumerate(zip(quantities, values, strict=True)):
        if quantity is None:
            expected.append((row, "quantity", "null_not_allowed"))
        elif quantity <= 3:
            expected.append((row, "quantity", "lower_bound"))
        elif quantity > 250:
            expected.append((row, "quantity", "upper_bound"))
        if value is None:
            continue
        if not math.isfinite(value):
            expected.append((row, "value", "non_finite"))
        elif value < -1.5:
            expected.append((row, "value", "lower_bound"))
        elif value >= 8.25:
            expected.append((row, "value", "upper_bound"))

    report = schema.validate_many(table, max_errors=13)

    assert report.rows_examined == len(quantities)
    assert report.error_count == len(expected)
    assert report.truncated is (len(expected) > 13)
    assert [(item.row, item.field, item.code) for item in report.errors] == expected[:13]


def test_record_batch_stream_exhaustion_includes_empty_batches(employee_schema):
    table = employee_table()
    empty = pa.RecordBatch.from_arrays(
        [
            pa.array([], type=pa.uint64()),
            pa.array([], type=pa.uint8()),
            pa.array([], type=pa.float64()),
        ],
        names=["employee_id", "age", "salary"],
    )
    batches = [
        empty,
        table.slice(0, 2).to_batches()[0],
        empty,
        table.slice(2, 1).to_batches()[0],
    ]
    reader = pa.RecordBatchReader.from_batches(table.schema, batches)
    report = employee_schema.validate_many(reader)
    assert report.valid
    assert report.rows_examined == 3


def test_global_row_offsets_continue_across_stream_batches(employee_schema):
    table = employee_table(ids=[1, 2, 0, 4], ages=[30, 30, 30, 17], salaries=[1.0] * 4)
    batches = [table.slice(0, 2).to_batches()[0], table.slice(2, 2).to_batches()[0]]
    report = employee_schema.validate_many(pa.RecordBatchReader.from_batches(table.schema, batches))
    assert [(item.row, item.field) for item in report.errors] == [
        (2, "employee_id"),
        (3, "age"),
    ]


def test_stream_callback_error_after_a_valid_batch_is_not_a_partial_success(employee_schema):
    table = employee_table()

    def batches():
        yield table.to_batches()[0]
        raise RuntimeError("stream callback failed after data")

    reader = pa.RecordBatchReader.from_batches(table.schema, batches())
    with pytest.raises(ProducerError, match="stream callback failed after data"):
        employee_schema.validate_many(reader)


def test_array_capsule_path_without_stream_protocol(employee_schema):
    batch = employee_table().to_batches()[0]

    class ArrayOnly:
        def __arrow_c_array__(self, requested_schema=None):
            assert requested_schema is None
            return batch.__arrow_c_array__(requested_schema)

    report = employee_schema.validate_many(ArrayOnly())
    assert report.valid
    assert report.rows_examined == 3


def test_stream_export_is_preferred_and_failed_export_does_not_fallback(employee_schema):
    table = employee_table()

    class BothProtocols:
        def __init__(self):
            self.array_calls = 0
            self.stream_calls = 0

        def __arrow_c_stream__(self):
            self.stream_calls += 1
            return table.__arrow_c_stream__()

        def __arrow_c_array__(self):
            self.array_calls += 1
            raise AssertionError("the array path must not be tried")

    source = BothProtocols()
    assert employee_schema.validate_many(source).valid
    assert (source.stream_calls, source.array_calls) == (1, 0)

    class FailingStream(BothProtocols):
        def __arrow_c_stream__(self):
            self.stream_calls += 1
            raise RuntimeError("producer failure")

    source = FailingStream()
    with pytest.raises(ProducerError, match="producer or export callback failed") as error:
        employee_schema.validate_many(source)
    assert isinstance(error.value.__cause__, RuntimeError)
    assert str(error.value.__cause__) == "producer failure"
    assert source.array_calls == 0


def test_schema_metadata_is_checked_without_value_export(employee_schema):
    table = employee_table()

    class SchemaOnly:
        def __arrow_c_schema__(self):
            return table.schema.__arrow_c_schema__()

        def __arrow_c_stream__(self):
            raise AssertionError("schema preflight must not export data")

    report = employee_schema.check_schema(SchemaOnly())
    assert report.valid
    assert report.issue_count == 0


def test_schema_issue_categories_order_and_bounded_cap(employee_schema):
    schema = pa.schema(
        [
            pa.field("age", pa.uint8(), nullable=True),
            pa.field("employee_id", pa.uint64(), nullable=False),
            pa.field("junk", pa.int64()),
            pa.field("junk", pa.float64()),
            pa.field("salary", pa.float32()),
        ]
    )
    report = employee_schema.check_schema(schema, max_errors=3)
    assert report.issue_count == 4
    assert report.truncated
    assert [issue.code for issue in report.issues] == [
        "duplicate_field", "field_order", "field_order"
    ]


def test_schema_mismatch_raises_with_bounded_report_before_scanning(employee_schema):
    wrong = pa.table({"employee_id": pa.array([1], type=pa.int64())})
    with pytest.raises(SchemaMismatchError) as error:
        employee_schema.validate_many(wrong)
    assert error.value.report.issue_count >= 1
    assert error.value.report.issues[0].code in {"missing_field", "physical_type"}


def test_schema_nullable_flag_is_not_a_value_rule():
    class NullableModel(ValidationModel):
        amount: Annotated[UInt64, Nullable()]

    schema = NullableModel.compile()
    nonnullable_metadata = pa.schema([pa.field("amount", pa.uint64(), nullable=False)])
    assert schema.check_schema(nonnullable_metadata).valid
    assert schema.validate_many(pa.table({"amount": pa.array([None], type=pa.uint64())})).valid


def test_incompatible_types_order_missing_extra_duplicates_are_rejected(employee_schema):
    cases = [
        pa.table({"employee_id": pa.array([1], type=pa.int64()), "age": pa.array([1], type=pa.uint8()), "salary": pa.array([1.0])}),
        pa.table({"age": pa.array([1], type=pa.uint8()), "employee_id": pa.array([1], type=pa.uint64()), "salary": pa.array([1.0])}),
        pa.table({"employee_id": pa.array([1], type=pa.uint64()), "age": pa.array([1], type=pa.uint8()), "salary": pa.array([1.0]), "extra": pa.array([0])}),
    ]
    for table in cases:
        with pytest.raises(SchemaMismatchError):
            employee_schema.validate_many(table)


def test_budget_preflight_happens_before_any_export(employee_schema):
    estimate = employee_schema.estimate_workspace(max_errors=1)

    class MustNotExport:
        called = False

        def __arrow_c_stream__(self):
            self.called = True
            raise AssertionError("export must not happen before budget preflight")

    source = MustNotExport()
    with pytest.raises(MemoryBudgetError) as error:
        employee_schema.validate_many(
            source, max_errors=1, memory_budget=estimate.required_bytes - 1
        )
    assert not source.called
    assert error.value.required_bytes == estimate.required_bytes
    assert error.value.budget_bytes == estimate.required_bytes - 1


def test_exact_workspace_budget_succeeds_and_reports_the_reserved_capacity(employee_schema):
    estimate = employee_schema.estimate_workspace(max_errors=1)
    report = employee_schema.validate_many(
        employee_table(ids=[0, 2, 3]),
        max_errors=1,
        memory_budget=estimate.required_bytes,
    )
    assert report.managed_bytes == estimate.required_bytes
    assert report.managed_bytes == sum(capacity for _, capacity in report.capacities)


@pytest.mark.parametrize("name,value", [("max_errors", True), ("max_errors", -1), ("memory_budget", 1.5), ("memory_budget", False)])
def test_call_options_reject_bool_negative_and_float(employee_schema, name, value):
    with pytest.raises(InvalidOptionError):
        employee_schema.validate_many(employee_table(), **{name: value})


def test_workspace_is_exact_and_independent_of_row_count(employee_schema):
    estimate = employee_schema.estimate_workspace(max_errors=100)
    small = employee_schema.validate_many(employee_table(), max_errors=100)
    big_table = employee_table(
        ids=list(range(1, 1001)),
        ages=[30] * 1000,
        salaries=[1.0] * 1000,
    )
    large = employee_schema.validate_many(big_table, max_errors=100)
    assert small.managed_bytes == estimate.required_bytes
    assert large.managed_bytes == estimate.required_bytes
    assert large.managed_bytes < 64 * 1024


def test_export_capsules_release_arrow_buffers_after_success(employee_schema):
    pool = pa.proxy_memory_pool(pa.default_memory_pool())
    ids = pa.array([1, 2, 3], type=pa.uint64(), memory_pool=pool)
    table = pa.Table.from_arrays(
        [ids, pa.array([30, 30, 30], type=pa.uint8()), pa.array([1.0, 2.0, 3.0], type=pa.float64())],
        names=["employee_id", "age", "salary"],
    )
    del ids
    assert pool.bytes_allocated() > 0
    report = employee_schema.validate_many(table)
    assert report.valid
    del table
    gc.collect()
    assert pool.bytes_allocated() == 0


def test_array_capsule_release_on_success_and_schema_rejection(employee_schema):
    pool = pa.proxy_memory_pool(pa.default_memory_pool())
    values = pa.array([1, 2, 3], type=pa.uint64(), memory_pool=pool)
    batch = pa.RecordBatch.from_arrays(
        [
            values,
            pa.array([30, 31, 32], type=pa.uint8()),
            pa.array([1.0, 2.0, 3.0], type=pa.float64()),
        ],
        names=["employee_id", "age", "salary"],
    )

    class ArrayOnly:
        def __init__(self, record_batch):
            self.record_batch = record_batch

        def __arrow_c_array__(self, requested_schema=None):
            return self.record_batch.__arrow_c_array__(requested_schema)

    source = ArrayOnly(batch)
    assert employee_schema.validate_many(source).valid
    del source, batch, values
    gc.collect()
    assert pool.bytes_allocated() == 0

    wrong = pa.RecordBatch.from_arrays(
        [
            pa.array([1], type=pa.int64(), memory_pool=pool),
            pa.array([30], type=pa.uint8()),
            pa.array([1.0], type=pa.float64()),
        ],
        names=["employee_id", "age", "salary"],
    )
    source = ArrayOnly(wrong)
    with pytest.raises(SchemaMismatchError):
        employee_schema.validate_many(source)
    del source, wrong
    gc.collect()
    assert pool.bytes_allocated() == 0


def test_source_object_is_not_retained_by_report(employee_schema):
    table = employee_table()

    class Source:
        def __arrow_c_stream__(self):
            return table.__arrow_c_stream__()

    source = Source()
    source_ref = weakref.ref(source)
    report = employee_schema.validate_many(source)
    del source
    gc.collect()
    assert source_ref() is None
    assert report.valid


def test_schema_report_and_compiled_schema_are_immutable(employee_schema):
    report = employee_schema.check_schema(employee_table().schema)
    with pytest.raises((AttributeError, TypeError)):
        employee_schema.fields = ("changed",)
    with pytest.raises((AttributeError, TypeError)):
        report.issue_count = 10


def test_rendered_field_names_are_utf8_bounded():
    name = "列" * 120

    class Model(ValidationModel):
        value: UInt8

    schema = Model.compile()
    table = pa.table({name: pa.array([1], type=pa.uint8())})
    with pytest.raises(SchemaMismatchError) as error:
        schema.validate_many(table)
    displayed = error.value.report.issues[-1].name
    assert len(displayed.encode("utf-8")) <= 256
    assert displayed.endswith("…")


@pytest.mark.parametrize(
    "annotation",
    [
        int,
        bool,
        str,
        bytes,
        list[int],
        UInt8 | UInt64,
        Annotated[UInt64, object()],
    ],
)
def test_unsupported_annotations_fail_during_compile(annotation):
    class Invalid(ValidationModel):
        value: annotation

    with pytest.raises(SchemaError):
        Invalid.compile()


def test_defaults_empty_models_inheritance_and_instantiation_are_rejected():
    class Empty(ValidationModel):
        pass

    class WithDefault(ValidationModel):
        value: UInt8 = 1

    class Base(ValidationModel):
        value: UInt8

    class Inherited(Base):
        other: UInt8

    for model in (Empty, WithDefault, Inherited):
        with pytest.raises(SchemaError):
            model.compile()
    with pytest.raises(TypeError, match="cannot be instantiated"):
        Employee()


def test_classvar_is_excluded():
    class Model(ValidationModel):
        version: ClassVar[int] = 1
        amount: UInt64

    assert Model.compile().fields == ("amount",)


@pytest.mark.parametrize(
    "annotation",
    [
        Annotated[UInt8, Gt(255)],
        Annotated[UInt8, Lt(0)],
        Annotated[UInt64, Gt((1 << 64) - 1)],
        Annotated[UInt64, Ge(True)],
        Annotated[Float64, Ge(float("inf"))],
        Annotated[Float64, Ge(2**53 + 1)],
        Annotated[Float64, Ge(10**400)],
        Annotated[UInt8, Ge(3), Le(2)],
        Annotated[UInt8, Gt(255)],
        Annotated[Float64, Gt(float.fromhex("0x1.fffffffffffffp+1023"))],
    ],
)
def test_unrepresentable_and_empty_bounds_fail_at_compile(annotation):
    class Invalid(ValidationModel):
        value: annotation

    with pytest.raises(SchemaError):
        Invalid.compile()


def test_exact_integer_float_bound_is_allowed():
    class Model(ValidationModel):
        value: Annotated[Float64, Ge(2**53)]

    assert Model.compile().fields == ("value",)


@pytest.mark.parametrize("rule", [Gt, Ge, Lt, Le, Min, Max, lambda x: Range(x, 10)])
@pytest.mark.parametrize("bad_value", [True, 1.0])
def test_annotated_rule_cache_preserves_endpoint_types(rule, bad_value):
    def compile_with(endpoint):
        model = type("CachedBound", (ValidationModel,), {
            "__annotations__": {"value": Annotated[UInt64, rule(endpoint)]},
        })
        return model.compile()

    with pytest.raises(SchemaError, match="exact Python int"):
        compile_with(bad_value)
    assert compile_with(1).fields == ("value",)
    with pytest.raises(SchemaError, match="exact Python int"):
        compile_with(bad_value)


def test_zero_range_is_empty_when_either_endpoint_is_exclusive():
    class Invalid(ValidationModel):
        value: Annotated[UInt64, Gt(0), Le(0)]

    with pytest.raises(SchemaError, match="admit no representable"):
        Invalid.compile()


def test_constraints_intersect_and_multiple_aliases_are_idempotent():
    class Model(ValidationModel):
        a: Annotated[UInt8, Ge(1), Ge(2), Range(3, 9), Le(8)]
        b: Annotated[UInt64, Min(5), Le(10)]

    schema = Model.compile()
    table = pa.table(
        {
            "a": pa.array([2, 3, 8, 9], type=pa.uint8()),
            "b": pa.array([5, 11, 10, 10], type=pa.uint64()),
        }
    )
    report = schema.validate_many(table)
    assert [(e.row, e.field, e.code) for e in report.errors] == [
        (0, "a", "lower_bound"),
        (1, "b", "upper_bound"),
        (3, "a", "upper_bound"),
    ]


def test_zero_copy_stream_ownership_does_not_keep_memory_pool_allocation(employee_schema):
    pool = pa.proxy_memory_pool(pa.default_memory_pool())
    ids = pa.array([1, 2], type=pa.uint64(), memory_pool=pool)
    table = pa.Table.from_arrays(
        [ids, pa.array([30, 31], type=pa.uint8()), pa.array([1.0, 2.0], type=pa.float64())],
        names=["employee_id", "age", "salary"],
    )
    del ids
    report = employee_schema.validate_many(table)
    assert report.valid
    assert pool.bytes_allocated() > 0
    del table
    gc.collect()
    assert pool.bytes_allocated() == 0


class _CArrowArray(ctypes.Structure):
    _fields_ = [
        ("length", ctypes.c_int64),
        ("null_count", ctypes.c_int64),
        ("offset", ctypes.c_int64),
        ("n_buffers", ctypes.c_int64),
        ("n_children", ctypes.c_int64),
        ("buffers", ctypes.c_void_p),
        ("children", ctypes.c_void_p),
        ("dictionary", ctypes.c_void_p),
        ("release", ctypes.c_void_p),
        ("private_data", ctypes.c_void_p),
    ]


class _CArrowSchema(ctypes.Structure):
    _fields_ = [
        ("format", ctypes.c_void_p),
        ("name", ctypes.c_void_p),
        ("metadata", ctypes.c_void_p),
        ("flags", ctypes.c_int64),
        ("n_children", ctypes.c_int64),
        ("children", ctypes.c_void_p),
        ("dictionary", ctypes.c_void_p),
        ("release", ctypes.c_void_p),
        ("private_data", ctypes.c_void_p),
    ]


class _CArrowArrayStream(ctypes.Structure):
    _fields_ = [
        ("get_schema", ctypes.c_void_p),
        ("get_next", ctypes.c_void_p),
        ("get_last_error", ctypes.c_void_p),
        ("release", ctypes.c_void_p),
        ("private_data", ctypes.c_void_p),
    ]


def _count_arrow_capsule_release(capsule, capsule_name, layout):
    """Wrap a valid producer callback to count release without changing its work."""
    get_pointer = ctypes.pythonapi.PyCapsule_GetPointer
    get_pointer.argtypes = [ctypes.py_object, ctypes.c_char_p]
    get_pointer.restype = ctypes.c_void_p
    pointer = get_pointer(capsule, capsule_name)
    raw = layout.from_address(pointer)
    release_type = ctypes.CFUNCTYPE(None, ctypes.c_void_p)
    original_release = release_type(raw.release)
    calls = [0]

    def counted_release(address):
        calls[0] += 1
        original_release(address)

    wrapper = release_type(counted_release)
    raw.release = ctypes.cast(wrapper, ctypes.c_void_p).value
    return calls, wrapper


@pytest.mark.parametrize("protocol", ["array", "stream"])
@pytest.mark.parametrize("reject_schema", [False, True])
@pytest.mark.parametrize("workers", [1, 4])
def test_arrow_release_callbacks_run_exactly_once(protocol, reject_schema, employee_schema, workers):
    size = 1_050_000 if workers > 1 else 3
    batch = employee_table([1] * size, [30] * size, [10.0] * size).to_batches()[0]
    if reject_schema:
        batch = batch.rename_columns(["wrong_name", "age", "salary"])
    callbacks = []
    records = []

    if protocol == "array":
        exported = batch.__arrow_c_array__()
        calls = [
            _count_arrow_capsule_release(exported[0], b"arrow_schema", _CArrowSchema),
            _count_arrow_capsule_release(exported[1], b"arrow_array", _CArrowArray),
        ]

        class ArrayOnly:
            def __arrow_c_array__(self, requested_schema=None):
                return exported

        source = ArrayOnly()
    else:
        reader = pa.RecordBatchReader.from_batches(batch.schema, [batch])
        exported = reader.__arrow_c_stream__()
        calls = [
            _count_arrow_capsule_release(
                exported, b"arrow_array_stream", _CArrowArrayStream
            )
        ]
        records, wrapped_next = _count_arrow_stream_batch_releases(exported)

        class StreamOnly:
            def __arrow_c_stream__(self, requested_schema=None):
                return exported

        source = StreamOnly()
        callbacks.extend((reader, wrapped_next))

    callbacks.extend(callback for _, callback in calls)
    if reject_schema:
        with pytest.raises(SchemaMismatchError):
            employee_schema.validate_many(source, workers=workers)
    else:
        assert employee_schema.validate_many(source, workers=workers).rows_examined == batch.num_rows

    if protocol == "array":
        # A schema rejection consumes the schema and leaves the array with its caller.
        assert [count[0] for count, _ in calls] == [1, int(not reject_schema)]
    else:
        assert calls[0][0] == [1]
        assert [count for count, _ in records] == ([] if reject_schema else [[1]])

    del source, exported, batch
    callbacks.clear()
    gc.collect()
    assert [count[0] for count, _ in calls] == [1] * len(calls)


@pytest.mark.parametrize("workers", [1, 4])
def test_arrow_stream_release_callback_runs_once_after_producer_error(employee_schema, workers):
    size = 1_050_000 if workers > 1 else 3
    table = employee_table([1] * size, [30] * size, [10.0] * size)

    def batches():
        yield table.to_batches()[0]
        raise RuntimeError("instrumented stream failure")

    reader = pa.RecordBatchReader.from_batches(table.schema, batches())
    exported = reader.__arrow_c_stream__()
    calls, callback = _count_arrow_capsule_release(
        exported, b"arrow_array_stream", _CArrowArrayStream
    )
    records, wrapped_next = _count_arrow_stream_batch_releases(exported)

    class StreamOnly:
        def __arrow_c_stream__(self, requested_schema=None):
            return exported

    source = StreamOnly()
    with pytest.raises(ProducerError, match="instrumented stream failure"):
        employee_schema.validate_many(source, workers=workers)
    assert calls == [1]
    assert [count for count, _ in records] == [[1]]

    del source, exported, reader, table, callback, wrapped_next
    gc.collect()
    assert calls == [1]


def _count_arrow_stream_batch_releases(exported):
    """Count releases of each live array returned by a valid stream."""
    get_pointer = ctypes.pythonapi.PyCapsule_GetPointer
    get_pointer.argtypes = [ctypes.py_object, ctypes.c_char_p]
    get_pointer.restype = ctypes.c_void_p
    raw_stream = _CArrowArrayStream.from_address(get_pointer(exported, b"arrow_array_stream"))
    get_next_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
    release_type = ctypes.CFUNCTYPE(None, ctypes.c_void_p)
    original_get_next = get_next_type(raw_stream.get_next)
    records = []

    def count_next(stream, out):
        status = original_get_next(stream, out)
        raw = _CArrowArray.from_address(out)
        if status == 0 and raw.release:
            original_release = release_type(raw.release)
            count = [0]

            def release(address):
                count[0] += 1
                original_release(address)

            wrapper = release_type(release)
            records.append((count, wrapper))
            raw.release = ctypes.cast(wrapper, ctypes.c_void_p).value
        return status

    wrapped_next = get_next_type(count_next)
    raw_stream.get_next = ctypes.cast(wrapped_next, ctypes.c_void_p).value
    return records, wrapped_next


@pytest.mark.parametrize("limit,expected_pulls,producer_fails", [(0, 1, False), (1, 2, False), (1, 2, True), (2, 3, False)])
def test_arrow_limit_probe_releases_stream_and_every_returned_batch_once(
    employee_schema, limit, expected_pulls, producer_fails
):
    from licanius import LimitExceededError

    table = employee_table()
    batch = table.to_batches()[0]
    empty = batch.slice(0, 0)
    pulls = []

    def batches():
        pulls.append("empty")
        yield empty
        pulls.append("second")
        if producer_fails:
            raise RuntimeError("probe failure")
        yield batch
        pulls.append("third")
        yield batch
        raise AssertionError("source drained after limit probe")

    reader = pa.RecordBatchReader.from_batches(batch.schema, batches())
    exported = reader.__arrow_c_stream__()
    stream_calls, stream_callback = _count_arrow_capsule_release(
        exported, b"arrow_array_stream", _CArrowArrayStream
    )
    records, wrapped_next = _count_arrow_stream_batch_releases(exported)

    class StreamOnly:
        def __arrow_c_stream__(self, requested_schema=None):
            return exported

    if producer_fails:
        with pytest.raises(ProducerError):
            employee_schema.validate_many(StreamOnly(), max_batches=limit)
    else:
        with pytest.raises(LimitExceededError):
            employee_schema.validate_many(StreamOnly(), max_batches=limit)
    assert len(pulls) == expected_pulls
    assert stream_calls == [1]
    assert len(records) == expected_pulls - int(producer_fails)
    assert all(count == [1] for count, _ in records)
    # Retain ctypes callback objects until the owned Arrow stream was released.
    assert stream_callback and wrapped_next


@pytest.mark.parametrize("max_batches", [None, 1])
def test_arrow_stream_rejects_null_record_roots_and_releases_owner(max_batches):
    from licanius import LimitExceededError, UnsupportedInputError

    class Event(ValidationModel):
        id: UInt64

    values = pa.array([10, 11, 12], type=pa.uint64())
    valid = pa.StructArray.from_arrays([values], names=["id"])
    masked = pa.StructArray.from_arrays(
        [values], names=["id"], mask=pa.array([False, True, False])
    ).slice(1, 2)
    schema = Event.compile()
    assert schema.validate_many(pa.chunked_array([valid])).rows_examined == len(valid)
    exported = pa.chunked_array([valid, masked]).__arrow_c_stream__()
    calls, release_callback = _count_arrow_capsule_release(
        exported, b"arrow_array_stream", _CArrowArrayStream
    )
    records, wrapped_next = _count_arrow_stream_batch_releases(exported)

    class StreamOnly:
        def __arrow_c_stream__(self):
            return exported

    if max_batches is None:
        with pytest.raises(UnsupportedInputError, match="record root may not contain null rows"):
            schema.validate_many(StreamOnly())
    else:
        with pytest.raises(LimitExceededError):
            schema.validate_many(StreamOnly(), max_batches=max_batches)
    assert calls == [1]
    assert [count for count, _ in records] == [[1], [1]]
    assert release_callback and wrapped_next


def test_native_arrow_scan_observes_interrupt_and_releases_owner(employee_schema):
    import _thread
    import sys
    from threading import Event, Thread

    size = 1_300_000
    batch = employee_table([1] * size, [30] * size, [10.0] * size).to_batches()[0]
    exported = batch.__arrow_c_array__()
    calls, release_callback = _count_arrow_capsule_release(exported[1], b"arrow_array", _CArrowArray)
    exported_to_native = Event()
    ready = Event()

    class ArrayOnly:
        def __arrow_c_array__(self):
            exported_to_native.set()
            return exported

    def interrupt():
        ready.set()
        if exported_to_native.wait(timeout=5):
            _thread.interrupt_main()

    thread = Thread(target=interrupt)
    switch_interval = sys.getswitchinterval()
    try:
        # Keep the exporter and native import on the same Python timeslice.
        # The waiting thread can run when the scan releases the GIL.
        sys.setswitchinterval(10.0)
        thread.start()
        assert ready.wait(timeout=5)
        returned = False
        with pytest.raises(KeyboardInterrupt):
            employee_schema.validate_many(ArrayOnly(), workers=4, summarize=True)
            returned = True
            thread.join(timeout=5)
        assert not returned
    finally:
        sys.setswitchinterval(switch_interval)
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert calls == [1]
    assert release_callback
