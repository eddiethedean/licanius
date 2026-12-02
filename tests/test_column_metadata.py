from typing import Annotated

import pytest

from licanius import Column, SchemaError, UInt64, ValidationModel


class Name(str):
    pass


def model_for(annotation):
    return type("Event", (ValidationModel,), {"__annotations__": {"id": annotation}})


@pytest.mark.parametrize("invalid_first", [False, True])
def test_annotated_cache_keeps_exact_and_subclass_column_names_distinct(invalid_first):
    name = f"customer_reference_{invalid_first}"
    good = Column(name)
    bad = Column(Name(name))
    first, second = (bad, good) if invalid_first else (good, bad)
    first_annotation = Annotated[UInt64, first]
    second_annotation = Annotated[UInt64, second]
    assert first_annotation is not second_annotation

    valid, invalid = (second_annotation, first_annotation) if invalid_first else (first_annotation, second_annotation)
    assert model_for(valid).compile().validate_row({name: 1}).valid
    with pytest.raises(SchemaError, match="nonempty exact str"):
        model_for(invalid).compile()


def test_every_repeated_column_mapping_requires_an_exact_string():
    class NonExactName(str):
        def __eq__(self, other):
            raise AssertionError("invalid name reached an equality check")

        def __hash__(self):
            raise AssertionError("invalid name reached a hash check")

    name = "employee_reference"
    good = Column(name)
    bad = Column(NonExactName(name))
    with pytest.raises(SchemaError, match="nonempty exact str"):
        model_for(Annotated[UInt64, good, bad]).compile()
    assert model_for(Annotated[UInt64, good, Column(name)]).compile().validate_row({name: 1}).valid
