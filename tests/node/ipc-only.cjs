'use strict';

const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');

assert.throws(() => require.resolve('apache-arrow'), { code: 'MODULE_NOT_FOUND' });
const symbols = Reflect.ownKeys(Symbol);
const api = require('licanius');
assert.deepEqual(Reflect.ownKeys(Symbol), symbols);
assert.deepEqual(Object.keys(api).sort(), ['LicaniusError', 'lc', 'loadContract']);
const { lc, loadContract } = api;
const plan = loadContract(readFileSync(join(process.argv[2], 'order.contract.json')));
const report = plan.validateIpc(readFileSync(join(process.argv[2], 'valid.arrow')));
assert.equal(report.valid, true);
assert.equal(report.rowsExamined, 1n);
assert.throws(() => plan.validateTable({}), { code: 'arrow_js_dependency' });
const { plan: compiled } = require('./compiled/builders.cjs');
const Id = lc.uint64().eq(9007199254740993n);
const Order = lc.object({ id: Id.alias('order_id') });
for (const model of [compiled, Order.compile({ extra: 'ignore' })]) {
  assert.equal(model.validateIpc(readFileSync(join(process.argv[2], 'invalid.arrow'))).errorCount, 2n);
}
// Native host routes share the optional-peer-free installation.
const host = lc.object({
  count: lc.uint64().gt(9007199254740993n),
  items: lc.list(lc.object({ quantity: lc.int32().positive() })).minLength(1),
});
const expectedHost = [[0n, ['count'], 'lower_bound'], [0n, ['items', 0, 'quantity'], 'lower_bound']];
const records = Object.freeze([
  Object.freeze({ items: Object.freeze([Object.freeze({ quantity: 0 })]), count: 9007199254740993n }),
  Object.freeze({ count: 18446744073709551615n, items: [{ quantity: 2 }] }),
]);
const json = '[{"items":[{"quantity":0}],"count":9007199254740993},{"count":18446744073709551615,"items":[{"quantity":2}]}]';
for (const [source, validate] of [[records, host.validateRecords], [Buffer.from(json), host.validateJson], [json, host.validateJson]]) {
  for (const cap of [0, 1, 100]) {
    const report = validate(source, { maxErrors: cap, summarize: true });
    assert.equal(report.rowsExamined, 2n);
    assert.equal(report.errorCount, 2n);
    assert.equal(report.truncated, cap < 2);
    assert.deepEqual(report.errors.map(e => [e.row, e.path, e.code]), expectedHost.slice(0, cap));
    assert.equal(report.failureSummary.reduce((n, group) => n + group.count, 0n), 2n);
    assert.equal(report.copiedIpcBytes, 0);
    assert(Object.isFrozen(report.errors));
    assert.equal(validate(source, { maxErrors: cap, summarize: true, memoryBudgetBytes: report.managedBytes }).errorCount, 2n);
    assert.throws(() => validate(source, { maxErrors: cap, summarize: true, memoryBudgetBytes: report.managedBytes - 1 }),
      { code: 'memory_budget' });
  }
}
assert.equal(host.validateRecord(records[1]).valid, true);
assert.equal(host.validateRecords([]).rowsExamined, 0n);
assert.equal(host.validateJson('[]', { maxRows: 0 }).rowsExamined, 0n);
const surrounding = Buffer.from('x[]y');
assert.equal(host.validateJson(surrounding.subarray(1, 3)).valid, true);
assert.equal(surrounding.toString(), 'x[]y');
assert.throws(() => host.validateJson(new Uint8Array(new SharedArrayBuffer(2))), { code: 'unsupported_backing' });
for (const invalid of ['{"count":1}', '[{"count":1}', '[{}]true', '[{"count":1,"\\u0063ount":2}]']) {
  assert.throws(() => host.validateJson(invalid), { code: 'invalid_json' });
}
assert.throws(() => host.validateJson(Buffer.from([91, 123, 34, 0xff, 34, 58, 48, 125, 93])),
  { code: 'invalid_json' });
