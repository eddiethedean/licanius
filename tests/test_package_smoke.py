"""Wheel smoke tests that do not require an Arrow producer package."""

from typing import Annotated

import pytest

from licanius import Ge, SchemaError, ValidationModel


def test_installed_wheel_imports_and_compiles_schema():
    class Sample(ValidationModel):
        reading: Annotated[float, Ge(0.0)]

    compiled = Sample.compile()
    estimate = compiled.estimate_workspace(max_errors=0)

    assert compiled.fields == ("reading",)
    assert estimate.required_bytes > 0
    assert estimate.estimate == "exact_for_matching_0_1_schemas"


def test_installed_wheel_rejects_unsupported_schema_type():
    class Unsupported(ValidationModel):
        value: int

    with pytest.raises(SchemaError):
        Unsupported.compile()
