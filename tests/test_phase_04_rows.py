"""Phase 0.4 Python-row behavior without an Arrow producer dependency."""

from _legacy import legacy
from typing import Annotated

from licanius import Alias as Column, Int32, Nullable, Range, UInt64
from licanius_arrow import Dictionary, RunEndEncoded, Model as ValidationModel


def test_storage_markers_preserve_strict_and_coercing_row_rules():
    class Row(ValidationModel):
        value: Annotated[int, Range(2, 5), Dictionary(UInt64), Column("Value")]
        score: Annotated[float, Nullable(), RunEndEncoded(Int32)]

    schema = Row.compile()
    row = {"Value": 3, "score": None}
    assert legacy(schema).validate_row(row).valid
    assert legacy(schema).validate_rows(iter([row])).valid
    assert not legacy(schema).validate_row({"Value": "3", "score": None}).valid
    report, normalized = legacy(schema).coerce_rows([{"Value": "3", "score": None}])
    assert report.valid and normalized == [row]
    for mode in ("rows", "rows_coerce", "rows_output"):
        assert "dictionary_cache" not in dict(legacy(schema).estimate_workspace(mode=mode).categories)