assert.throws(() => host.validateJson(json, { maxJsonBytes: 1 }), { code: 'limit_exceeded' });
assert.throws(() => host.validateJson(json, { maxRows: 1 }), { code: 'limit_exceeded' });
assert.throws(() => host.validateRecords(records, { maxRows: 1 }), { code: 'limit_exceeded' });
assert.throws(() => host.validateRecords([, records[0]]), { code: 'invalid_records' });
assert.throws(() => host.validateRecord({ get count() { assert.fail('getter read'); } }), { code: 'invalid_records' });
assert.throws(() => host.validateRecord(new Proxy({}, { ownKeys() { assert.fail('proxy read'); } })),
  { code: 'invalid_records' });

const Scalars = lc.object({
  i: lc.int64(),
  f: lc.float64(),
  t: lc.string().minLength(1).pattern('^🧪$'),
});
assert.equal(Scalars.validateJson('[{"i":-9223372036854775808,"f":0.5,"t":"🧪"}]').valid, true);
const scalarMismatch = Scalars.validateJson('[{"f":0,"i":9223372036854775808,"t":"\\ud800"}]');
assert.deepEqual(scalarMismatch.errors.map(e => [e.path, e.code]), [
  [['i'], 'out_of_range'], [['f'], 'type_mismatch'], [['t'], 'invalid_unicode'],
]);
assert.equal(Scalars.validateRecord({ i: Number.MAX_SAFE_INTEGER, f: 1, t: '🧪' }).errors[0].code, 'type_mismatch');
assert.equal(Scalars.validateRecord({ i: 1n, f: Infinity, t: '🧪' }).errors[0].code, 'non_finite');
assert.equal(Scalars.validateRecord({ i: 2n ** 10000n, f: 1, t: '🧪' }).errors[0].code, 'out_of_range');

const Blob = lc.object({ value: lc.binary().oneOf([Uint8Array.of(1, 2)]) });
assert.equal(Blob.validateRecord({ value: Uint8Array.of(1, 2) }).valid, true);
assert.equal(Blob.validateJson(null).unsupported.adapter, 'json');
const Alias = lc.object({ entry: lc.object({ x: lc.int32().alias('X') }) }).compile({ extra: 'ignore' });
assert.equal(Alias.validateRecord({ extra: false, entry: { X: 3 } }).valid, true);
assert.equal(Alias.validateJson('[{"extra":false,"entry":{"X":3}}]').valid, true);
assert.throws(() => Alias.validateJson('[{"extra":{"a":0,"a":1},"entry":{"X":3}}]'), { code: 'invalid_json' });
const aliases = Alias.validateJson('[{"entry":{"y":0,"x":-1}}]');
assert.deepEqual(aliases.errors.map(e => [e.path, e.code]), [
  [['entry', 'x'], 'forbidden_name'], [['entry', 'y'], 'extra_field'],
]);
const declared = lc.object({ first: lc.int32(), second: lc.int32() });
assert.deepEqual(declared.validateJson('[{"second":null}]', { maxErrors: 1 }).errors[0].path, ['first']);
assert.equal(declared.validateRecord(false).errors[0].code, 'invalid_row');

const portableRows = [1n, 0n, 0n, 1n].map((quantity, row) => ({
  order_id: row === 1 || row === 3 ? 9007199254740994n : 9007199254740993n,
  note: null,
  items: [{ quantity: row === 1 ? 1n : quantity }],
}));
const portableJson = '[' + portableRows.map(({ order_id, items }) =>
  `{"order_id":${order_id},"note":null,"items":[{"quantity":${items[0].quantity}}]}`).join(',') + ']';
for (const report of [plan.validateRecords(portableRows), plan.validateJson(portableJson)]) {
  assert.equal(report.rowsExamined, 4n);
  assert.deepEqual(report.errors.map(e => [e.row, e.path, e.code]), [
    [1n, ['order_id'], 'not_equal'], [2n, ['items', 0, 'quantity'], 'lower_bound'], [3n, ['order_id'], 'not_equal'],
  ]);
}
const encoded = loadContract(readFileSync(join(process.argv[2], 'encoded.json')));
assert.equal(encoded.validateRecords(null).unsupported.adapter, 'records');
assert.equal(encoded.validateJson(null).unsupported.feature, 'arrow_only_storage');
console.log('Verified installed CommonJS IPC, records and JSON with the optional peer absent');
