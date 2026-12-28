"""Exercise installed strict traversal from a project with the packed npm addon.

Run with the candidate Python interpreter and an absolute path to this script.
Print raw public-call durations and managed bytes separately for each route.
"""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from typing import Annotated

import licanius as lc
import licanius.arrow as arrow
import pyarrow as pa


class Order(arrow.Model):
    qty: arrow.ListView[Annotated[lc.Int32, lc.Gt(0)]]


NODE = """
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { lc, loadContract } = require('licanius');
const [directory, count] = process.argv.slice(1);
const input = fs.readFileSync(directory + '/input.arrow');
const plan = lc.object({ qty: lc.listView(lc.int32().gt(0)) }).compile({ name: 'Order' });
const bytes = fs.readFileSync(directory + '/order.json');
assert.deepEqual(plan.exportContract(), bytes);
const durations = [];
const options = { workers: 1, maxErrors: 100, memoryBudgetBytes: 67108864 };
let report;
for (let i = -2; i < 7; i++) {
  const start = process.hrtime.bigint();
  report = plan.validateIpc(input, options);
  const elapsed = Number(process.hrtime.bigint() - start);
  assert.equal(report.rowsExamined, BigInt(count));
  assert.equal(report.errorCount, BigInt(count));
  assert.equal(report.errors.length, 100);
  report.errors.forEach(({ row, path, code }, j) => {
    assert.equal(row, BigInt(j));
    assert.deepEqual(path, ['qty', 1 - j % 2]);
    assert.equal(code, 'lower_bound');
  });
  if (i >= 0) durations.push(elapsed);
}
assert.equal(loadContract(bytes).validateIpc(input).errorCount, report.errorCount);
console.log(JSON.stringify({ route: 'ipc', rows: Number(count), node: process.version,
  durations, managed: report.managedBytes, copied: report.copiedIpcBytes }));
"""


def run(path, rows):
    plan = Order.compile()
    (path / "order.json").write_bytes(lc.export_contract(plan))
    batches = []
    for start in range(0, rows, 50_000):
        n = min(rows - start, 50_000)
        values = pa.array([2, 0, 3, 4, 5], pa.int32())
        qty = pa.ListViewArray.from_arrays(([0, 1] * ((n + 1) // 2))[:n], [2] * n, values)
        batches.append(pa.record_batch({"qty": qty}))
    table = pa.Table.from_batches(batches)
    filename = str(path / "input.arrow")
    with pa.ipc.new_stream(filename, table.schema) as writer:
        for batch in batches:
            writer.write_batch(batch)
    slots = sum(len(b.column(0).values) for b in pa.ipc.open_stream(filename))
    expected = [(i, ("qty", 1 - i % 2), "lower_bound") for i in range(100)]
    times = []
    for i in range(-2, 7):
        start = perf_counter_ns()
        report = arrow.read(table, workers=1).validate(plan)
        elapsed = perf_counter_ns() - start
        assert report.rows_examined == report.error_count == rows
        assert [(e.row, e.path, e.code) for e in report.errors] == expected
        if i >= 0:
            times.append(elapsed)
    print(json.dumps(dict(route="stream", pyarrow=pa.__version__, rows=rows, visits=rows * 2,
                          physical_slots=sum(len(b.column(0).values) for b in batches),
                          ipc_slots=slots, durations=times, managed=report.workspace.managed_bytes)), flush=True)
    subprocess.run(["node", "-e", NODE, str(path), str(rows)], check=True)


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        for size in (100_000, 1_000_000, 5_000_000, 50_001):
            run(Path(folder), size)
