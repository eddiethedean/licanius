import assert from "node:assert/strict";
import { resolve } from "node:path";
import { Float64, Table, Uint64, tableFromArrays, tableToIPC, vectorFromArray } from "apache-arrow";
import { loadPrototype } from "./prototype.mjs";

const prototype = loadPrototype(resolve(process.argv[2]));
const minimum = 9007199254740993n;
const declarations = [
  { name: "id", kind: "uint64", minimum: String(minimum) },
  { name: "score", kind: "float64", minimum: "0", maximum: "100" },
  { name: "active", kind: "bool" },
];
const validator = prototype.compile(declarations);
const first = tableFromArrays({
  id: BigUint64Array.of(minimum, minimum - 1n), score: Float64Array.of(4, 101), active: [true, false],
});
const second = tableFromArrays({
  id: BigUint64Array.of(18446744073709551615n, minimum), score: Float64Array.of(-1, 10), active: [false, true],
});
const table = first.concat(second);
const ipc = tableToIPC(table, "stream");
const originalBytes = ipc.slice();
const prepared = validator.prepareIpc(ipc);
const expected = [
  { row: 1, fieldIndex: 0, code: "lower_bound" },
  { row: 1, fieldIndex: 1, code: "upper_bound" },
  { row: 2, fieldIndex: 1, code: "lower_bound" },
];
for (const cap of [0, 1, 2, 100]) {
  const options = { maxErrors: cap };
  for (const report of [validator.validatePrepared(prepared, options), validator.validateIpc(ipc, options),
    validator.validateTable(table, options)]) {
    assert.equal(report.rowsExamined, 4);
    assert.equal(report.errorCount, 3);
    assert.equal(report.valid, false);
    assert.equal(report.truncated, cap < 3);
    assert.deepEqual(report.errors, expected.slice(0, cap));
  }
}
assert.deepEqual(ipc, originalBytes);

const report = validator.validatePrepared(prepared);
assert.equal(validator.validatePrepared(prepared, { memoryBudget: report.managedBytes }).errorCount, 3);
assert.throws(() => validator.validatePrepared(prepared, { memoryBudget: report.managedBytes - 1 }), /workspace/);
assert.throws(() => validator.validateIpc(ipc, { memoryBudget: 0 }), /workspace/);
assert.throws(() => validator.validateTable(table, { memoryBudget: 0 }), /workspace/);
assert.throws(() => validator.validatePrepared(prepared, { summarize: true }), /prototype options/);
assert.throws(() => validator.validatePrepared(prepared, { maxErrors: 1.5 }), /exact integer/);
assert.throws(() => validator.validatePrepared(prepared, { workers: 0 }), /workers/);
assert.throws(() => validator.validateIpc(ipc.subarray(0, ipc.length - 8)), /complete Arrow IPC stream/);
assert.throws(() => validator.prepareIpc(new Uint8Array(new SharedArrayBuffer(16))), /unshared/);
const trailing = new Uint8Array(ipc.length + 8);
trailing.set(ipc);
trailing.set(ipc.subarray(ipc.length - 8), ipc.length);
assert.throws(() => validator.validateIpc(trailing), /Unexpected EOS/);

// Preparing detaches native storage from the source bytes without mutating the source.
ipc.fill(0);
assert.equal(validator.validatePrepared(prepared).errorCount, 3);

const empty = table.slice(0, 0);
assert.equal(validator.validateTable(empty).rowsExamined, 0);
const wrongSchema = prototype.compile([declarations[1], declarations[0], declarations[2]]);
assert.throws(() => wrongSchema.validateTable(empty), /schema mismatch/);
assert.throws(() => wrongSchema.validatePrepared(prepared), /schema mismatch/);
const wrongType = tableFromArrays({ id: Float64Array.of(1), score: Float64Array.of(0), active: [true] });
assert.throws(() => validator.validateTable(wrongType), /schema|type/);
const unsupported = tableFromArrays({ id: Int32Array.of(1), score: Float64Array.of(0), active: [true] });
assert.throws(() => validator.validateTable(unsupported), /unsupported prototype Arrow layout/);

const nullable = new Table({
  id: vectorFromArray([minimum, minimum, minimum], new Uint64()),
  score: vectorFromArray([null, NaN, 1], new Float64()),
  active: vectorFromArray([true, true, true]),
});
assert.deepEqual(validator.validateTable(nullable).errors.map(finding => finding.row), [0, 1]);
const nullableValidator = prototype.compile([declarations[0], { ...declarations[1], nullable: true }, declarations[2]]);
assert.deepEqual(nullableValidator.validateTable(nullable).errors.map(finding => finding.row), [1]);
console.log("Node prototype checks passed");
