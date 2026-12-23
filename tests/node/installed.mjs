import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { Worker } from 'node:worker_threads';

import * as arrow from 'apache-arrow';
import { field, defineModel, ValidationModel, loadContract, LicaniusError } from 'licanius';

const fixtureDirectory = process.argv[2];
const fixture = name => readFileSync(join(fixtureDirectory, name));
const published = JSON.parse(fixture('manifest.json'));
const extra = JSON.parse(fixture('extra.json'));
const hash = value => createHash('sha256').update(value).digest('hex');
const coordinates = report => report.errors.map(({ row, path, code }) => [row, path, code]);
const expected = findings => findings.map(([row, path, code]) => [BigInt(row), path, code]);
const code = (error, value) => error instanceof LicaniusError && error.code === value;

const artifact = fixture(published.artifact.path);
assert.equal(hash(artifact), published.artifact.sha256);
const contract = loadContract(artifact, { limits: { maxArtifactBytes: artifact.length } });
assert.equal(contract.modelName, 'Order');
assert(Object.isFrozen(contract));

const fields = {
  order_id: { type: 'uint64', eq: 9007199254740993n },
  note: { type: 'utf8', nullable: true },
  items: { type: 'list', item: { type: 'struct', fields: { quantity: { type: 'int64', gt: 0n } } } },
};
const authored = defineModel('Order', fields);
assert.equal(authored.modelName, 'Order');
assert(Object.isFrozen(authored));
fields.order_id.eq = 0n;
fields.items.item.fields.quantity.gt = 10n;

for (const sample of published.cases) {
  const input = fixture(sample.path);
  const padded = Buffer.concat([Buffer.from([10, 20]), input, Buffer.from([30, 40])]);
  const inputView = padded.subarray(2, padded.length - 2);
  assert.equal(hash(inputView), sample.sha256);
  const table = arrow.tableFromIPC(inputView);
  assert.deepEqual(table.batches.map(batch => batch.numRows), sample.batches);
  for (const maxErrors of published.caps) {
    for (const report of [
      contract.validateIpc(inputView, { maxErrors, summarize: true }),
      contract.validateTable(table, { maxErrors, summarize: true }),
      authored.validateIpc(inputView, { maxErrors, summarize: true }),
      authored.validateTable(table, { maxErrors, summarize: true }),
    ]) {
      assert.equal(report.operation, 'validate');
      assert.equal(report.stage, 'data');
      assert.equal(report.status, sample.findings.length ? 'invalid' : 'valid');
      assert.equal(report.rowsExamined, BigInt(sample.batches.reduce((sum, size) => sum + size, 0)));
      assert.equal(report.errorCount, BigInt(sample.findings.length));
      assert.equal(report.truncated, sample.findings.length > maxErrors);
      assert.deepEqual(coordinates(report), expected(sample.findings.slice(0, maxErrors)));
      assert.equal(report.failureSummary.reduce((count, item) => count + item.count, 0n), report.errorCount);
      assert(Object.isFrozen(report) && Object.isFrozen(report.errors));
      assert(report.errors.every(issue => Object.isFrozen(issue) && Object.isFrozen(issue.path)));
    }
  }
  assert.equal(hash(inputView), sample.sha256);
}

for (const sample of extra) {
  const compiled = loadContract(fixture(sample.name + '.json'));
  const input = fixture(sample.name + '.arrow');
  for (const maxErrors of [0, 1, 100, 101]) {
    const report = compiled.validateIpc(input, { maxErrors, summarize: true });
    assert.equal(report.rowsExamined, BigInt(sample.rows), sample.name);
    assert.equal(report.errorCount, BigInt(sample.findings.length), sample.name);
    assert.deepEqual(coordinates(report), expected(sample.findings.slice(0, maxErrors)), sample.name);
    assert.equal(report.failureSummary.reduce((count, item) => count + item.count, 0n), report.errorCount);
  }
}
const primitive = defineModel('Primitive', {
  flag: { type: 'bool', eq: true },
  i8: { type: 'int8', ge: 0 }, i16: { type: 'int16', ge: 0 },
  i32: { type: 'int32', ge: 0 }, i64: { type: 'int64', ge: 0n },
  u8: { type: 'uint8', ge: 1 }, u16: { type: 'uint16', ge: 1 },
  u32: { type: 'uint32', ge: 1 }, u64: { type: 'uint64', ge: (1n << 64n) - 1n },
  f32: { type: 'float32', eq: 0.5 }, f64: { type: 'float64', eq: -0.5 },
  text: { type: 'utf8', minLength: 2, pattern: '^[éa-z]+$' },
  large: { type: 'largeutf8', startsWith: 'é' },
  blob: { type: 'binary', oneOf: [Uint8Array.of(1, 0).subarray(1), Uint8Array.of(255)] },
  large_blob: { type: 'largebinary', exactLength: 1 },
});
assert.deepEqual(coordinates(primitive.validateIpc(fixture('primitive.arrow'))),
  expected(extra.find(sample => sample.name === 'primitive').findings));

