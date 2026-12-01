"""Wheel smoke tests that do not require an Arrow producer package."""

from typing import Annotated

import pytest

from typing import Annotated

from licanius import Column, Ge, Int8, Int64, UInt8, UInt16, UInt32, UInt64, Float32, Float64, Bool, SchemaError, ValidationModel


def test_installed_wheel_imports_and_compiles_schema():
    class Sample(ValidationModel):
        reading: Annotated[float, Ge(0.0)]

    compiled = Sample.compile()
    estimate = compiled.estimate_workspace(max_errors=0)

    assert compiled.fields == ("reading",)
    assert estimate.required_bytes > 0
    assert estimate.estimate == "exact_for_matching_declared_schemas"


def test_phase_02_fixed_width_schema_and_python_aliases_compile():
    class Numeric(ValidationModel):
        u8: UInt8
        u16: UInt16
        u32: UInt32
        u64: UInt64
        i8: Int8
        i64: Int64
        f32: Float32
        f64: float
        flag: bool

    compiled = Numeric.compile()
    assert compiled.fields == ("u8", "u16", "u32", "u64", "i8", "i64", "f32", "f64", "flag")
    assert Numeric.compile() is compiled
    assert compiled.estimate_workspace().required_bytes > 0


def test_schema_cache_can_be_cleared_without_invalidating_snapshot():
    class Mutable(ValidationModel):
        value: int

    first = Mutable.compile()
    Mutable.__annotations__["value"] = bool
    assert Mutable.compile() is first
    Mutable.clear_schema_cache()
    second = Mutable.compile()
    assert second is not first
    assert first.fields == second.fields == ("value",)


def test_column_mapping_compiles_and_rejects_duplicate_external_names():
    class Mapped(ValidationModel):
        account_id: Annotated[int, Column("Account ID")]

    assert Mapped.compile().fields == ("account_id",)

    class Collision(ValidationModel):
        first: Annotated[int, Column("same")]
        second: Annotated[bool, Column("same")]

    with pytest.raises(SchemaError):
        Collision.compile()


def test_python_rows_strict_validation_and_limits():
    from licanius import LimitExceededError

    class Row(ValidationModel):
        count: int
        active: bool

    schema = Row.compile()
    good = {"count": 2, "active": True}
    report = schema.validate_row(good)
    assert report.valid and report.rows_examined == 1
    invalid = schema.validate_rows([{"count": True, "active": 1}, {}], max_errors=10)
    assert invalid.error_count == 4
    assert [issue.code for issue in invalid.errors] == ["type_mismatch", "type_mismatch", "missing_field", "missing_field"]
    assert schema.validate_rows(iter([good]), max_rows=1).valid
    with pytest.raises(LimitExceededError):
        schema.validate_rows(iter([good, good]), max_rows=1)


def test_optional_row_coercion_returns_copy_on_write_output():
    class Row(ValidationModel):
        count: int
        enabled: bool
        ratio: float

    schema = Row.compile()
    unchanged = [{"count": 1, "enabled": True, "ratio": 1.5}]
    report, output = schema.coerce_rows(unchanged)
    assert report.valid and output is unchanged
    source = [{"count": "2", "enabled": "true", "ratio": "0.5"}]
    report, output = schema.coerce_rows(source)
    assert report.valid
    assert output == [{"count": 2, "enabled": True, "ratio": 0.5}]
    assert output is not source and source[0]["count"] == "2"


def test_row_coercion_rejects_precision_loss_overflow_and_boolean_substitution():
    from licanius import Float32

    class Row(ValidationModel):
        count: int
        weight: Float32
        active: bool

    report = Row.compile().validate_rows(
        [{"count": "9223372036854775808", "weight": "0.1", "active": 1}], coerce=True
    )
    assert [issue.code for issue in report.errors] == ["out_of_range", "precision_loss"]
    report = Row.compile().validate_rows(
        [{"count": True, "weight": float("inf"), "active": "yes"}], coerce=True
    )
    assert [issue.code for issue in report.errors] == ["type_mismatch", "non_finite", "invalid_token"]
