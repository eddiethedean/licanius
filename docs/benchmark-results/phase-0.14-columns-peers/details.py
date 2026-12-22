"""Compute total failed cells and up to 100 ordered diagnostics for numeric fixtures."""
import math
from operator import itemgetter


def detailed_setup(engine, defaults, setup):
    # These constants are shared with the model. Expected results come from
    # the independent fixture generator in the worker.
    from __main__ import FIELDS, LIMITS, CAP, Outcome
    if engine in {"columns", "records", "arrow"}:
        return setup(engine, CAP, defaults)

    def finish(count, candidates):
        candidates.sort(key=itemgetter(0, 1))
        return Outcome(count == 0, count, tuple(
            (row, FIELDS[field], code) for row, field, code in candidates[:CAP]))

    def reason(value, lo):
        if value is None:
            return "null_not_allowed"
        if not math.isfinite(value):
            return "non_finite"
        return "lower_bound" if value < lo else "upper_bound"

    if engine == "stdlib":
        def run(data):
            count = 0
            prefix = []
            for field, (key, (lo, hi)) in enumerate(zip(FIELDS, LIMITS)):
                retained = 0
                for row, value in enumerate(data[key]):
                    if value is None or not lo <= value <= hi:
                        count += 1
                        if retained < CAP:
                            prefix.append((row, field, reason(value, lo)))
                            retained += 1
            return finish(count, prefix)
    elif engine in {"numpy", "pandas"}:
        import numpy as np
        def run(data):
            count = 0
            prefix = []
            for field, (key, (lo, hi)) in enumerate(zip(FIELDS, LIMITS)):
                if engine == "numpy":
                    values = data[field]
                    failed = ~((values >= lo) & (values <= hi))
                else:
                    values = data[key].to_numpy(copy=False)
                    failed = ~data[key].between(lo, hi).to_numpy()
                hits = int(np.count_nonzero(failed))
                count += hits
                if hits:
                    prefix.extend((int(i), field, reason(values[i], lo))
                                  for i in np.flatnonzero(failed)[:CAP])
            return finish(count, prefix)
    elif engine == "pyarrow":
        import pyarrow.compute as pc
        def run(table):
            count = 0
            prefix = []
            for field, (key, (lo, hi)) in enumerate(zip(FIELDS, LIMITS)):
                values = table[key]
                valid = pc.and_(pc.greater_equal(values, lo), pc.less_equal(values, hi))
                failed = pc.invert(pc.fill_null(valid, False))
                hits = pc.sum(failed).as_py()
                count += hits
                if hits:
                    indices = pc.indices_nonzero(failed).slice(0, CAP).to_pylist()
                    prefix.extend((i, field, reason(values[i].as_py(), lo)) for i in indices)
            return finish(count, prefix)
    elif engine == "polars":
        import polars as pl
        errors = [(~pl.col(key).is_between(lo, hi)).fill_null(True) for key, (lo, hi) in zip(FIELDS, LIMITS)]
        locations = [pl.arg_where(mask).implode().alias(key) for key, mask in zip(FIELDS, errors)]
        summary = [pl.col(key).list.len().alias("count_"+key) for key in FIELDS]
        summary += [pl.col(key).list.head(CAP) for key in FIELDS]
        def run(frame):
            result = frame.select(locations).select(summary).row(0)
            count = sum(result[:len(FIELDS)])
            prefix = []
            for field, indices in enumerate(result[len(FIELDS):]):
                if indices:
                    values = frame[FIELDS[field]].gather(indices).to_list()
                    prefix.extend((i, field, reason(v, LIMITS[field][0])) for i, v in zip(indices, values))
            return finish(count, prefix)
    else:
        raise ValueError(engine)
    return run, lambda x: x, True, True
