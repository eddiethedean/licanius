"""Phase 0.4 Python-row behavior without an Arrow producer dependency."""

from typing import Annotated

from licanius import Column, Dictionary, Int32, Nullable, Range, RunEndEncoded, UInt64, ValidationModel


def test_storage_markers_preserve_strict_and_coercing_row_rules():
    class Row(ValidationModel):
        value: Annotated[int, Range(2, 5), Dictionary(UInt64), Column("Value")]
        score: Annotated[float, Nullable(), RunEndEncoded(Int32)]

    schema = Row.compile()
    row = {"Value": 3, "score": None}
    assert schema.validate_row(row).valid
    assert schema.validate_rows(iter([row])).valid
    assert not schema.validate_row({"Value": "3", "score": None}).valid
    report, normalized = schema.coerce_rows([{"Value": "3", "score": None}])
    assert report.valid and normalized == [row]
    for mode in ("rows", "rows_coerce", "rows_output"):
        assert "dictionary_cache" not in dict(schema.estimate_workspace(mode=mode).categories)
