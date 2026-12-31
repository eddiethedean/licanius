import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { once } from 'node:events';
import { Worker } from 'node:worker_threads';

import * as arrow from 'apache-arrow';
import { Message } from 'apache-arrow/fb/message';
import { RecordBatch as WireBatch } from 'apache-arrow/fb/record-batch';
import { ByteBuffer } from 'flatbuffers';
import { lc, loadContract, LicaniusError } from 'licanius';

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

const Id = lc.uint64().eq(9007199254740993n);
const LineItem = lc.object({ quantity: lc.int64().positive() });
const fields = { order_id: Id, note: lc.string().nullable(), items: lc.list(LineItem) };
const Order = lc.object(fields);
fields.order_id = lc.uint64().eq(0n);
delete fields.items;
const authored = Order.compile({ name: 'Order' });
assert.equal(authored.modelName, 'Order');
for (const schema of [lc, Id, LineItem, Order, authored]) assert(Object.isFrozen(schema));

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
      Order.validateIpc(inputView, { maxErrors, summarize: true }),
      Order.validateTable(table, { maxErrors, summarize: true }),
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
const blob = Uint8Array.of(1, 0);
const members = [blob.subarray(1), Uint8Array.of(255)];
const allowed = lc.binary().oneOf(members);
blob[1] = 42;
members.length = 0;
const primitive = lc.object({
  flag: lc.boolean().eq(true),
  i8: lc.int8().nonnegative(), i16: lc.int16().ge(0),
  i32: lc.int32().ge(0), i64: lc.int64().ge(0n),
  u8: lc.uint8().ge(1), u16: lc.uint16().ge(1),
  u32: lc.uint32().ge(1), u64: lc.uint64().ge((1n << 64n) - 1n),
  f32: lc.float32().eq(0.5), f64: lc.float64().eq(-0.5),
  text: lc.string().minLength(2).pattern('^[éa-z]+$'),
  large: lc.largeString().startsWith('é'),
  blob: allowed,
  large_blob: lc.largeBinary().exactLength(1),
});
assert.deepEqual(coordinates(primitive.validateIpc(fixture('primitive.arrow'))),
  expected(extra.find(sample => sample.name === 'primitive').findings));

const byId = lc.object({ id: Id.alias('order_id') });
const defaultPlan = byId.compile();
assert.equal(defaultPlan, byId.compile());
const projectionPlan = byId.compile({ name: 'Projection', extra: 'ignore' });
assert.equal(projectionPlan.modelName, 'Projection');
assert.deepEqual(coordinates(projectionPlan.validateIpc(fixture('invalid.arrow'))),
  [[1n, ['id'], 'not_equal'], [3n, ['id'], 'not_equal']]);
assert.equal(byId.validateIpc(fixture('valid.arrow')).stage, 'metadata');
assert.equal(defaultPlan.modelName, 'Model');
assert.throws(() => byId.compile({ limits: { maxFields: 0 } }), error => code(error, 'limit_exceeded'));
assert.equal(byId.compile(), defaultPlan);

const amount = lc.int32().nonnegative();
const priced = lc.object({ x: amount, y: amount.nullable().between(3, 10) });
const rows = new arrow.Table({
  x: arrow.vectorFromArray([null, 0, 1, 2], new arrow.Int32()),
  y: arrow.vectorFromArray([null, 3, 10, 11], new arrow.Int32()),
});
const findings = priced.validateTable(rows);
assert.equal(findings.errorCount, 2n);
assert.deepEqual(findings.errors.map(issue => [issue.row, issue.path]), [[0n, ['x']], [3n, ['y']]]);
const scores = lc.object({ score: lc.float64().between(0, 100) });
assert.deepEqual(coordinates(scores.validateTable(arrow.makeTable({ score: Float64Array.of(-1, 0, 100, 101) }))),
  [[0n, ['score'], 'lower_bound'], [3n, ['score'], 'upper_bound']]);
const rulesOnly = lc.object({
  name: lc.string().notBlank().contains('a').endsWith('b').minByteLength(1).maxByteLength(8),
  email: lc.string().email(), url: lc.string().url(), uuid: lc.string().uuid(),
  quantity: lc.int64().positive().multipleOf(2n).le(100n),
  items: lc.list(lc.int16().nullable()).minLength(1).maxLength(2),
});
assert.equal(rulesOnly.compile().modelName, 'Model');

