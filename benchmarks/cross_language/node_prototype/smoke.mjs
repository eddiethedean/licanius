import assert from "node:assert/strict";
import { resolve } from "node:path";
import { Float64, RecordBatch, Schema, Table, Uint64, tableFromArrays, tableToIPC, vectorFromArray } from "apache-arrow";
import { loadPrototype } from "./prototype.mjs";

const prototype = loadPrototype(resolve(process.argv[2]));
// Exercise budget preflight across schema widths without starting Node per case.
for (let width = 1; width <= 8; width++) {
  const fields = Array.from({ length: width }, (_, i) => ({ name: "field" + i, kind: "uint64" }));
  const plan = prototype.compile(fields);
  const input = tableFromArrays(Object.fromEntries(fields.map(({ name }) => [name, BigUint64Array.of(1n)])));
  const guarded = new Proxy(input, {
    get() { assert.fail("table accessed before budget preflight"); },
  });
  for (const workers of [1, 2, 3, 4]) {
    for (const maxErrors of [0, 1, 37, 100]) {
      const options = { workers, maxErrors };
      const { managedBytes } = plan.validateTable(input, options);
      const exact = plan.validateTable(input, { ...options, memoryBudget: managedBytes });
      assert.equal(exact.rowsExamined, 1);
      assert.equal(exact.errorCount, 0);
      assert.throws(() => plan.validateTable(guarded, {
        ...options, memoryBudget: managedBytes - 1,
      }), /workspace/);
    }
  }
}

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
assert.equal(validator.validateTable(table, { memoryBudget: report.managedBytes }).errorCount, 3);
assert.throws(() => validator.validatePrepared(prepared, { memoryBudget: report.managedBytes - 1 }), /workspace/);
const guardedTable = new Proxy(table, {
  get() { throw new Error("table accessed before the budget check"); },
});
assert.throws(() => validator.validateTable(guardedTable, { memoryBudget: report.managedBytes - 1 }), /workspace/);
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

const framingValidator = prototype.compile([{ name: "id", kind: "uint64" }]);
const markerTable = tableFromArrays({ id: BigUint64Array.of(4294967295n) });
const markedSchema = new Schema(markerTable.schema.fields, new Map([["ARROW:extension:name", "custom.root"]]));
const markedTable = new Table(markedSchema, [new RecordBatch(markedSchema, markerTable.batches[0].data)]);
assert.throws(() => framingValidator.validateTable(markedTable), /root may not be an extension type/);

const markerBody = tableToIPC(markerTable, "stream");
const eos = markerBody.subarray(markerBody.length - 8);
const missingEos = markerBody.subarray(0, markerBody.length - 8);
assert.deepEqual(missingEos.slice(-8), eos);
assert.equal(framingValidator.validateIpc(markerBody).rowsExamined, 1);
assert.throws(() => framingValidator.validateIpc(missingEos), /complete Arrow IPC stream/);
assert.throws(() => framingValidator.prepareIpc(missingEos), /complete Arrow IPC stream/);

const firstLength = new DataView(markerBody.buffer, markerBody.byteOffset).getUint32(4, true);
const schemaEnd = 8 + firstLength;
const schemaOnly = new Uint8Array(schemaEnd + eos.length);
schemaOnly.set(markerBody.subarray(0, schemaEnd));
schemaOnly.set(eos, schemaEnd);
assert.equal(framingValidator.validateIpc(schemaOnly).rowsExamined, 0);
assert.throws(() => framingValidator.validateIpc(schemaOnly.subarray(0, schemaOnly.length - 1)),
  /complete Arrow IPC stream/);
assert.throws(() => framingValidator.validateIpc(markerBody.subarray(0, schemaEnd - 1)),
  /complete Arrow IPC stream/);

const batchFrame = markerBody.subarray(schemaEnd, markerBody.length - eos.length);
function repeatedBatchStream(count, tail = new Uint8Array(0)) {
  const batchEnd = schemaEnd + count * batchFrame.length;
  const stream = new Uint8Array(batchEnd + tail.length + eos.length);
  stream.set(markerBody.subarray(0, schemaEnd));
  for (let index = 0; index < count; index++) {
    stream.set(batchFrame, schemaEnd + index * batchFrame.length);
  }
  stream.set(tail, batchEnd);
  stream.set(eos, batchEnd + tail.length);
  return stream;
}
assert.equal(framingValidator.validateIpc(repeatedBatchStream(4096)).rowsExamined, 4096);
const incompleteFrame = markerBody.subarray(0, 8);
assert.throws(() => framingValidator.validateIpc(repeatedBatchStream(4096, incompleteFrame)),
  /complete Arrow IPC stream/);
const excessWithIncompleteTail = repeatedBatchStream(4097, incompleteFrame);
assert.throws(() => framingValidator.validateIpc(excessWithIncompleteTail), /stream exceeds 4096 batches/);
assert.throws(() => framingValidator.prepareIpc(excessWithIncompleteTail), /stream exceeds 4096 batches/);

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