assert.throws(() => field('int32', { get gt() { assert.fail('decorator option getter read'); } }),
  error => code(error, 'invalid_contract'));
assert.throws(() => field('int32')({}, 'legacy'), error => code(error, 'invalid_contract'));
assert.throws(() => field('int32')(undefined, { kind: 'field', name: 'missing_metadata' }),
  error => code(error, 'invalid_contract'));

class OrderId extends ValidationModel {
  static fields = { id: { type: 'uint64', alias: 'order_id', eq: 9007199254740993n } };
  constructor() { super(); assert.fail('constructed an instance'); }
}
class Derived extends OrderId {}
const byId = Derived.compile({ extra: 'ignore' });
assert.equal(byId.modelName, 'Derived');
assert.deepEqual(coordinates(byId.validateIpc(fixture('invalid.arrow'))),
  [[1n, ['id'], 'not_equal'], [3n, ['id'], 'not_equal']]);
assert.equal(OrderId.compile().validateIpc(fixture('valid.arrow')).stage, 'metadata');
class Getter extends ValidationModel {
  static get fields() { assert.fail('read static getter'); }
}
assert.throws(() => Getter.compile(), error => code(error, 'invalid_contract'));
const cycle = { type: 'list' };
cycle.item = cycle;
for (const bad of [
  {}, { value: cycle }, { value: 'number' }, { value: { type: 'uint64', eq: 9007199254740992 } },
  { value: { type: 'int8', ge: 128 } }, { value: { type: 'uint64', eq: -1n } },
  { value: { type: 'float32', eq: 0.1 } }, { value: { type: 'int64', gt: 1n, le: 1n } },
  { value: { type: 'bool', eq: 1 } }, { value: { type: 'utf8', optional: true } },
  { value: { type: 'int32', oneOf: [, 2] } }, { value: { type: 'list', item: { type: 'bool', alias: 'x' } } },
  { value: { type: 'utf8', startsWith: '\ud800' } }, { value: { type: 'utf8', alias: 'a' }, a: 'bool' },
  { get value() { assert.fail('getter read'); } }, { value: { type: 'int8', get eq() { assert.fail('getter read'); } } },
  new Proxy({}, { ownKeys() { assert.fail('proxy read'); } }),
]) assert.throws(() => defineModel('Invalid', bad), error => code(error, 'invalid_contract'));
assert.throws(() => defineModel('Invalid', fields, { extra: true }), error => code(error, 'invalid_options'));
const shared = { type: 'struct', fields: { value: 'bool' } };
const reused = { first: shared, second: shared };
assert.throws(() => defineModel('Pair', reused, { limits: { maxFields: 3 } }), error => code(error, 'limit_exceeded'));
assert.equal(defineModel('Pair', reused, { limits: { maxFields: 4 } }).modelName, 'Pair');
for (const key of ['maxArtifactBytes', 'maxDepth', 'maxMetadataBytes', 'maxWorkspaceBytes']) {
  const compile = limit => defineModel('Pair', reused, { limits: { [key]: limit } });
  let low = 0, high = 1024 * 1024;
  const failure = key === 'maxWorkspaceBytes' ? 'memory_budget' : 'limit_exceeded';
  while (high - low > 1) {
    const middle = Math.floor((high + low) / 2);
    try { compile(middle); high = middle; }
    catch (error) { assert(code(error, failure)); low = middle; }
  }
  assert.throws(() => compile(high - 1), error => code(error, failure));
  assert.equal(compile(high).modelName, 'Pair');
}

