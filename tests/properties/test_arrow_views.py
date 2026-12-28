"""Cross-check physical Arrow slices against independent value and bit oracles."""

import struct
from typing import Annotated

from hypothesis import given, strategies as st
import licanius as lc
import licanius.arrow as arrow
import pyarrow as pa
from report_checks import check_paths, check_summary


class Row(arrow.Model):
    half: Annotated[arrow.Float16, lc.Ge(0)]
    text: Annotated[arrow.Utf8View | None, lc.MaxLength(6)]
    blob: Annotated[arrow.BinaryView | None, lc.MaxLength(12)]


@given(
    rows=st.lists(st.tuples(
        st.integers(0, 65535),
        st.none() | st.text(alphabet="aé漢🌍\0", max_size=20),
        st.none() | st.binary(max_size=24),
    ), max_size=32),
    offset=st.integers(0, 15),
    cap=st.integers(0, 20),
)
def test_view_slices_and_half_bits(rows, offset, cap):
    padded = [(0xffff, None, None)] * offset + rows + [(0x8000, "z" * 13, b"x" * 13)]
    words, strings, blobs = zip(*padded)
    bits = struct.pack(f"<{len(words)}H", *words)
    batch = pa.record_batch({
        "half": pa.Array.from_buffers(pa.float16(), len(words), [None, pa.py_buffer(bits)]),
        "text": pa.array(strings, pa.string_view()),
        "blob": pa.array(blobs, pa.binary_view()),
    }).slice(offset, len(rows))
    expected, groups = [], []

    def fail(i, column, code):
        expected.append((i, (batch.schema.names[column],), code, None))
        groups.append((column, code))

    for i, (word, text, blob) in enumerate(rows):
        if word & 0x7c00 == 0x7c00:
            fail(i, 0, "non_finite")
        elif word > 0x8000:
            fail(i, 0, "lower_bound")
        if text is not None and len(text) > 6:
            fail(i, 1, "max_length")
        if blob is not None and len(blob) > 12:
            fail(i, 2, "max_length")

    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    mid = len(rows) // 2
    for source in (batch, pa.Table.from_batches([batch.slice(0, mid), batch.slice(mid)])):
        report = arrow.read(source, workers=2).validate(Row, options=options)
        check_paths(report, expected, len(rows), cap, summarize=True)
        check_summary(report, groups)
