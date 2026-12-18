#!/usr/bin/env python3
"""Probe prepared CPU Arrow columns through pandas and Polars C Stream exports.

Use the installed Phase 0.8 candidate, PyArrow 23.0.1, pandas 3.0.0 and
Polars 1.39.3. The probe checks metadata and value addresses outside timing.
"""

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated
import json

import licanius as lc
import pandas as pd
import polars as pl
import pyarrow as pa
import pyarrow.compute as pc

fixtures = {
    "date32": (date, pa.array([date(2000, 2, 29), None], type=pa.date32())),
    "date64": (lc.Date64, pa.array([date(2000, 2, 29), None], type=pa.date64())),
    "time32_ms": (Annotated[time, lc.Time32("ms")], pa.array([1, None], type=pa.time32("ms"))),
    "time64_ns": (Annotated[time, lc.Time64("ns")], pa.array([1, None], type=pa.time64("ns"))),
    "timestamp_ns_UTC": (Annotated[datetime, lc.Timestamp("ns", "UTC")],
                         pa.array([-1, None], type=pa.timestamp("ns", "UTC"))),
    "duration_ns": (Annotated[timedelta, lc.Duration("ns")], pa.array([-1, None], type=pa.duration("ns"))),
    "month_day_nano": (lc.MonthDayNanoInterval,
                       pa.array([(1, -2, 3), None], type=pa.month_day_nano_interval())),
}
for bits, precision in ((32, 9), (64, 18), (128, 38), (256, 76)):
    marker = getattr(lc, f"Decimal{bits}")
    constructor = getattr(pa, f"decimal{bits}")
    fixtures[f"decimal{bits}"] = (Annotated[Decimal, marker(precision, 2)],
                                   pa.array([Decimal("1.25"), None], type=constructor(precision, 2)))

results = {}
for name, (annotation, column) in fixtures.items():
    table = pa.table({"value": column})
    model = type("Exact", (lc.ValidationModel,), {"__annotations__": {"value": annotation | None}})
    schema = model.compile()
    expected_type = str(column.type)
    assert legacy(schema).validate_many(table).valid
    evidence = {"pyarrow": {"exported": expected_type, "valid": True}}
    for label, frame in (
        ("pandas", lambda: table.to_pandas(types_mapper=pd.ArrowDtype)),
        ("polars", lambda: pl.from_arrow(table)),
    ):
        try:
            producer = frame()
            exported = pa.RecordBatchReader.from_stream(producer).read_all().column(0).chunk(0)
            observed = {
                "array_protocol": hasattr(producer, "__arrow_c_array__"),
                "stream_protocol": hasattr(producer, "__arrow_c_stream__"),
                "exported": str(exported.type),
                "shares_original_values": exported.buffers()[1].address == column.buffers()[1].address,
            }
            try:
                observed["valid"] = legacy(schema).validate_many(producer).valid
            except lc.SchemaMismatchError:
                observed["valid"] = False
                observed["outcome"] = "SchemaMismatchError"
            evidence[label] = observed
        except (TypeError, ValueError, NotImplementedError, pl.exceptions.PolarsError, pl.exceptions.PanicException) as error:
            evidence[label] = {"outcome": type(error).__name__, "message": str(error)[:200]}
    results[name] = evidence

print(json.dumps({
    "versions": {"pyarrow": pa.__version__, "pandas": pd.__version__, "polars": pl.__version__},
    "remainder_kernel_names": [name for name in pc.list_functions() if name in {"mod", "modulo", "remainder"}],
    "routes": results,
}, indent=2))
