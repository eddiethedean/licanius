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
