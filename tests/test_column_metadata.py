from _legacy import legacy
from dataclasses import dataclass
from typing import Annotated

import pytest

from licanius import Alias as Column, SchemaError, UInt64, ValidationModel


class Name(str):
    pass


@dataclass(frozen=True, slots=True)
class DataclassColumn(Column):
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
    assert legacy(model_for(valid).compile()).validate_row({name: 1}).valid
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
    assert legacy(model_for(Annotated[UInt64, good, Column(name)]).compile()).validate_row({name: 1}).valid


@pytest.mark.parametrize("invalid_first", [False, True])
def test_annotated_cache_cannot_admit_column_subclasses(invalid_first):
    name = f"subclass_reference_{invalid_first}"
    valid = DataclassColumn(name)
    invalid = DataclassColumn(Name(name))
    mappings = (invalid, valid) if invalid_first else (valid, invalid)
    for mapping in mappings:
        annotation = Annotated[UInt64, mapping]
        with pytest.raises(SchemaError, match="unsupported field metadata: DataclassColumn"):
            model_for(annotation).compile()

    assert legacy(model_for(Annotated[UInt64, Column(name)]).compile()).validate_row({name: 1}).valid


@pytest.mark.parametrize("invalid_first", [False, True])
def test_every_repeated_column_mapping_requires_valid_utf8(invalid_first):
    good = Column("external")
    bad = Column("\ud800")
    mappings = (bad, good) if invalid_first else (good, bad)
    with pytest.raises(SchemaError, match="must be valid UTF-8"):
        model_for(Annotated[UInt64, *mappings]).compile()


def test_distinct_valid_column_mappings_conflict():
    with pytest.raises(SchemaError, match="conflicting Column mappings"):
        model_for(Annotated[UInt64, Column("external"), Column("other")]).compile()


@pytest.mark.parametrize(("name", "displayed"), [
    ("q" * 4000, "q" * 253 + "…"),
    ("😀" * 1000, "😀" * 63 + "…"),
], ids=["ascii", "multibyte"])
def test_duplicate_column_name_diagnostic_is_bounded(name, displayed):
    class Reading(ValidationModel):
        first: Annotated[str, Column(name)]
        second: Annotated[str, Column(name)]

    with pytest.raises(SchemaError, match="^duplicate field name: ") as error:
        Reading.compile()

    message = str(error.value)
    rendered_name = message.removeprefix("duplicate field name: ")
    name_bytes = len(rendered_name.encode("utf-8"))
    message_bytes = len(message.encode("utf-8"))
    assert name_bytes <= 256
    assert message_bytes <= 1024
    assert rendered_name == displayed


def test_column_names_that_differ_beyond_display_limit_remain_distinct():
    prefix = "😀" * 1000
    first, second = prefix + "-first", prefix + "-second"

    class Reading(ValidationModel):
        value: Annotated[str, Column(first)]
        other: Annotated[str, Column(second)]

    schema = Reading.compile()
    assert legacy(schema).validate_row({first: "one", second: "two"}).valid