const rules = loadContract(fixture('rules.json')).validateIpc(fixture('rules.arrow'));
assert.deepEqual(rules.errors.map(({ scope, ruleId }) => [scope, ruleId]), [['row', 'less'], ['dataset', 'ordered']]);
const decimal = loadContract(fixture('exact.json'));
assert.equal(decimal.validateTable(null).unsupported.feature, 'arrow_js_layout');

const invalid = fixture('invalid.arrow');
const measured = contract.validateIpc(invalid);
assert.equal(contract.validateIpc(invalid, { memoryBudgetBytes: measured.managedBytes }).errorCount, 3n);
assert.throws(() => contract.validateIpc(invalid, { memoryBudgetBytes: measured.managedBytes - 1 }), error => code(error, 'memory_budget'));
assert.equal(contract.validateIpc(invalid, { maxIpcBytes: invalid.length }).errorCount, 3n);
assert.throws(() => contract.validateIpc(invalid, { maxIpcBytes: invalid.length - 1 }), error => code(error, 'limit_exceeded'));
assert.throws(() => contract.validateIpc(invalid, { maxBatches: 1 }), error => code(error, 'limit_exceeded'));
assert.throws(() => contract.validateTable(arrow.tableFromIPC(invalid), { maxIpcBytes: 1 }), error => code(error, 'limit_exceeded'));

for (const input of [
  invalid.subarray(0, invalid.length - 1),
  Buffer.concat([invalid, invalid]),
  Buffer.concat([invalid, Buffer.from([0])]),
]) {
  assert.throws(() => contract.validateIpc(input), error => code(error, 'invalid_ipc'));
}
assert.throws(() => contract.validateIpc(new Uint8Array(new SharedArrayBuffer(16))), error => code(error, 'unsupported_backing'));
assert.throws(() => contract.validateIpc(new Uint8Array(new ArrayBuffer(16, { maxByteLength: 32 }))), error => code(error, 'unsupported_backing'));
const detached = new Uint8Array(16);
structuredClone(detached.buffer, { transfer: [detached.buffer] });
assert.throws(() => contract.validateIpc(detached), error => code(error, 'unsupported_backing'));

for (const value of [true, -1, NaN, 1.1, 2 ** 53, 2 ** 32]) {
  assert.throws(() => contract.validateIpc(invalid, { maxErrors: value }), error => code(error, 'invalid_options'));
}
assert.throws(() => contract.validateIpc(invalid, { get maxErrors() { assert.fail('getter read'); } }),
  error => code(error, 'invalid_options'));
assert.throws(() => loadContract(artifact, { limits: { maxArtifactBytes: artifact.length - 1 } }), error => code(error, 'limit_exceeded'));
assert.throws(() => loadContract(artifact, { limits: { maxFields: 1 } }), error => code(error, 'limit_exceeded'));
assert.throws(() => loadContract(artifact, { limits: { maxDepth: 1 } }), error => code(error, 'limit_exceeded'));
assert.throws(() => loadContract(artifact, { limits: { maxWorkspaceBytes: 1 } }), error => code(error, 'memory_budget'));
assert.throws(() => loadContract(Buffer.from('{"version":1,"v\\u0065rsion":1}')), error => code(error, 'invalid_contract'));
const updateContract = mutator => {
  const parsed = JSON.parse(artifact);
  mutator(parsed);
  return Buffer.from(JSON.stringify(parsed));
};
assert.throws(() => loadContract(updateContract(value => { value.version = 2; })),
  error => code(error, 'unsupported_contract_version'));
assert.throws(() => loadContract(updateContract(value => { value.root.fields[0].rules[0].kind = 'unknown'; })),
  error => code(error, 'invalid_contract'));

const flat = loadContract(updateContract(value => { value.root.fields = [value.root.fields[0]]; }));
const original = arrow.makeTable({ order_id: BigUint64Array.of(0n, 9007199254740993n, 9007199254740994n) });
const sliced = original.slice(1);
const slicedValues = [...sliced.getChild('order_id')];
const sliceReport = flat.validateTable(sliced);
assert.deepEqual(coordinates(sliceReport), [[1n, ['order_id'], 'not_equal']]);
assert.deepEqual([...sliced.getChild('order_id')], slicedValues);
assert.equal(flat.validateTable(new arrow.Table(original.schema, [])).rowsExamined, 0n);

