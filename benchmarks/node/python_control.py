"""Time the published Python Arrow reader from the same in-memory IPC bytes."""

import json
from importlib.metadata import version
from pathlib import Path
import sys
from time import perf_counter_ns

from licanius.api import ValidationOptions, load_contract
from licanius.arrow import read
from pyarrow.ipc import open_stream

source = Path(sys.argv[1]).read_bytes()
artifact = Path(sys.argv[2]).read_bytes()

start = perf_counter_ns()
schema = load_contract(artifact)
load_ms = (perf_counter_ns() - start) / 1_000_000
options = ValidationOptions(max_errors=100)
timings = []
for _ in range(4):
    start = perf_counter_ns()
    with open_stream(source) as batches:
        report = read(batches).validate(schema, options=options)
    timings.append((perf_counter_ns() - start) / 1_000_000)
    assert (report.rows_examined, report.error_count) == (1_000_000, 244)
    assert [(issue.row, issue.path, issue.code) for issue in report.errors] == [
        (4096 * (index + 1) - 1, ("items", 0, "quantity"), "lower_bound")
        for index in range(100)
    ]

print(json.dumps({
    "python": sys.version.split()[0],
    "licaniusArrow": version("licanius.arrow"),
    "pyarrow": version("pyarrow"),
    "timingsMs": timings,
    "loadMs": load_ms,
    "inputBytes": len(source),
    "managedBytes": report.workspace.managed_bytes,
}))
