from typing import Annotated

import licanius as lc
import pyarrow as pa
import pytest
from hypothesis import example, given, strategies as st


class Flags(lc.ValidationModel):
    enabled: Annotated[lc.Bool | None, lc.Alias("é")]


@given(
    st.lists(st.lists(st.none() | st.booleans(), min_size=1, max_size=18), min_size=1, max_size=6),
    st.sampled_from(["python", "alias"]),
)
@example([[True], [None] * 9, [False]], "alias")
@example([[True] * 9], "python")
def test_arrow_text_budget_includes_schema_chunks_and_optional_bitmaps(chunks, names):
    key = "enabled" if names == "python" else "é"
    charge = 64 + len(key.encode())
    arrays = []
    for chunk in chunks:
        # Each nonempty chunk needs one batch, one array, values and any validity bitmap.
        charge += 128 + ((len(chunk) + 7) // 8) * (1 + (None in chunk))
        arrays.append(pa.array([None if v is None else str(int(v)) for v in chunk], type=pa.string()))
    table = pa.table({"é": pa.chunked_array(arrays)})
    reader = lc.arrow.read(table, text_sources={"enabled": lc.Utf8})
    report, output = reader.normalize(Flags, coerce=True, names=names, max_output_bytes=charge)
    assert report.valid and output.column_names == [key]
    assert [array.to_pylist() for array in output.column(0).chunks] == chunks
    with pytest.raises(lc.LimitExceededError) as failure:
        reader.normalize(Flags, coerce=True, names=names, max_output_bytes=charge - 1)
    assert failure.value.limit_name == "max_output_bytes"


@given(st.integers(1, 450))
@example(338)
def test_benchmark_arrow_reader_counts_all_invalid_cells(size):
    from benchmarks.run_adapter_competitors import build

    data, run, count = build("arrow", "licanius", size, "sparse")
    assert run(data) == count == len(range(37, size, 100))
