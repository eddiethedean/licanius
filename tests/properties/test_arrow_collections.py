"""Expand shared map ranges independently of Arrow's physical representation."""

from typing import Annotated

from hypothesis import given, strategies as st
import licanius as lc
import licanius.arrow as arrow
import pyarrow as pa


EntryList = Annotated[
    arrow.Map[lc.Int32, Annotated[lc.Int32, lc.Gt(0)]],
    arrow.MapOptions(unique_keys=True),
]


class Orders(arrow.Model):
    items: arrow.ListView[EntryList]


@st.composite
def shared_maps(draw):
    pairs = st.tuples(st.integers(0, 3), st.integers(-1, 1))
    maps = draw(st.lists(st.lists(pairs, max_size=8), min_size=1, max_size=8))
    endpoints = st.integers(0, len(maps))
    ranges = draw(st.lists(st.tuples(endpoints, endpoints), min_size=1, max_size=12))
    return maps, [sorted(pair) for pair in ranges]


@given(shared_maps(), st.sampled_from([0, 1, 100, 2000]))
def test_shared_map_occurrences(case, cap):
    maps, ranges = case
    expected = []
    for row, (start, end) in enumerate(ranges):
        for index, entries in enumerate(maps[start:end]):
            for pos, (key, value) in enumerate(entries):
                if any(other == key for other, _ in entries[:pos]):
                    expected.append((row, ("items", index, pos, "key"), "duplicate_key"))
                if value <= 0:
                    expected.append((row, ("items", index, pos, "value"), "lower_bound"))
    child = pa.array(maps, pa.map_(pa.int32(), pa.int32()))
    values = pa.ListViewArray.from_arrays(
        [a for a, _ in ranges], [b - a for a, b in ranges], child,
    )
    report = arrow.read(pa.record_batch({"items": values})).validate(
        Orders, options=lc.ValidationOptions(max_errors=cap),
    )
    assert report.rows_examined == len(ranges)
    assert report.error_count == len(expected)
    assert [(e.row, e.path, e.code) for e in report.errors] == expected[:cap]