const wrong = arrow.makeTable({ order_id: BigInt64Array.of(0n) });
const metadata = flat.validateTable(wrong, { maxErrors: 0, summarize: true });
assert.equal(metadata.stage, 'metadata');
assert.equal(metadata.rowsExamined, 0n);
assert.equal(metadata.errorCount, 1n);
assert.deepEqual(metadata.errors, []);
assert.equal(metadata.failureSummary[0].code, 'physical_type');

const table = arrow.tableFromIPC(invalid);
const nestedSlice = table.slice(1, 4);
const notes = nestedSlice.batches.map(batch => batch.data.children[1]);
const nullCounts = notes.map(note => note._nullCount);
const batchKeys = nestedSlice.batches.map(batch => Reflect.ownKeys(batch));
assert.deepEqual(coordinates(contract.validateTable(nestedSlice)),
  [[0n, ['order_id'], 'not_equal'], [1n, ['items', 0, 'quantity'], 'lower_bound'], [2n, ['order_id'], 'not_equal']]);
assert.deepEqual(notes.map(note => note._nullCount), nullCounts);
assert.deepEqual(nestedSlice.batches.map(batch => Reflect.ownKeys(batch)), batchKeys);
assert.throws(() => flat.validateTable({ schema: table.schema, batches: table.batches }), error => code(error, 'unsupported_table'));
assert.throws(() => contract.validateIpc(arrow.tableToIPC(table, 'file')), error => code(error, 'unsupported_ipc_transport'));

const hostile = '\u0001'.repeat(5000);
const longName = loadContract(updateContract(value => {
  value.root.fields = [{ ...value.root.fields[0], name: hostile, alias: 'order_id' }];
}));
const longIssue = longName.validateTable(original).errors[0];
assert(longIssue.pathTruncated);
assert(longIssue.path[0].length * 6 + 7 <= 256);
assert(Buffer.byteLength(longIssue.field) <= 256);

// Arrow JS can produce both legacy calendar intervals that PyArrow 23
// cannot construct. Use its IPC writer directly for these independent cases.
const intervalContract = loadContract(updateContract(value => {
  const intervalField = (name, kind, component) => ({
    name, alias: null, accept: [], allow_name: false, nullable: false,
    type: { kind },
    rules: [{ kind: 'component', name: component,
      rule: { kind: 'ge', value: { kind: 'i64', value: '0' } } }],
  });
  value.root.fields = [
    intervalField('month', 'yearmonthinterval', 'months'),
    intervalField('day', 'daytimeinterval', 'days'),
  ];
}));
const legacyIntervals = new arrow.Table({
  month: arrow.makeVector(arrow.makeData({ type: new arrow.IntervalYearMonth(), data: Int32Array.of(2, -1), length: 2 })),
  day: arrow.makeVector(arrow.makeData({ type: new arrow.IntervalDayTime(), data: Int32Array.of(2, 9, -1, 0), length: 2 })),
});
const legacy = intervalContract.validateIpc(arrow.tableToIPC(legacyIntervals, 'stream'));
assert.deepEqual(coordinates(legacy), [[1n, ['month'], 'lower_bound'], [1n, ['day'], 'lower_bound']]);
assert.deepEqual(legacy.errors.map(issue => issue.component), ['months', 'days']);

const projection = loadContract(updateContract(value => {
  value.root.extra = 'ignore';
  value.root.fields = [value.root.fields[0]];
}));
assert.equal(projection.validateTable(arrow.makeTable({
  order_id: BigUint64Array.of(9007199254740993n),
  unused: Uint32Array.of(42),
})).valid, true);

// Fixed-seed truncation coverage exercises frame, schema and late-body exits.
let seed = 150015;
for (let iteration = 0; iteration < 64; iteration++) {
  seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
  assert.throws(() => contract.validateIpc(invalid.subarray(0, seed % invalid.length)),
    error => code(error, 'invalid_ipc') || code(error, 'unsupported_ipc_version'));
}

const task = new Worker(new URL('./worker.mjs', import.meta.url), {
  workerData: { artifact, input: invalid },
});
await new Promise((resolve, reject) => {
  task.once('message', value => { assert.equal(value, 3n); resolve(); });
  task.once('error', reject);
  task.once('exit', status => { if (status !== 0) reject(new Error(`Worker exited with ${status}`)); });
});
assert.equal(contract.validateIpc(invalid).errorCount, 3n);
console.log('Verified installed IPC, Arrow JS, limits, diagnostics, ownership and worker isolation');
