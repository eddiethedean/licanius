"""Phase 0.4 Python-row behavior without an Arrow producer dependency."""

import licanius as lc
from typing import Annotated

from licanius import Alias, Int32, Nullable, Range, UInt64
from licanius.arrow import Dictionary, RunEndEncoded, Model as ValidationModel


def test_storage_markers_preserve_strict_and_coercing_row_rules():
    class Row(ValidationModel):
        value: Annotated[int, Range(2, 5), Dictionary(UInt64), Alias("Value")]
        score: Annotated[float, Nullable(), RunEndEncoded(Int32)]

    schema = Row.compile()
    row = {"Value": 3, "score": None}
    assert lc.records.read_one(row).validate(schema).valid
    assert lc.records.read(iter([row])).validate(schema).valid
    assert not lc.records.read_one({'Value': '3', 'score': None}).validate(schema).valid
    report, normalized = lc.records.read([{'Value': '3', 'score': None}]).normalize(schema, coerce=True, names='alias')
    assert report.valid and normalized == [row]
    for operation, coerce in (("validate", False), ("validate", True), ("normalize", True)):
        assert "dictionary_cache" not in dict(
            lc.records.read([]).estimate_workspace(schema, operation=operation, coerce=coerce).categories
        )
