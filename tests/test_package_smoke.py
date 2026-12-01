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
