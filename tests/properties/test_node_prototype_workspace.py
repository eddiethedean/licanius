"""Workspace parity for the optional cross-language benchmark addon."""

import os
from pathlib import Path
import shutil
import subprocess

from hypothesis import given, settings, strategies as st
import pytest


@settings(max_examples=16, deadline=None)
@given(st.integers(1, 8), st.integers(0, 100), st.integers(1, 4))
def test_node_budget_preflight_matches_execution(fields, cap, workers):
    addon = os.environ.get("LICANIUS_NODE_PROTOTYPE_ADDON")
    if addon is None or shutil.which("node") is None:
        pytest.skip("set LICANIUS_NODE_PROTOTYPE_ADDON to run the Node benchmark property")
    benchmark = Path(__file__).resolve().parents[2] / "benchmarks" / "cross_language"
    result = subprocess.run(
        ["node", "--input-type=module", "--eval", """
import assert from "node:assert/strict";
import { tableFromArrays } from "apache-arrow";
import { loadPrototype } from "./node_prototype/prototype.mjs";
const [addon, width, cap, workers] = process.argv.slice(1);
const fields = Array.from({ length: Number(width) }, (_, i) => ({
  name: "field" + i, kind: "uint64",
}));
const table = tableFromArrays(Object.fromEntries(fields.map(({ name }) => [name, BigUint64Array.of(1n)])));
const validator = loadPrototype(addon).compile(fields);
const options = { maxErrors: Number(cap), workers: Number(workers) };
const report = validator.validateTable(table, options);
assert.equal(validator.validateTable(table, { ...options, memoryBudget: report.managedBytes }).rowsExamined, 1);
const guarded = new Proxy(table, {
  get() { throw new Error("table accessed before the budget check"); },
});
assert.throws(() => validator.validateTable(guarded, {
  ...options, memoryBudget: report.managedBytes - 1,
}), /workspace/);
""", str(Path(addon).resolve()), str(fields), str(cap), str(workers)],
        cwd=benchmark, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