for (const bad of [
  () => lc.uint64({ gt: 0n }), () => Id.nullable(false), () => lc.float64().between(2),
  () => lc.object({}), () => lc.object({ id: 'uint64' }), () => lc.object({ id: { type: 'uint64' } }),
  () => lc.object({ value: { ...Id } }), () => lc.list(Id.alias('x')),
  () => lc.uint64().eq(9007199254740992), () => lc.int8().ge(128), () => lc.uint64().eq(-1n),
  () => lc.float32().eq(0.1), () => lc.float64().eq(NaN), () => lc.boolean().eq(1),
  () => lc.object({ x: lc.int64().gt(1n).le(1n) }).compile(),
  () => lc.object({ x: lc.float64().between(10, 1) }).compile(),
  () => lc.object({ x: lc.int32().eq(1).eq(2) }).compile(),
  () => lc.binary().oneOf([new Uint8Array(4097)]),
  () => lc.string().oneOf(Array(65).fill('a'.repeat(4096))),
  () => lc.int32().oneOf([, 2]), () => lc.string().startsWith('\ud800'),
  () => lc.object({ value: lc.string().alias('a'), a: lc.boolean() }).compile(),
  () => lc.object({ get value() { assert.fail('getter read'); } }),
  () => lc.object(new Proxy({}, { ownKeys() { assert.fail('proxy read'); } })),
]) assert.throws(bad, error => code(error, 'invalid_contract'));
for (const options of [{ extra: true }, { name: '' }, { optional: true }]) {
  assert.throws(() => Order.compile(options), error => code(error, 'invalid_options'));
}
const invalidChain = lc.object({ id: lc.int32().ge(10).le(0) });
assert.throws(() => invalidChain.validateIpc(null), error => code(error, 'invalid_contract'));
assert.throws(() => invalidChain.validateTable(null), error => code(error, 'invalid_contract'));
const shared = lc.object({ value: lc.boolean() });
const reused = lc.object({ first: shared, second: shared });
assert.throws(() => reused.compile({ limits: { maxFields: 3 } }), error => code(error, 'limit_exceeded'));
assert.equal(reused.compile({ name: 'Pair', limits: { maxFields: 4 } }).modelName, 'Pair');
let tree = shared;
for (let i = 0; i < 14; i++) tree = lc.object({ a: tree, b: tree });
assert.throws(() => tree.compile(), error => code(error, 'limit_exceeded'));
for (const key of ['maxArtifactBytes', 'maxDepth', 'maxMetadataBytes', 'maxWorkspaceBytes']) {
  const compile = limit => reused.compile({ name: 'Pair', limits: { [key]: limit } });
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

// Bind every original field before projecting. The retained last column
// follows dictionaries, variable buffer counts, nested layouts and Null.
const projectedInput = fixture('projected.arrow');
const projectedTable = arrow.tableFromIPC(projectedInput);
const selected = lc.object({ first: lc.int32().positive(), last: lc.int32().positive() });
const ignored = selected.compile({ extra: 'ignore' });
const extraFindings = extra.find(sample => sample.name === 'projected').findings;
for (const report of [ignored.validateIpc(projectedInput), ignored.validateTable(projectedTable)]) {
  assert.equal(report.stage, 'data');
  assert.equal(report.rowsExamined, 4n);
  assert.deepEqual(coordinates(report), expected(extraFindings));
}
for (const report of [selected.validateIpc(projectedInput), selected.validateTable(projectedTable)]) {
  assert.equal(report.stage, 'metadata');
  assert.equal(report.rowsExamined, 0n);
  assert.equal(report.errorCount, 8n);
  assert.deepEqual(report.errors.map(issue => [issue.sourceIndex, issue.code]),
    Array.from({ length: 8 }, (_, i) => [i + 1, 'extra_field']));
}
const capped = selected.validateTable(projectedTable, { maxErrors: 0, summarize: true });
assert.equal(capped.errorCount, 8n);
assert.deepEqual(capped.errors, []);
assert.equal(capped.failureSummary.reduce((n, e) => n + e.count, 0n), 8n);

{
  const type = new arrow.Dictionary(new arrow.Int32(), new arrow.Int32(), 0);
  const model = lc.object({ qty: lc.int32().dictionary('int32').gt(0) });
  // The third entry is either already known or first referenced in the final row.
  for (const late of [false, true]) {
    const keys = Int32Array.from({ length: 9001 }, (_, i) => i % (late ? 2 : 3));
    keys[keys.length - 1] = 2;
    const dictionary = arrow.vectorFromArray([0, 2, late ? -1 : 3], type.dictionary);
    const qty = arrow.makeData({ type, length: keys.length, data: keys, dictionary });
    const input = arrow.tableToIPC(new arrow.Table([new arrow.RecordBatch({ qty })]), 'stream');
    const rows = Array.from(keys, (key, row) => dictionary.get(key) <= 0 ? BigInt(row) : null)
      .filter(row => row !== null);
    for (const maxErrors of [0, 1, 100, 5000]) {
      const report = model.validateIpc(input, { maxErrors, summarize: true });
      assert.equal(report.errorCount, BigInt(rows.length));
      assert.equal(report.truncated, rows.length > maxErrors);
      assert.deepEqual(report.errors.map(e => e.row), rows.slice(0, maxErrors));
      assert.deepEqual(report.failureSummary.map(e => [e.code, e.count]), [['lower_bound', BigInt(rows.length)]]);
    }
  }
}

{
  const keep = lc.object({ y: lc.int32() }).compile({ extra: 'ignore' });
  const scan = name => keep.validateTable(arrow.tableFromIPC(fixture('phase19-' + name + '.arrow')),
    { maxErrors: 0, maxLogicalVisits: 0 });
  assert.throws(() => scan('map-dict'), { code: 'invalid_table' });
  assert.equal(scan('map-unused').valid, true);
  for (const name of ['bad-text', 'bad-large']) {
    assert.throws(() => scan(name), { code: 'invalid_ipc' });
  }
  const sku = lc.object({ sku: lc.string().dictionary('int8').minLength(2) });
  const type = new arrow.Dictionary(new arrow.Utf8(), new arrow.Int8(), 0);
  const chunk = value => arrow.vectorFromArray([value], type.dictionary).data[0];
  const shared = chunk('first');
  const batch = (dictionary, keys) => new arrow.RecordBatch({
    sku: arrow.makeData({ type, length: keys.length, data: Int8Array.from(keys), dictionary }),
  });
  const stale = new arrow.Vector([arrow.makeData({
    type: type.dictionary, length: 1, nullCount: 0, nullBitmap: Uint8Array.of(0),
    valueOffsets: Int32Array.of(0, 2), data: Uint8Array.of(111, 107),
  })]);
  assert.throws(() => sku.validateTable(new arrow.Table([batch(stale, [0])])), { code: 'invalid_table' });
  const badText = new arrow.Vector([arrow.makeData({
    type: type.dictionary, length: 1, valueOffsets: Int32Array.of(0, 1), data: Uint8Array.of(255),
  })]);
  const good = batch(new arrow.Vector([shared]), [0]);
  assert.throws(() => sku.validateTable(new arrow.Table([good, batch(badText, [])])), { code: 'invalid_table' });
  assert.equal(sku.validateTable(new arrow.Table([good, batch(new arrow.Vector([shared]), [])])).rowsExamined, 1n);

  const replacement = value => batch(new arrow.Vector([shared, chunk(value)]), [1]);
  const combined = new arrow.Table([replacement('good'), replacement('x')]);
  assert.deepEqual(combined.getChild('sku').toArray(), ['good', 'x']);
  assert.deepEqual(sku.validateTable(combined).errors.map(e => [e.row, e.code]), [[1n, 'min_length']]);
  assert.equal(sku.validateTable(combined, { maxErrors: 0 }).errorCount, 1n);

  const sliced = arrow.vectorFromArray(['prefix', null, 'ok', 'tail'], type.dictionary).slice(1, 3);
  const source = new arrow.Table([batch(sliced, [0, 1])]);
  const original = sliced.data[0];
  assert.equal(original._nullCount, -1);
  assert.deepEqual(sku.validateTable(source).errors.map(e => [e.row, e.code]), [[0n, 'null_not_allowed']]);
  assert.equal(original._nullCount, -1);
  assert.equal(sliced.data[0], original);

  // The writer requires fields with a shared ID to use the same vector.
  const vector = arrow.vectorFromArray(['x', 'good'], type.dictionary);
  const field = key => arrow.makeData({ type, length: 1, data: Int8Array.of(key), dictionary: vector });
  const sharedTable = new arrow.Table([new arrow.RecordBatch({ a: field(0), b: field(1) })]);
  const differentRules = lc.object({
    a: lc.string().dictionary('int8').minLength(2),
    b: lc.string().dictionary('int8').maxLength(2),
  });
  assert.deepEqual(differentRules.validateTable(sharedTable).errors.map(e => [e.path, e.code]),
    [[['a'], 'min_length'], [['b'], 'max_length']]);

  const nullable = lc.object({ x: lc.list(lc.int32().nullable()).dictionary('int8') });
  assert.equal(nullable.validateTable(arrow.tableFromIPC(fixture('phase19-null-list-dict.arrow'))).valid, true);
  const table = arrow.tableFromIPC(fixture('phase19-text.arrow'));
  const report = sku.validateTable(table);
  assert.equal(report.rowsExamined, 10n);
  assert.deepEqual(report.errors.map(e => e.row), [0n, 2n, 3n, 4n, 6n, 8n]);
}
const textPlan = lc.object({ name: lc.string() });
for (const type of ['dictionary', 'view']) {
  const input = fixture('mismatch-' + type + '.arrow');
  for (const report of [textPlan.validateIpc(input), textPlan.validateTable(arrow.tableFromIPC(input))]) {
    assert.equal(report.stage, 'metadata');
    assert.deepEqual(report.errors.map(e => [e.sourceIndex, e.code]), [[0, 'physical_type']]);
  }
}
const names = arrow.tableFromArrays({ name: ['a', 'b'] });
assert.equal(textPlan.validateTable(names).errors[0].code, 'physical_type');
const mixed = new arrow.Table({
  name: names.getChild('name'),
  score: arrow.vectorFromArray([2, 0], new arrow.Int32()),
  day: arrow.vectorFromArray([new Date(0), new Date(0)], new arrow.DateDay()),
});
const projectedScore = lc.object({ score: lc.int32().positive() }).compile({ extra: 'ignore' });
for (const type of [new arrow.Utf8View(), new arrow.BinaryView()]) {
  const text = type instanceof arrow.Utf8View;
  const mismatch = textPlan.compile({ extra: 'ignore' });
  const values = ['skip', null, '1234567890123', 'hi'].map(v => text || v === null ? v : Buffer.from(v));
  const table = new arrow.Table({
    name: arrow.vectorFromArray(values, type),
    score: arrow.vectorFromArray([1, 1, 1, 1], new arrow.Int32()),
  }).slice(1);
  const data = table.batches[0].data.children[0];
  const slots = data.values;
  slots.fill(255, 0, 16); // Masked slot on a nonzero bitmap offset.
  assert.equal(projectedScore.validateTable(table).valid, true);
  const original = slots.slice();
  for (const [index, value] of [
    [19, 255], [20, 0], // Negative length and incorrect prefix.
    [24, 1], [27, 255], // Missing and negative buffer indices.
    [28, 1], [31, 255], // One byte past the end and negative offset.
    [47, 1], // Nonzero padding in the inline slot.
  ]) {
    slots[index] = value;
    for (const maxErrors of [0, 1]) {
      assert.throws(() => projectedScore.validateTable(table, { maxErrors }), { code: 'invalid_table' });
    }
    assert.equal(mismatch.validateTable(table).errors[0].code, 'physical_type');
    slots.set(original);
  }
  for (const [buffer, index] of [[slots, 36], [data.variadicBuffers[0], 12]]) {
    const originalByte = buffer[index];
    buffer[index] = 255;
    if (text) assert.throws(() => projectedScore.validateTable(table, { maxErrors: 0 }), { code: 'invalid_table' });
    else assert.equal(projectedScore.validateTable(table).valid, true);
    buffer[index] = originalByte;
  }
  assert.deepEqual(slots, original);
}
{
  const items = new arrow.List(new arrow.Field('item', new arrow.Utf8View(), true));
  const table = new arrow.Table({
    ignored: arrow.vectorFromArray([['1234567890123']], items),
    score: arrow.vectorFromArray([1], new arrow.Int32()),
  });
  assert.equal(projectedScore.validateTable(table).valid, true);
  table.batches[0].data.children[0].children[0].values[12] = 1;
  for (const scan of [projectedScore.validateTable, projectedScore.normalizeTable]) {
    assert.throws(() => scan(table, { maxErrors: 0 }), { code: 'invalid_table' });
  }
}
for (const [type, declaration, value] of [
  [new arrow.Float16(), lc.float16(), 1],
  [new arrow.FixedSizeBinary(2), lc.fixedSizeBinary(2), Uint8Array.of(65, 66)],
]) {
  const plan = lc.object({ x: declaration });
  const table = new arrow.Table({ x: arrow.vectorFromArray([value, null], type) });
  const ipc = Buffer.from(arrow.tableToIPC(table, 'stream'));
  const view = new ByteBuffer(ipc);
  view.setPosition(16 + ipc.readInt32LE(4));
  const node = Message.getRootAsMessage(view).header(new WireBatch()).nodes(0);
  assert.equal(node.nullCount(), 1n);
  for (const report of [plan.validateTable(table), plan.validateIpc(ipc)]) {
    assert.deepEqual(coordinates(report), [[1n, ['x'], 'null_not_allowed']]);
  }

  // Keep the bitmap and alter only the declared count.
  for (const count of [0, 2]) {
    ipc.writeBigInt64LE(BigInt(count), node.bb_pos + 8);
    table.batches[0].data.children[0]._nullCount = count;
    assert.equal(plan.checkSchemaIpc(ipc).valid, true);
    assert.throws(() => plan.validateIpc(ipc, { maxErrors: 0 }), { code: 'invalid_ipc' });
    assert.throws(() => plan.validateTable(table, { maxErrors: 0 }), { code: 'invalid_table' });
  }
}
const batchKeysBefore = Reflect.ownKeys(mixed.batches[0]);
const mixedReport = projectedScore.validateTable(mixed);
assert.deepEqual(coordinates(mixedReport), [[1n, ['score'], 'lower_bound']]);
assert.equal(mixedReport.copiedIpcBytes, mixedReport.encodedIpcBytes);
assert.deepEqual(Reflect.ownKeys(mixed.batches[0]), batchKeysBefore);
assert.throws(() => projectedScore.validateTable(mixed, { maxIpcBytes: 1 }), error => code(error, 'limit_exceeded'));

const unsafeExtra = new arrow.Table(new arrow.RecordBatch({
  day: arrow.makeData({ type: new arrow.DateDay(), length: 2, data: new Int32Array(new SharedArrayBuffer(8)) }),
  score: arrow.makeData({ type: new arrow.Int32(), data: Int32Array.of(1, 2) }),
}));
assert.throws(() => projectedScore.validateTable(unsafeExtra), error => code(error, 'unsupported_backing'));

// Projecting away an unsupported layout still requires enough storage.
const shortDate = new arrow.Table(new arrow.RecordBatch({
  day: arrow.makeData({ type: new arrow.DateDay(), length: 2, data: new Int32Array(0) }),
  score: arrow.makeData({ type: new arrow.Int32(), data: Int32Array.of(1, 2) }),
}));
assert.throws(() => projectedScore.validateTable(shortDate), error => code(error, 'invalid_table'));
assert.throws(() => projectedScore.validateIpc(arrow.tableToIPC(shortDate, 'stream')),
  error => code(error, 'invalid_ipc'));

// The writer retains the full boolean or validity bitmap of a sliced vector.
for (const [type, values, field, issue] of [
  [new arrow.Bool(), Array(65_536).fill(false), lc.boolean().eq(true), 'not_equal'],
  [new arrow.Int32(), Array(65_536).fill(null), lc.int32(), 'null_not_allowed'],
]) {
  const plan = lc.object({ value: field });
  const full = new arrow.Table({ value: arrow.vectorFromArray(values, type) });
  for (const start of [0, 31]) {
    const table = full.slice(start, start + 1);
    const data = table.batches[0].data.children[0];
    const before = [data._nullCount, hash(data.nullBitmap ?? data.values), hash(data.values)];
    const report = plan.validateTable(table);
    assert.equal(report.rowsExamined, 1n);
    assert.deepEqual(coordinates(report), [[0n, ['value'], issue]]);
    assert.deepEqual([data._nullCount, hash(data.nullBitmap ?? data.values), hash(data.values)], before);
    assert.deepEqual(coordinates(plan.validateIpc(arrow.tableToIPC(table, 'stream'))), coordinates(report));
  }
}

// A batch-level metadata value must be charged before the writer can run.
const plainScore = arrow.makeTable({ score: Int32Array.of(1) }).batches[0];
const customMetadata = new Map([['description', '🧪'.repeat(4096)]]);
const annotatedBatch = new arrow.RecordBatch(plainScore.schema, plainScore.data, customMetadata);
const annotatedTable = new arrow.Table(annotatedBatch);
const writer = arrow.RecordBatchStreamWriter.prototype;
const write = writer.write;
try {
  writer.write = () => assert.fail('writer called above the byte ceiling');
  assert.throws(() => projectedScore.validateTable(annotatedTable, { maxIpcBytes: 2048 }),
    error => code(error, 'limit_exceeded'));
} finally {
  writer.write = write;
}
const annotatedReport = projectedScore.validateTable(annotatedTable);
assert.equal(annotatedReport.rowsExamined, 1n);
assert.equal(annotatedReport.encodedIpcBytes, arrow.tableToIPC(annotatedTable, 'stream').byteLength);
assert.deepEqual(annotatedBatch.metadata, customMetadata);

for (const [type, schema, value] of [
  [new arrow.Utf8(), lc.string(), 'x'],
  [new arrow.Binary(), lc.binary(), Uint8Array.of(1)],
  [new arrow.List(new arrow.Field('item', new arrow.Utf8(), true)), lc.list(lc.string()), ['a']],
]) {
  const plan = lc.object({ name: schema });
  const empty = new arrow.Table({ name: arrow.vectorFromArray([], type) });
  const populated = new arrow.Table({ name: arrow.vectorFromArray([value], type) });
  assert.throws(() => plan.validateTable(empty.concat(populated), { maxBatches: 1 }),
    error => code(error, 'limit_exceeded'));
  for (const table of [empty, populated.concat(empty), empty.concat(populated)]) {
    const report = plan.validateTable(table);
    assert.equal(report.stage, 'data');
    assert.equal(report.valid, true);
    assert.equal(report.rowsExamined, BigInt(table.numRows));
    assert.equal(plan.validateIpc(arrow.tableToIPC(table, 'stream')).rowsExamined, report.rowsExamined);
  }
}
const emptyOffsets = arrow.makeData({ type: new arrow.Utf8(), length: 0, valueOffsets: new Int32Array(), data: new Uint8Array() });
const offsetsTable = new arrow.Table(new arrow.RecordBatch({ name: emptyOffsets }));
assert.equal(textPlan.validateTable(offsetsTable).valid, true);
assert.equal(emptyOffsets.valueOffsets.length, 0);

for (const index of [0, 1]) {
  const encoded = JSON.parse(fixture('encoded.json'));
  const rules = encoded.root.fields[index].rules;
  rules.push(rules[0]);
  assert.throws(() => loadContract(Buffer.from(JSON.stringify(encoded))), error => code(error, 'invalid_contract'));
}

for (const invalid of JSON.parse(fixture('invalid-families.json'))) {
  assert.throws(() => loadContract(Buffer.from(JSON.stringify(invalid))),
    error => code(error, 'invalid_contract'), invalid.model_name);
}

const rules = loadContract(fixture('rules.json')).validateIpc(fixture('rules.arrow'));
assert.deepEqual(rules.errors.map(({ scope, ruleId }) => [scope, ruleId]), [['row', 'less'], ['dataset', 'ordered']]);
const decimal = loadContract(fixture('exact.json'));
assert.equal(decimal.validateTable(null).unsupported.feature, 'arrow_js_layout');

const invalid = fixture('invalid.arrow');
const measured = contract.validateIpc(invalid);
const unnamed = loadContract(fixture('unnamed.json'));
assert.equal(unnamed.modelName, '');
assert.deepEqual(unnamed.validateIpc(invalid), measured);
const typedDict = JSON.parse(fixture('typed-dict.json'));
for (const value of typedDict.accepted) {
  assert.equal(loadContract(Buffer.from(JSON.stringify(value))).modelName, value.model_name);
}
for (const value of typedDict.rejected) {
  assert.throws(() => loadContract(Buffer.from(JSON.stringify(value))),
    error => code(error, 'invalid_contract'), value.model_name);
}
assert.deepEqual(contract.validateIpc(invalid, { maxErrors: undefined, summarize: undefined }), measured);
assert.deepEqual(loadContract(artifact, { limits: { maxFields: undefined } }).validateIpc(invalid), measured);
assert.deepEqual(Order.compile({ name: undefined, extra: undefined }).validateIpc(invalid), Order.validateIpc(invalid));
assert.throws(() => contract.validateIpc(invalid, { unknown: undefined }), error => code(error, 'invalid_options'));
assert.throws(() => contract.validateIpc(invalid, { maxErrors: null }), error => code(error, 'invalid_options'));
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
const future = updateContract(value => { value.version = 2; });
assert.throws(() => loadContract(future), error => code(error, 'unsupported_contract_version'));
assert.throws(() => loadContract(future, { limits: { maxMetadataBytes: 1 } }),
  error => code(error, 'unsupported_contract_version'));
assert.throws(() => loadContract(artifact, { limits: { maxMetadataBytes: 1 } }),
  error => code(error, 'limit_exceeded'));
for (const change of [value => { value.newMember = true; }, value => { delete value.root; }]) {
  assert.throws(() => loadContract(updateContract(change)), error => code(error, 'invalid_contract'));
  assert.throws(() => loadContract(updateContract(value => { value.version = 2; change(value); })),
    error => code(error, 'unsupported_contract_version'));
}
assert.throws(() => loadContract(updateContract(value => { delete value.version; })),
  error => code(error, 'invalid_contract'));
assert.throws(() => loadContract(updateContract(value => { value.root.fields[0].rules[0].kind = 'unknown'; })),
  error => code(error, 'invalid_contract'));

// A missing member during family inference used to abort the entire Node process.
const loaderChild = spawnSync(process.execPath, ['--input-type=module', '-e', `
  import assert from 'node:assert/strict';
  import { readFileSync } from 'node:fs';
  import { LicaniusError, loadContract } from 'licanius';
  const [order, exact] = JSON.parse(readFileSync(0));
  function missing(contract, entry, key) {
    assert(Object.hasOwn(entry, key));
    const saved = entry[key];
    delete entry[key];
    assert.throws(() => loadContract(Buffer.from(JSON.stringify(contract))),
      error => error instanceof LicaniusError && error.code === 'invalid_contract', key);
    entry[key] = saved;
  }
  const fields = order.root.fields;
  missing(order, fields[0], 'rules');
  const list = fields[2].type;
  missing(order, list, 'item');
  missing(order, list.item, 'type');
  missing(order, list.item, 'rules');
  missing(order, list.item.type.fields[0], 'rules');
  for (const kind of ['decimal128', 'decimal256']) {
    missing(exact, exact.root.fields.find(field => field.type.kind === kind).type, 'precision');
  }
  assert.equal(loadContract(Buffer.from(JSON.stringify(order))).modelName, 'Order');
`], {
  cwd: new URL('.', import.meta.url),
  input: JSON.stringify([JSON.parse(artifact), JSON.parse(fixture('exact.json'))]),
  encoding: 'utf8',
});
assert.equal(loaderChild.status, 0, loaderChild.stderr || loaderChild.signal);
assert.equal(loaderChild.stderr, '');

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

// A partial typed element used to reach arrow-buffer's panic hook. Both
// corrupt ranges fit in the body, so a bounds check alone is insufficient.
const strings = new arrow.Table({
  name: arrow.vectorFromArray(['a', 'b'], new arrow.Utf8()),
  score: arrow.vectorFromArray([1, 2], new arrow.Int32()),
});
const originalStream = Buffer.from(arrow.tableToIPC(strings, 'stream'));
assert.equal(projectedScore.validateIpc(originalStream).valid, true);
const wire = new ByteBuffer(originalStream);
wire.setPosition(8 + originalStream.readInt32LE(4) + 8); // schema frame, then batch prefix
const offsets = Message.getRootAsMessage(wire).header(new WireBatch()).buffers(1);
assert.equal(offsets.length(), 16n);
for (const [start, length] of [[1n, 12n], [0n, 13n]]) {
  const corrupted = Buffer.from(originalStream);
  corrupted.writeBigInt64LE(start, offsets.bb_pos);
  corrupted.writeBigInt64LE(length, offsets.bb_pos + 8);
  assert.throws(() => projectedScore.validateIpc(corrupted), error => code(error, 'invalid_ipc'));
  const child = spawnSync(process.execPath, ['--input-type=module', '-e', `
    import assert from 'node:assert/strict';
    import { readFileSync } from 'node:fs';
    import { lc } from 'licanius';
    const data = readFileSync(0);
    const schema = lc.object({ name: lc.string(), score: lc.int32() });
    assert.throws(() => schema.validateIpc(data), { code: 'invalid_ipc' });
  `], { cwd: new URL('.', import.meta.url), input: corrupted, encoding: 'utf8' });
  assert.equal(child.status, 0, child.stderr);
  assert.equal(child.stderr, '');
}

// The descriptor remains valid, but the ignored offsets point past its
// storage and then descend. Test both widths and bounds on a nested child.
for (const discard of [
  arrow.vectorFromArray(['a', 'b'], new arrow.Utf8()),
  arrow.vectorFromArray(['a', 'b'], new arrow.LargeUtf8()),
  arrow.vectorFromArray([[1], [2]], new arrow.List(new arrow.Field('item', new arrow.Int32()))),
]) {
  const table = new arrow.Table({ discard, score: arrow.vectorFromArray([1, 2], new arrow.Int32()) });
  const ipc = Buffer.from(arrow.tableToIPC(table, 'stream'));
  assert.equal(projectedScore.validateIpc(ipc).rowsExamined, 2n);
  const batchPrefix = 8 + ipc.readInt32LE(4);
  const body = batchPrefix + 8 + ipc.readInt32LE(batchPrefix + 4);
  const view = new ByteBuffer(ipc);
  view.setPosition(batchPrefix + 8);
  const range = Message.getRootAsMessage(view).header(new WireBatch()).buffers(1);
  const start = body + Number(range.offset());
  for (const [middle, end] of [[2, 1], [55, 55], [-1, 2]]) {
    const changed = Buffer.from(ipc);
    if (discard.type.typeId === arrow.Type.LargeUtf8) {
      changed.writeBigInt64LE(BigInt(middle), start + 8);
      changed.writeBigInt64LE(BigInt(end), start + 16);
    } else {
      changed.writeInt32LE(middle, start + 4);
      changed.writeInt32LE(end, start + 8);
    }
    assert.throws(() => projectedScore.validateIpc(changed), error => code(error, 'invalid_ipc'));
  }
}

// Fixed-seed truncation coverage exercises frame, schema and late-body exits.
let seed = 150015;
for (let iteration = 0; iteration < 64; iteration++) {
  seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
  assert.throws(() => contract.validateIpc(invalid.subarray(0, seed % invalid.length)),
    error => code(error, 'invalid_ipc') || code(error, 'unsupported_ipc_version'));
}

function checkTableBudget() {
  const plan = lc.object({ id: lc.uint64() }).compile();
  const table = arrow.tableFromArrays({ id: BigUint64Array.of(1n) });
  for (const maxErrors of [0, 1, 100]) {
    const measured = plan.validateTable(table, { maxErrors });
    assert.equal(measured.valid, true);
    assert.equal(measured.rowsExamined, 1n);
    assert.deepEqual(plan.validateTable(table, { maxErrors, memoryBudgetBytes: measured.managedBytes }), measured);
    assert.throws(() => plan.validateTable(table, { maxErrors, memoryBudgetBytes: measured.managedBytes - 1 }),
      error => code(error, 'memory_budget'));
  }
}

async function checkWorkerIsolation() {
  const task = new Worker(new URL('./worker.mjs', import.meta.url), {
    workerData: { artifact, input: invalid },
  });
  const messages = [];
  task.on('message', value => messages.push(value));
  const [status] = await once(task, 'exit');
  assert.equal(status, 0);
  assert.deepEqual(messages, [3n]);
  assert.equal(contract.validateIpc(invalid).errorCount, 3n);
}

checkTableBudget();
await checkWorkerIsolation();

{
  const order = lc.object({ order_id: lc.uint64().ge(1n) });
  const input = arrow.tableFromIPC(fixture('phase16-orders-pass-Utf8.arrow'));
  const opts = { coerce: true, textSources: { order_id: 'Utf8' }, workers: 2 };
  const { output, report } = order.normalizeTable(input, opts);
  report.raiseForErrors();
  assert.equal(report.execution.requestedWorkers, 2);
  assert.deepEqual([...output.getChildAt(0)], [9007199254740992n, 9007199254740993n]);
  assert.equal(order.validateTable(output).valid, true);
  const mismatch = order.validateTable(input);
  assert.throws(() => mismatch.raiseForErrors(), e => e.report === mismatch && e.code === 'schema_mismatch');
  const invalid = order.normalizeIpc(fixture('phase16-orders-Utf8.arrow'), opts).report;
  assert.throws(() => invalid.raiseForErrors(), e => e.report === invalid && e.code === 'validation');
  assert.throws(() => order.validateTable(input, { workers: 0 }), { code: 'invalid_options' });
}
{
  const order = lc.object({ order_id: lc.uint64() });
  const input = arrow.tableFromIPC(fixture('phase16-orders-pass-LargeUtf8.arrow'));
  const opts = { coerce: true, textSources: { order_id: 'LargeUtf8' } };
  order.validateTable(input, opts).raiseForErrors();
  const result = order.normalizeTable(input.slice(1), opts);
  result.report.raiseForErrors();
  assert.deepEqual([...result.output.getChildAt(0)], [9007199254740993n]);
  input.batches[0].data.children[0].valueOffsets[1] = -1n;
  assert.throws(() => order.validateTable(input, opts), { code: 'invalid_table' });
}

{
  // The same ignored columns, checked in memory before the table is written.
  const read = label => arrow.tableFromIPC(fixture('phase17-ignored-' + label + '.arrow'));
  const labels = kinds => kinds.flatMap(kind => [8, 16, 32, 64].map(width => `dictionary-${kind}-${width}`));
  for (const label of [...labels(['valid', 'masked']), 'dense-valid', 'sparse-valid',
    'dictionary-delta', 'dictionary-replacement']) {
    const table = read(label);
    assert.equal(projectedScore.validateTable(table).rowsExamined, BigInt(table.numRows), label);
    assert.equal(projectedScore.validateTable(table.slice(1)).valid, true, label);
  }
  for (const label of [...labels(['high', 'negative']), 'dense-high', 'dense-negative', 'dense-id', 'sparse-id']) {
    for (const scan of [projectedScore.validateTable, projectedScore.normalizeTable]) {
      assert.throws(() => scan(read(label), { maxErrors: 0 }), { code: 'invalid_table' }, label);
    }
  }
}

for (const width of [2, 4, 8]) {
  const ipc = fixture('phase17-ignored-runs-' + width + '.arrow');
  assert.equal(projectedScore.validateIpc(ipc).rowsExamined, 4n);
  assert.equal(projectedScore.validateIpc(fixture('phase17-ignored-runs-sliced-' + width + '.arrow')).rowsExamined, 2n);

  const view = new ByteBuffer(ipc);
  view.setPosition(16 + ipc.readInt32LE(4));
  const batch = Message.getRootAsMessage(view).header(new WireBatch());
  const values = batch.nodes(2);
  assert.equal(values.length(), 2n);
  const shortenedValues = Buffer.from(ipc);
  shortenedValues.writeBigInt64LE(1n, values.bb_pos);
  const options = { maxErrors: 0 };
  assert.throws(() => projectedScore.validateIpc(shortenedValues, options), { code: 'invalid_ipc' });

  const bodyStart = view.position() + ipc.readInt32LE(view.position() - 4);
  const terminal = bodyStart + Number(batch.buffers(1).offset()) + width;
  for (const [end, problem] of [[2, /strictly increasing/], [3, /do not cover/]]) {
    const shortenedRange = Buffer.from(ipc);
    if (width === 8) shortenedRange.writeBigInt64LE(BigInt(end), terminal);
    else shortenedRange.writeIntLE(end, terminal, width);
    assert.throws(() => projectedScore.validateIpc(shortenedRange, options), {
      code: 'invalid_ipc', message: problem,
    });
  }
}

{
  const order = lc.object({ order_id: lc.uint64().ge(1n) });
  const ipc = fixture('phase17-counts.arrow');
  const projected = lc.object({ order_id: lc.stringView().startsWith('1'), score: lc.int32().positive() })
    .compile({ extra: 'ignore' });
  assert.deepEqual(projected.validateIpc(ipc).errors.map(e => [e.row, e.path]), [
    [1n, ['order_id']], [1n, ['score']],
  ]);
  const view = new ByteBuffer(ipc);
  view.setPosition(16 + ipc.readInt32LE(4));
  const batch = Message.getRootAsMessage(view).header(new WireBatch());
  assert.equal(batch.variadicBufferCountsLength(), 2);
  assert.deepEqual([batch.variadicBufferCounts(0), batch.variadicBufferCounts(1)], [1n, 2n]);
  // A live reference in the discarded view must still fit its backing buffer.
  const bodyStart = view.position() + ipc.readInt32LE(view.position() - 4);
  const discardedSlot = bodyStart + Number(batch.buffers(1).offset());
  const invalidExtra = Buffer.from(ipc);
  assert.equal(invalidExtra.readInt32LE(discardedSlot), 13);
  invalidExtra.writeInt32LE(1, discardedSlot + 12);
  assert.throws(() => projected.validateIpc(invalidExtra, { maxErrors: 0 }), { code: 'invalid_ipc' });
  // Field 4 of RecordBatch is variadicBufferCounts. Mutate only its vector.
  const counts = view.__vector(batch.bb_pos + view.__offset(batch.bb_pos, 12));
  for (const length of [0, 1, 3]) {
    const bad = Buffer.from(ipc);
    bad.writeUInt32LE(length, counts - 4);
    assert.throws(() => projected.validateIpc(bad), { code: 'invalid_ipc' });
  }
  for (const count of [-1n, 0n, 3n, 2n ** 60n]) {
    const bad = Buffer.from(ipc);
    bad.writeBigInt64LE(count, counts + 8);
    assert.throws(() => projected.validateIpc(bad), { code: 'invalid_ipc' });
  }
  const input = fixture('phase17-first.arrow');
  const opts = { coerce: true, textSources: { order_id: 'Utf8View' } };
  const { output } = order.normalizeIpc(input, opts);
  input.fill(0);
  assert.deepEqual([...arrow.tableFromIPC(output).getChildAt(0)], [123456789012n, 1234567890123n, 9007199254740993n]);
  const nullable = lc.object({ x: lc.uint64().nullable() });
  for (const mode of ['padding', 'span', 'utf8']) {
    const data = fixture('phase17-text-' + mode + '-1.arrow');
    const result = nullable.normalizeIpc(data, { coerce: true, textSources: { x: 'Utf8View' } });
    assert.deepEqual([...arrow.tableFromIPC(result.output).getChildAt(0)], [1n, null]);
  }
  const table = arrow.tableFromIPC(fixture('phase17-scalars.arrow'));
  for (const [key, field, codes] of [
    ['absent', lc.nullType().nullable(), []], ['half', lc.float16().ge(0), ['lower_bound', 'non_finite']],
    ['code', lc.fixedSizeBinary(2).oneOf([Buffer.from('AB')]), ['not_in_set', 'null_not_allowed']],
  ]) {
    const source = table.select([key]).slice(1);
    const plan = lc.object({ [key]: field });
    assert.equal(plan.checkSupport('table').supported, true);
    assert.deepEqual(plan.validateTable(source).errors.map(e => e.code), codes);
  }
  for (const field of [lc.stringView(), lc.binaryView()]) {
    const plan = lc.object({ x: field });
    assert.equal(plan.checkSupport('table').supported, false);
    assert.equal(plan.validateTable(null).encodedIpcBytes, 0);
  }
}

// Expected logical occurrences are independent of both validators.
{
  const positive = lc.int32().gt(0);
  const variants = [[7, 'qty', positive], [2, 'label', lc.string().minLength(1)]];
  for (const union of [lc.denseUnion, lc.sparseUnion]) {
    const model = lc.object({ x: union([[7, 'a\0b', positive]]) }).compile();
    for (const route of ['ipc', 'table']) {
      for (const result of [model.checkSupport(route), model.estimateWorkspace(route)]) {
        assert.equal(result.supported, false);
        assert.equal(result.reason.feature, 'arrow_field_name');
        assert.deepEqual(result.reason.path, ['x', 'a\0b']);
      }
    }
    assert.equal(model.validateIpc(null).unsupported.feature, 'arrow_field_name');
    assert.equal(model.validateTable(null).unsupported.feature, 'arrow_field_name');
  }
  const mixed = lc.object({ v: lc.stringView(), x: positive, ys: lc.largeList(positive) });
  for (const coerce of [false, true]) {
    const opts = { coerce, textSources: { x: 'Utf8' } };
    for (const reason of [mixed.checkSupport('ipc', opts).reason, mixed.estimateWorkspace('ipc', opts).reason,
      mixed.validateIpc(null, opts).unsupported]) {
      assert.equal(reason.feature, 'arrow_text_plan');
      assert.deepEqual(reason.path, ['ys']);
    }
  }
  const budgetMap = lc.object({ x: lc.map(lc.int32(), lc.int32(), { uniqueKeys: true }), y: lc.int32() });
  const input = fixture('phase18-map-budget.arrow');
  const { managedBytes } = budgetMap.validateIpc(input, { maxErrors: 0 });
  assert.equal(budgetMap.validateIpc(input, { maxErrors: 0, memoryBudgetBytes: managedBytes }).valid, true);
  assert.throws(() => budgetMap.validateIpc(input, { maxErrors: 0, memoryBudgetBytes: managedBytes - 1 }),
    e => code(e, 'memory_budget') && e.message.includes(String(managedBytes)) &&
      e.message.includes(String(managedBytes - 1)));
  const dense = lc.denseUnion(variants);
  const sparse = lc.sparseUnion(variants);
  variants[0][0] = 0;
  const overlap = [[0, ['x', 1], 'lower_bound'], [1, ['x', 0], 'lower_bound']];
  const active = [[1, ['x', 'label'], 'min_length'], [2, ['x', 'qty'], 'lower_bound']];
  for (const [name, builder, visits, data, table] of [
    ['view', lc.listView(positive), 4, overlap, false],
    ['largeview', lc.largeListView(positive), 4, overlap, false],
    ['fixed', lc.fixedSizeList(positive, 1), 3, [[1, ['x', 0], 'lower_bound']], true],
    ['large', lc.largeList(positive), 3, [[0, ['x', 1], 'lower_bound']], true],
    ['map', lc.map(positive, positive, { uniqueKeys: true }), 3, [
      [0, ['x', 0, 'key'], 'lower_bound'], [0, ['x', 1, 'key'], 'lower_bound'],
      [0, ['x', 1, 'key'], 'duplicate_key'], [0, ['x', 1, 'value'], 'lower_bound'],
    ], true],
    ['dense', dense, 3, active, true], ['sparse', sparse, 3, active, true],
    ['replay', lc.listView(dense), 8, [
      [0, ['x', 0, 'label'], 'min_length'], [0, ['x', 1, 'qty'], 'lower_bound'],
      [1, ['x', 1, 'label'], 'min_length'],
    ], false],
  ]) {
    const encoded = fixture('phase18-' + name + '.json');
    const ipc = fixture('phase18-' + name + '.arrow');
    const authored = lc.object({ x: builder }).compile({ name: 'Collection' });
    assert.deepEqual(authored.exportContract(), encoded);
    assert.equal(builder.jsonFormat, undefined);
    const formatted = JSON.parse(encoded);
    formatted.root.fields[0].format = 'json';
    assert.throws(() => loadContract(Buffer.from(JSON.stringify(formatted))), e => code(e, 'invalid_contract'));
    for (const model of [authored, loadContract(encoded)]) {
      assert.equal(model.checkSchemaIpc(ipc, { maxLogicalVisits: 0 }).valid, true);
      if (name !== 'replay') {
        const stream = fixture('phase18-' + name + '-cases.arrow');
        const triples = expected(JSON.parse(fixture('phase18-' + name + '-cases.json')));
        for (const maxErrors of [0, 1, 100, triples.length + 1]) {
          const result = model.validateIpc(stream, { maxErrors, summarize: true, workers: 2 });
          assert.equal(result.errorCount, BigInt(triples.length));
          assert.deepEqual(coordinates(result), triples.slice(0, maxErrors));
          assert.equal(result.truncated, maxErrors < triples.length);
        }
      }
      assert.equal(model.validateRecords(null).stage, null);
      assert.deepEqual(model.normalizeIpc(null).report.unsupported.path, ['x']);
      assert.equal(model.checkSupport('table').supported, table);
      for (const validate of [
        options => model.validateIpc(ipc, options),
        ...(table ? [options => model.validateTable(arrow.tableFromIPC(ipc), options)] : []),
      ]) {
        assert.throws(() => validate({ maxLogicalVisits: visits - 1, maxErrors: 0 }),
          e => code(e, 'limit_exceeded') && e.message.includes('maxLogicalVisits'));
        const result = validate({ maxLogicalVisits: visits, workers: 2 });
        assert.deepEqual(coordinates(result), expected(data));
        if (table) {
          const sliced = arrow.tableFromIPC(ipc).slice(1);
          const tail = data.filter(([row]) => row > 0).map(([row, path, code]) => [row - 1, path, code]);
          assert.deepEqual(coordinates(model.validateTable(sliced)), expected(tail));
        }
        const capped = validate({ summarize: true, maxErrors: 0 });
        assert.equal(capped.errorCount, BigInt(data.length));
        assert.deepEqual(capped.errors, []);
        assert.equal(capped.failureSummary.reduce((n, g) => n + g.count, 0n), capped.errorCount);
      }
      if (!table) assert.equal(model.validateTable(null).unsupported.feature, 'arrow_js_layout');
    }
  }
  const readCollection = name => fixture('phase18-' + name + '.arrow');
  const collection = x => lc.object({ x }).compile({ extra: 'ignore' });
  const keepY = lc.object({ y: positive }).compile({ extra: 'ignore' });
  const zero = { maxErrors: 0, maxLogicalVisits: 0 };
  for (const prefix of ['key', 'nested-key']) {
    const good = readCollection(prefix + '-7');
    const bad = readCollection(prefix + '-2');
    assert.equal(keepY.validateIpc(good, zero).valid, true);
    assert.equal(keepY.validateTable(arrow.tableFromIPC(good), zero).valid, true);
    assert.equal(keepY.checkSchemaIpc(bad).valid, true);
    assert.throws(() => keepY.validateIpc(bad, zero), { code: 'invalid_ipc' });
    assert.throws(() => keepY.validateTable(arrow.tableFromIPC(bad), zero), { code: 'invalid_table' });
  }
  const map = collection(lc.map(lc.int32(), lc.int32()));
  for (const key of [false, true]) {
    const table = arrow.tableFromIPC(readCollection('map'));
    const entries = table.batches[0].data.children[0].children[0];
    const data = key ? entries.children[0] : entries;
    data.nullBitmap = new Uint8Array([0b110]);
    data._nullCount = 0;
    assert.throws(() => map.validateTable(table, zero), { code: 'invalid_table' });
    assert.equal(data._nullCount, 0);
  }
  const required = readCollection('required-value');
  for (const validate of [
    plan => plan.validateIpc(required),
    plan => plan.validateTable(arrow.tableFromIPC(required)),
  ]) {
    assert.deepEqual(coordinates(validate(map)), [[0n, ['x', 1, 'value'], 'null_not_allowed']]);
    assert.equal(validate(collection(lc.map(lc.int32(), lc.int32().nullable()))).valid, true);
  }
  const nullable = lc.nullType().nullable();
  for (const [name, type] of [['large-null', lc.largeList(nullable)], ['map-null', lc.map(positive, nullable)]]) {
    const ipc = readCollection(name);
    const plan = collection(type);
    assert.equal(plan.validateIpc(ipc).valid, true);
    const table = arrow.tableFromIPC(ipc);
    assert.equal(plan.validateTable(table).valid, true);
    assert.equal(plan.validateTable(table.slice(1)).valid, true);
  }
  for (const [name, type, row, path] of [
    ['gaps', dense, 2n, ['x', 'qty']],
    ['list-gaps', lc.list(dense), 0n, ['x', 2, 'qty']],
  ]) {
    const table = arrow.tableFromIPC(readCollection(name)).slice(1);
    const column = table.batches[0].data.children[0];
    const original = column.offset;
    assert.deepEqual(coordinates(collection(type).validateTable(table)), [[row, path, 'lower_bound']]);
    assert.equal(keepY.validateTable(table, zero).valid, true);
    assert.equal(column.offset, original);
  }
  for (const [name, type, buffer] of [
    ['dense', dense, 'typeIds'], ['dense', dense, 'valueOffsets'], ['sparse', sparse, 'typeIds'],
  ]) {
    const table = arrow.tableFromIPC(readCollection(name));
    const data = table.batches[0].data.children[0];
    const padded = new data[buffer].constructor(65536 / data[buffer].BYTES_PER_ELEMENT);
    padded.set(data[buffer]);
    data[buffer] = padded;
    const plan = collection(type);
    try {
      writer.write = () => assert.fail('writer called above the union byte ceiling');
      assert.throws(() => plan.validateTable(table, { maxIpcBytes: 4096 }), { code: 'limit_exceeded' });
    } finally {
      writer.write = write;
    }
    assert.deepEqual(coordinates(plan.validateTable(table, { maxIpcBytes: 100000 })), expected(active));
    assert.equal(data[buffer], padded);
  }
  for (const suffix of ['decreasing', 'repeated']) {
    const ipc = fixture('phase18-' + suffix + '.arrow');
    const selected = lc.object({ x: dense }).compile({ extra: 'ignore' });
    const sibling = lc.object({ y: positive }).compile({ extra: 'ignore' });
    assert.equal(selected.checkSchemaIpc(ipc).valid, true);
    for (const validate of [
      plan => plan.validateIpc(ipc, { maxErrors: 0 }),
      plan => plan.validateTable(arrow.tableFromIPC(ipc), { maxErrors: 0 }),
    ]) {
      assert.throws(() => validate(selected), e => code(e, 'invalid_ipc'));
      assert.equal(validate(sibling).errorCount, 1n);
    }
  }
  for (const value of [null, -1, true, 0.5, 2 ** 53]) {
    assert.throws(() => lc.object({ x: dense }).checkSupport('ipc', { maxLogicalVisits: value }),
      e => code(e, 'invalid_options'));
  }
  let getter = false;
  for (const bad of [
    () => lc.map(positive.nullable(), positive), () => lc.map(lc.nullType(), positive),
    () => lc.map(positive, positive, { get uniqueKeys() { getter = true; } }),
    () => lc.map(lc.float32(), positive, { uniqueKeys: true }),
    () => lc.denseUnion([[7, 'a', positive], [7, 'b', positive]]),
    () => lc.sparseUnion([[7, 'a', positive.nullable()]]),
    () => lc.fixedSizeList(positive, true),
  ]) assert.throws(bad, e => code(e, 'invalid_contract'));
  assert.equal(getter, false);
}

{
  const table = arrow.tableFromIPC(fixture('phase20-text.arrow'));
  const model = lc.object({ x: lc.arrowJson(lc.string()) });
  assert.deepEqual(coordinates(model.validateTable(table)), coordinates(model.validateIpc(fixture('phase20-text.arrow'))));
  assert.equal(lc.object({ x: lc.string() }).validateTable(table).errors[0].code, 'physical_type');

  const text = arrow.vectorFromArray(['skip', 'ok', ''], new arrow.Utf8()).slice(1);
  function dictionary(values, width, data, nullBitmap) {
    const type = new arrow.Dictionary(values.type, width);
    return arrow.makeVector(arrow.makeData({ type, data, dictionary: values, nullBitmap, nullCount: nullBitmap ? 1 : 0 })).slice(1);
  }
  const payload = Uint8Array.of(110,117,108,108,255);
  const masked = arrow.makeVector(arrow.makeData({ type:new arrow.Utf8(), length:2,
    valueOffsets:Int32Array.of(0,4,5), data:payload, nullBitmap:Uint8Array.of(1), nullCount:1 }));
  const inside = dictionary(masked, new arrow.Int16(), Int16Array.of(0,0,1));
  const outside = dictionary(inside, new arrow.Int8(), Int8Array.of(0,0,1));
  const nested = new arrow.Table({x:outside});
  const nullable = lc.object({x:lc.string().encodingChain([
    ['dictionary','int8'], ['dictionary','int16'],
  ]).nullable()});
  const checked = nullable.validateTable(nested);
  assert.deepEqual([checked.valid,checked.rowsExamined,checked.copiedIpcBytes], [true,2n,0]);
  const metadata = nested.schema.fields[0].metadata;
  metadata.set('label', '\ud800');
  assert.throws(() => nullable.validateTable(nested), {code:'invalid_table'});
  const label = 'a'.repeat(8 * 1024 * 1024);
  metadata.set('label', label);
  // A discarded copy is invisible to the final managed byte count.
  const from = Buffer.from;
  try {
    Buffer.from = function(value, ...args) {
      assert(value !== label, 'copied unrelated Arrow metadata');
      return from.call(this, value, ...args);
    };
    assert.deepEqual(nullable.validateTable(nested, {memoryBudgetBytes:checked.managedBytes}), checked);
  } finally {
    Buffer.from = from;
  }
  metadata.delete('label');
  assert.equal(payload[4], 255);
  payload[0] = 255;
  assert.throws(() => nullable.validateTable(nested), {code:'invalid_buffers'});

  for (const width of [8, 16]) {
    const inner = dictionary(text, width === 8 ? new arrow.Int8() : new arrow.Int16(),
      width === 8 ? Int8Array.of(0, 1, 0) : Int16Array.of(0, 1, 0));
    const keys = Int8Array.of(1, 0, 0, 1);
    const outer = dictionary(inner, new arrow.Int8(), keys, Uint8Array.of(11));
    const adjacent = new arrow.Table({ x: outer, other: arrow.makeVector(Int32Array.of(1, 2, 3)) });
    const plan = lc.object({x:lc.string().minLength(2).encodingChain([
      ['dictionary','int8'], ['dictionary','int'+width],
    ])}).compile({extra:'ignore'});
    const report = plan.validateTable(adjacent);
    assert.deepEqual(coordinates(report), [[0n, ['x'], 'min_length'], [1n, ['x'], 'null_not_allowed']]);
    assert.equal(report.copiedIpcBytes, 0);
    const n = report.borrowedBufferBytes;
    assert.equal(plan.validateTable(adjacent, {maxIpcBytes:n}).copiedBufferBytes, n);
    assert.throws(() => plan.validateTable(adjacent, {maxIpcBytes:n-1}), {code:'limit_exceeded'});
    assert.deepEqual(Array.from(keys), [1,0,0,1]);
    keys[3] = 2;
    assert.throws(() => plan.validateTable(adjacent, {maxErrors:0}), {code:'invalid_buffers'});
    assert.deepEqual(Array.from(keys), [1,0,0,2]);
  }
}

for (const [label, x] of [
  ['large', lc.arrowJson(lc.largeString())],
  ['stamp', lc.timestampWithOffset('us')],
  ['uuid', lc.arrowUuid()],
  ['fixed', lc.fixedShapeTensor(lc.int32(), {shape:[2,3]})],
  ['opaque', lc.opaque(lc.binary(), {vendorName:'v', typeName:'t'})],
  ['bool8', lc.bool8().eq(true)],
]) {
  const model = lc.object({ x });
  const raw = fixture('phase20-' + label + '.arrow');
  const table = arrow.tableFromIPC(raw);
  const scan = model.validateTable(table);
  assert.equal(scan.rowsExamined, BigInt(table.numRows));
  assert.deepEqual(coordinates(scan), coordinates(model.validateIpc(raw)));
  if (label === 'large') {
    assert.equal(scan.copiedIpcBytes, 0);
    const payload = '{}'.padEnd(256 * 1024);
    for (const source of [table, ...table.batches]) {
      source.schema.fields[0].metadata.set('ARROW:extension:metadata', payload);
    }
    assert.throws(() => model.validateTable(table, {memoryBudgetBytes:scan.managedBytes}), {code:'memory_budget'});
    const retained = model.validateTable(table);
    assert(retained.managedBytes > scan.managedBytes + payload.length);
    assert.deepEqual(coordinates(retained), coordinates(scan));
    const memoryBudgetBytes = retained.managedBytes;
    assert.throws(() => model.validateTable(table, {memoryBudgetBytes:memoryBudgetBytes - 1}), {code:'memory_budget'});
    assert.deepEqual(model.validateTable(table, {memoryBudgetBytes}), retained);
  }
}

console.log('Verified installed IPC, Arrow JS, limits, diagnostics, ownership and worker isolation');
