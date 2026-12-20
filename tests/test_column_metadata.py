import licanius as lc
from typing import Annotated

import pytest

from licanius import Alias, SchemaError, ValidationModel


@pytest.mark.parametrize(("name", "displayed"), [
    ("q" * 4000, "q" * 253 + "…"),
    ("😀" * 1000, "😀" * 63 + "…"),
], ids=["ascii", "multibyte"])
def test_duplicate_alias_diagnostic_is_bounded(name, displayed):
    class Reading(ValidationModel):
        first: Annotated[str, Alias(name)]
        second: Annotated[str, Alias(name)]

    with pytest.raises(SchemaError, match="is reserved by both 'first' and 'second'$") as error:
        Reading.compile()

    message = str(error.value)
    assert repr(displayed) in message
    assert len(message.encode("utf-8")) <= 1024


def test_aliases_that_differ_beyond_display_limit_remain_distinct():
    prefix = "😀" * 1000
    first, second = prefix + "-first", prefix + "-second"

    class Reading(ValidationModel):
        value: Annotated[str, Alias(first)]
        other: Annotated[str, Alias(second)]

    schema = Reading.compile()
    assert lc.records.read_one({first: 'one', second: 'two'}).validate(schema).valid
