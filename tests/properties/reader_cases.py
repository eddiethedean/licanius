import licanius as lc
from hypothesis import strategies as st


class Positive(lc.ValidationModel):
    x = lc.Int64().where(lc.Gt(0))


values_strategy = st.lists(st.integers(-5, 5), max_size=16)
caps = st.integers(0, 20)


def check_report(reader, values, cap):
    report, output = reader.normalize(Positive, options=lc.ValidationOptions(max_errors=cap))
    failures = [(i, "x", "lower_bound") for i, value in enumerate(values) if value <= 0]
    assert report.error_count == len(failures)
    assert [(e.row, e.field, e.code) for e in report.errors] == failures[:cap]
    assert (output is None) == bool(failures)
    return output
