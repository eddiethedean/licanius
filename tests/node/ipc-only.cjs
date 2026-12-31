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
assert.equal(Blob.validateJson('[{"value":"b"}]').errors[0].code, 'type_mismatch');
const Alias = lc.object({ entry: lc.object({ x: lc.int32().alias('X') }) }).compile({ extra: 'ignore' });
assert.equal(Alias.validateRecord({ extra: false, entry: { X: 3 } }).valid, true);
assert.equal(Alias.validateJson('[{"extra":false,"entry":{"X":3}}]').valid, true);
assert.throws(() => Alias.validateJson('[{"extra":{"a":0,"a":1},"entry":{"X":3}}]'), { code: 'invalid_json' });
const aliases = Alias.validateJson('[{"entry":{"y":0,"x":-1}}]');
assert.deepEqual(aliases.errors.map(e => [e.path, e.code]), [
  [['entry', 'x'], 'forbidden_name'], [['entry'], 'extra_field'],
]);

// A naming error replaces every value finding for its field, in any key
// order, and leaves neighboring findings, caps and summaries exact.
const named = (name, type, extra = {}) => ({
  name, alias: null, accept: [], allow_name: false, nullable: false, type, rules: [], ...extra,
});
const atLeastTen = [{ kind: 'ge', value: { kind: 'i64', value: '10' } }];
const Names = loadContract(Buffer.from(JSON.stringify({
  format: 'licanius', version: 1, family: 'base', model_name: 'Names', predicates: [], dataset_rules: [],
  root: {
    kind: 'struct', extra: 'forbid', excluded: [], fields: [
      named('strict', { kind: 'int32' }, { alias: 's', accept: ['s2'], rules: atLeastTen }),
      named('open', { kind: 'list', item: { type: { kind: 'int32' }, nullable: false, rules: atLeastTen } },
        { alias: 'o', accept: ['o2'], allow_name: true }),
      named('child', {
        kind: 'struct', extra: 'forbid', excluded: [],
        fields: [named('x', { kind: 'int32' }, { alias: 'X', rules: atLeastTen })],
      }),
      named('last', { kind: 'int32' }, { rules: atLeastTen }),
    ],
  },
})));
const clean = { s: 10, o: [10], child: { X: 10 }, last: 10 };
const namingRows = [
  { ...clean, last: 1 },
  { s: 1, o: [1, 2], child: { X: 1 }, last: 1, strict: 1, open: [3] },
  { strict: 1, s: 1, open: [1], o: [1], o2: 'x', child: { x: 1, X: 1 }, last: 10 },
  { ...clean, s2: 'x' },
  { ...clean, s2: 1, strict: 1 },
  { strict: 10, o: [10], child: { x: 10 }, last: 1 },
  { ...clean, child: { X: 1, x: 1 }, other: 1 },
  clean,
];
const namingFindings = [
  [0n, 'last', 'lower_bound'],
  [1n, 'strict', 'forbidden_name'], [1n, 'open', 'duplicate_field'], [1n, 'child', 'x', 'lower_bound'],
  [1n, 'last', 'lower_bound'],
  [2n, 'strict', 'forbidden_name'], [2n, 'open', 'duplicate_field'], [2n, 'child', 'x', 'forbidden_name'],
  [3n, 'strict', 'duplicate_field'],
  [4n, 'strict', 'forbidden_name'],
  [5n, 'strict', 'forbidden_name'], [5n, 'child', 'x', 'forbidden_name'], [5n, 'last', 'lower_bound'],
  [6n, 'child', 'x', 'forbidden_name'], [6n, 'extra_field'],
];
const namingSummary = [
  ['strict', 'duplicate_field', 1n], ['strict', 'forbidden_name', 4n], ['open', 'duplicate_field', 2n],
  ['child', 'forbidden_name', 3n], ['child', 'lower_bound', 1n], ['last', 'lower_bound', 3n],
  [null, 'extra_field', 1n],
];
for (const validate of [
  options => Names.validateRecords(namingRows, options),
  options => Names.validateRecords(namingRows, { ...options, trusted: true }),
  options => Names.validateJson(JSON.stringify(namingRows), options),
]) {
  for (let maxErrors = 0; maxErrors <= namingFindings.length; maxErrors++) {
    for (const summarize of [false, true]) {
      const report = validate({ maxErrors, summarize });
      assert.equal(report.rowsExamined, 8n);
      assert.equal(report.errorCount, BigInt(namingFindings.length));
      assert.deepEqual(report.errors.map(e => [e.row, ...e.path, e.code]), namingFindings.slice(0, maxErrors));
      if (summarize) {
        assert.deepEqual(report.failureSummary.map(e => [e.field, e.code, e.count]), namingSummary);
      }
    }
  }
}
// Resolving names first must keep the document checks and their offsets.
for (const invalid of ['[{"s":1,"strict":1,"s":1}]', '[{"s":1,"strict":1,"last":}]']) {
  assert.throws(() => Names.validateJson(invalid), { code: 'invalid_json' });
}

const declared = lc.object({ first: lc.int32(), second: lc.int32() });
assert.deepEqual(declared.validateJson('[{"second":null}]', { maxErrors: 1 }).errors[0].path, ['first']);
assert.equal(declared.validateRecord(false).errors[0].code, 'invalid_row');

// Mix packed rows and general descriptors. Three fields leave a partial
// buffer at 1,365 rows. Cap and summary must span every transition.
const Readings = lc.object({
  sequence: lc.uint16().positive().alias('seq'),
  value: lc.float32().nullable(),
  active: lc.boolean(),
}).compile();
const reading = Object.freeze({ active: true, value: null, seq: 7 });
const mixed = Array(2800).fill(reading);
mixed[1364] = { seq: 0, value: 0.1, active: 1 };
mixed[1365] = { seq: 65536, value: Infinity, active: null };
mixed[1366] = { seq: '7', active: false };
mixed[1367] = Object.assign(Object.create(null), { seq: 1.5, value: false, active: true });
mixed[1368] = { ...reading, other: 1 };
mixed[2799] = { seq: null, value: NaN, active: 0 };
Object.freeze(mixed);
const expectedMixed = [
  [1364n, 'sequence', 'lower_bound'], [1364n, 'value', 'precision_loss'], [1364n, 'active', 'type_mismatch'],
  [1365n, 'sequence', 'out_of_range'], [1365n, 'value', 'non_finite'], [1365n, 'active', 'null_not_allowed'],
  [1366n, 'sequence', 'type_mismatch'], [1366n, 'value', 'missing_field'],
  [1367n, 'sequence', 'type_mismatch'], [1367n, 'value', 'type_mismatch'],
  [1368n, 'extra_field'],
  [2799n, 'sequence', 'null_not_allowed'], [2799n, 'value', 'non_finite'], [2799n, 'active', 'type_mismatch'],
];
for (const maxErrors of [0, 1, 7, 100]) {
  const options = { maxErrors, summarize: true };
  const result = Readings.validateRecords(mixed, options);
  assert.equal(result.rowsExamined, 2800n);
  assert.equal(result.errorCount, 14n);
  assert.deepEqual(result.errors.map(e => [e.row, ...e.path, e.code]), expectedMixed.slice(0, maxErrors));
  assert.equal(result.failureSummary.reduce((n, group) => n + group.count, 0n), 14n);
  assert.equal(Readings.validateRecords([reading, reading], options).managedBytes, result.managedBytes);
  assert.deepEqual(Readings.validateRecords(mixed, { ...options, memoryBudgetBytes: result.managedBytes }), result);
  assert.throws(() => Readings.validateRecords(mixed, { ...options, memoryBudgetBytes: result.managedBytes - 1 }),
    { code: 'memory_budget' });
}
for (const bad of [
  { ...reading, get active() { assert.fail('read getter'); } },
  { ...reading, [Symbol()]: true },
  Object.defineProperty({ ...reading }, 'value', { enumerable: false }),
  new Proxy(reading, { ownKeys() { assert.fail('enumerated proxy'); } }),
]) {
  assert.throws(() => Readings.validateRecords([reading, bad, reading]), { code: 'invalid_records' });
}
const sparse = [reading, , reading];
assert.throws(() => Readings.validateRecords(sparse), { code: 'invalid_records' });
Object.defineProperty(sparse, 1, { get() { assert.fail('read array accessor'); } });
assert.throws(() => Readings.validateRecords(sparse), { code: 'invalid_records' });
assert.equal(Readings.validateRecords([reading, reading]).valid, true);

// Ordered keys, escaped spellings, reordered keys, and incomplete rows
// must maintain the same duplicate checks and field positions.
const jsonReadings = Readings.validateJson('[{"seq":7,"value":0.5,"active":true},'
  + '{"seq":1,"active":false,"\\u0076alue":1e-1},{"seq":2},{"seq":3,"value":2,"active":true}]');
assert.deepEqual(jsonReadings.errors.map(e => [e.row, ...e.path, e.code]), [
  [1n, 'value', 'precision_loss'], [2n, 'value', 'missing_field'], [2n, 'active', 'missing_field'],
  [3n, 'value', 'type_mismatch'],
]);
for (const invalid of [
  '[{"seq":7,"value":0.5,"active":true,"\\u0073eq":8}]',
  '[{"seq":7,"active":false,"seq":8,"value":null}]',
  '[{"seq":7,"value":01.2,"active":true}]',
  '[{"seq":7,"value":0.5e,"active":true}]',
  '[{"seq":7x,"value":0.5,"active":true}]',
]) assert.throws(() => Readings.validateJson(invalid), { code: 'invalid_json' });
const escaped = lc.object({ 'a"b': lc.int32(), 'x\\y': lc.boolean(), 'a\nb': lc.float64() });
assert.equal(escaped.validateJson('[{"a\\"b":3,"x\\\\y":false,"a\\nb":2.0}]').valid, true);
assert.throws(() => escaped.validateJson('[{"a"b":3,"x\\\\y":false,"a\\nb":2.0}]'), { code: 'invalid_json' });
const wide = lc.object(Object.fromEntries(Array.from({ length: 20 }, (_, i) => ['c' + i, lc.uint8()])));
const prefix = Array.from({ length: 20 }, (_, i) => '"c' + i + '":1').join(',');
assert.throws(() => wide.validateJson('[{' + prefix + ',"c\\u0031":2}]'), { code: 'invalid_json' });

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
assert.equal(encoded.validateRecords([{ dictionary: 1n, runs: 1n }]).valid, true);
assert.equal(encoded.validateJson(null).unsupported.feature, 'encoded_json_field');
// Trusted reads share the checked report and may resume after irregular
// shapes. The first invalid row exceeds a one-issue prefix on its own.
const trustedModel = lc.object({
  id: lc.uint32().gt(0), score: lc.float64().between(0, 100), active: lc.boolean(),
});
const trustedPlan = trustedModel.compile();
const good = Object.freeze({ id: 1, score: -0, active: true });
const failures = Object.freeze({ id: 0, score: 101, active: false });
const trustedRows = Object.freeze([
  good, failures, good, { id: 1.5, score: -1, active: 1 },
  { id: 0, score: 'wrong', active: false }, // discard partial count on fallback
  { id: 0, active: true }, { ...good, x: 0 }, false, good,
  Object.assign(Object.create(null), { active: true, score: NaN, id: 2 ** 32 }),
  { id: 3, score: 0, active: null }, good,
]);
const trustedExpected = [
  [1n, 'id', 'lower_bound'], [1n, 'score', 'upper_bound'],
  [3n, 'id', 'type_mismatch'], [3n, 'score', 'lower_bound'], [3n, 'active', 'type_mismatch'],
  [4n, 'id', 'lower_bound'], [4n, 'score', 'type_mismatch'],
  [5n, 'id', 'lower_bound'], [5n, 'score', 'missing_field'], [6n, 'extra_field'],
  [7n, 'invalid_row'], [9n, 'id', 'out_of_range'], [9n, 'score', 'non_finite'],
  [10n, 'active', 'null_not_allowed'],
];
for (const schema of [trustedModel, trustedPlan]) {
  for (const maxErrors of [0, 1, 2, 5, 100]) {
    const options = { trusted: true, maxErrors };
    const result = schema.validateRecords(trustedRows, options);
    assert.deepEqual(result, schema.validateRecords(trustedRows, { maxErrors }));
    assert.equal(result.rowsExamined, 12n);
    assert.equal(result.errorCount, 14n);
    assert.deepEqual(result.errors.map(e => [e.row, ...e.path, e.code]), trustedExpected.slice(0, maxErrors));
    assert.deepEqual(schema.validateRecords(trustedRows, { ...options, memoryBudgetBytes: result.managedBytes }), result);
    assert.throws(() => schema.validateRecords(trustedRows, { ...options, memoryBudgetBytes: result.managedBytes - 1 }),
      { code: 'memory_budget' });
  }
  assert.deepEqual(schema.validateRecords(trustedRows, { trusted: true, summarize: true }),
    schema.validateRecords(trustedRows, { summarize: true }));
  assert.deepEqual(schema.validateRecord(failures, { trusted: true }), schema.validateRecord(failures));
  assert.equal(schema.validateRecords([], { trusted: true }).rowsExamined, 0n);
  assert.throws(() => schema.validateRecords([good, , good], { trusted: true }), { code: 'invalid_records' });
  assert.throws(() => schema.validateRecords([good], { trusted: 1 }), { code: 'invalid_options' });
  assert.throws(() => schema.validateJson('[]', { trusted: true }), { code: 'invalid_options' });
  assert.throws(() => schema.validateRecords([failures, { ...good, score: 'a'.repeat(1048577) }],
    { trusted: true, maxErrors: 0 }), { code: 'limit_exceeded' });
}
function checkTrustedAccessPolicy() {
  const getter = { get id() { assert.fail('getter read'); }, score: 2, active: true };
  assert.throws(() => trustedPlan.validateRecords([getter]), { code: 'invalid_records' });
  assert.throws(() => trustedPlan.validateRecords([getter], { trusted: false }), { code: 'invalid_records' });
  assert.throws(() => trustedPlan.validateRecords([getter], { trusted: true, maxRows: 0 }), { code: 'limit_exceeded' });
  assert.throws(() => trustedPlan.validateRecords([getter], { trusted: true, memoryBudgetBytes: 1 }), { code: 'memory_budget' });
  assert.deepEqual(trustedPlan.validateRecords([good], { trusted: true }), trustedPlan.validateRecords([good]));
  assert.throws(() => trustedPlan.validateRecords([getter]), { code: 'invalid_records' });
}
checkTrustedAccessPolicy();

// Deployments can prohibit dynamic compilation. Trusted calls must still
// produce the same checked reports in that environment.
require('node:child_process').execFileSync(process.execPath, ['--disallow-code-generation-from-strings', '-e', `
  const { lc } = require('licanius');
  const model = lc.object({ n: lc.uint8().positive() });
  const rows = [{ n: 2 }, { n: 0 }];
  require('node:assert/strict').deepEqual(model.validateRecords(rows, { trusted: true }), model.validateRecords(rows));
`], { cwd: __dirname });

const trickyName = "q']; throw Error('field was executed'); //";
const bounds = lc.object({
  a: lc.int8().gt(-5).lt(7).alias(trickyName), b: lc.uint16(), c: lc.float32().nullable(),
});
const boundaryRows = [
  { [trickyName]: -4, b: 65535, c: null }, { [trickyName]: -5, b: 65536, c: 0.1 },
  { [trickyName]: 7, b: -1, c: Infinity }, { [trickyName]: 6, b: 0, c: -0 },
];
for (const maxErrors of [0, 1, 100]) {
  const result = bounds.validateRecords(boundaryRows, { maxErrors, trusted: true });
  assert.equal(result.errorCount, 6n);
  assert.deepEqual(result, bounds.validateRecords(boundaryRows, { maxErrors }));
  assert.deepEqual(Readings.validateRecords(mixed, { maxErrors, trusted: true }),
    Readings.validateRecords(mixed, { maxErrors }));
}
const custom = lc.object({ x: lc.int32().oneOf([2, 4]) });
assert.equal(custom.validateRecords([{ x: 3 }], { maxErrors: 0, trusted: true }).errorCount, 1n);
assert.deepEqual(host.validateRecords(records, { trusted: true }), host.validateRecords(records));
assert.deepEqual(plan.validateRecords(portableRows, { trusted: true }), plan.validateRecords(portableRows));
assert.equal(encoded.validateRecords([{ dictionary: 0n, runs: 0n }], { trusted: true }).errorCount, 2n);

// A list can contribute a length failure and multiple nested findings to
// the same top-level field. Check ordering across fast runs and fallback.
const Basket = lc.object({
  id: lc.uint64().ge(9007199254740993n),
  buyer: lc.object({ name: lc.string().minLength(1).alias('label') }).nullable(),
  items: lc.list(lc.object({
    sku: lc.string().startsWith('A').endsWith('!').contains('🧪'),
    qty: lc.int64().positive().multipleOf(2n),
  }).nullable()).maxLength(2),
});
const basket = Object.freeze({
  id: 9007199254740993n, buyer: Object.freeze({ label: '李' }),
  items: Object.freeze([null, Object.freeze({ sku: 'A🧪!', qty: 2n })]),
});
const badBasket = {
  id: 9007199254740992n, buyer: { label: '' },
  items: [{ sku: 'A!', qty: 3n }, null, { sku: '🧪!', qty: -2n }],
};
const baskets = [basket, badBasket, { ...basket, buyer: null }, { ...basket, buyer: {} }, badBasket];
const badPaths = [
  ['id', 'lower_bound'], ['buyer', 'name', 'min_length'], ['items', 'max_length'],
  ['items', 0, 'sku', 'substring_missing'], ['items', 0, 'qty', 'not_multiple_of'],
  ['items', 2, 'sku', 'prefix_mismatch'], ['items', 2, 'qty', 'lower_bound'],
];
const basketErrors = [...badPaths.map(p => [1n, ...p]), [3n, 'buyer', 'name', 'missing_field'],
  ...badPaths.map(p => [4n, ...p])];
for (const maxErrors of [0, 1, 7, 8, 100]) {
  const options = { maxErrors, trusted: true };
  const result = Basket.validateRecords(baskets, options);
  assert.deepEqual(result, Basket.validateRecords(baskets, { maxErrors }));
  assert.equal(result.errorCount, 15n);
  assert.deepEqual(result.errors.map(e => [e.row, ...e.path, e.code]), basketErrors.slice(0, maxErrors));
  assert.equal(Basket.validateRecords(baskets, { ...options, memoryBudgetBytes: result.managedBytes }).errorCount, 15n);
  assert.throws(() => Basket.validateRecords(baskets, { ...options, memoryBudgetBytes: result.managedBytes - 1 }),
    { code: 'memory_budget' });
}
function checkTrustedNestedValues() {
  const item = { sku: 'A🧪!', qty: 4n };
  const rows = [
    { ...basket, id: (1n << 64n) - 1n, items: [item] },
    { ...basket, items: [null, { ...item, sku: 'A\ud800🧪!' }] },
    { ...basket, items: [{ qty: 4n }] },
    { ...basket, items: [{ ...item, extra: true }] },
    { ...basket, id: 1n << 64n },
  ];
  const report = Basket.validateRecords(rows, { trusted: true });
  assert.deepEqual(report, Basket.validateRecords(rows));
  assert.deepEqual(report.errors.map(e => [e.row, ...e.path, e.code]), [
    [1n, 'items', 1, 'sku', 'invalid_unicode'],
    [2n, 'items', 0, 'sku', 'missing_field'],
    [3n, 'items', 0, 'extra_field'],
    [4n, 'id', 'out_of_range'],
  ]);
  const accessor = { get sku() { assert.fail('nested getter read'); }, qty: 4n };
  assert.throws(() => Basket.validateRecord({ ...basket, items: [accessor] }), { code: 'invalid_records' });
}
checkTrustedNestedValues();

function trustedParity(schema, rows, count) {
  for (const maxErrors of [0, 1, 100]) {
    const result = schema.validateRecords(rows, { trusted: true, maxErrors });
    assert.equal(result.errorCount, BigInt(count));
    assert.deepEqual(result, schema.validateRecords(rows, { maxErrors }));
  }
}

// A substituted key keeps the same width. Even after the cap, discard
// partial counts and diagnose both the missing field and the extra key.
const keyed = lc.object({
  entry: lc.object({ ordinal: lc.uint32().positive(), probeCode: lc.string().nullable() }),
}).compile();
const keyedRows = [
  { entry: Object.assign(Object.create(null), { probeCode: null, ordinal: 1 }) },
  { entry: { ordinal: 1, other: 'ok' } },
  { entry: { ordinal: 0, other: 'x' } },
  { entry: { probeCode: 'ok', ordinal: 2 } },
];
trustedParity(keyed, keyedRows, 5);
// Change the prototype *after* the scanner is cached. A missing key must
// never resolve to an inherited value, even through a non-enumerable getter.
for (const enumerable of [false, true]) {
  Object.defineProperty(Object.prototype, 'probeCode', {
    configurable: true, enumerable, get() { throw new Error('read inherited field'); },
  });
  try {
    trustedParity(keyed, keyedRows, 5);
  } finally {
    delete Object.prototype.probeCode;
  }
}
trustedParity(lc.object({ toString: lc.string() }), [{ toString: 'ok' }, { other: 'x' }], 2);
trustedParity(lc.object({ entry: lc.object({ '0': lc.uint8() }) }),
  [{ entry: { 0: 3 } }, { entry: new Uint8Array([3]) }], 1);
// Check every position around the flat scanner's inline/builtin cutoff.
// Include both valid surrogate endpoints and unrelated units that set the mask.
const flatStrings = [];
for (const size of [4, 5, 7, 8, 9, 10]) {
  for (const pair of ['\ud800\udc00', '\udbff\udfff', '\u8000\u5800',
    '\ud800x', 'x\udfff', '\udc00\ud800', '\ud800\udbff']) {
    for (let pos = 0; pos <= size - 2; pos++) {
      flatStrings.push(Object.freeze({ text: 'a'.repeat(pos) + pair + '李'.repeat(size - 2 - pos) }));
    }
  }
}
const invalidRows = flatStrings.flatMap(({ text }, i) => text.isWellFormed() ? [] : [BigInt(i)]);
for (const text of [lc.string(), lc.string().minLength(1)]) {
  const schema = lc.object({ text });
  trustedParity(schema, flatStrings, invalidRows.length);
  const report = schema.validateRecords(flatStrings, { trusted: true, maxErrors: flatStrings.length });
  assert.deepEqual(report.errors.map(issue => issue.row), invalidRows);
  assert(report.errors.every(issue => issue.code === 'invalid_unicode'));
}
// Straddle the short-string cutoff with valid pairs and lone surrogates.
trustedParity(lc.object({ text: lc.string() }), [
  { text: '' }, { text: '\ud7ff\ue000' }, { text: '李'.repeat(32) },
  { text: '\u8000\u5800' }, // combined bits look like a surrogate
  { text: 'a'.repeat(30) + '🧪' }, { text: 'a'.repeat(31) + '🧪' },
  { text: '\ud800a' }, { text: 'a'.repeat(31) + '\udfff' }, { text: 'a'.repeat(32) + '\ud800' },
], 3);
// Exercise the short-string scanner and transitions to general validation.
const nonempty = lc.string().minLength(1);
const labels = lc.object({ name: nonempty, city: nonempty }).compile();
const label = Object.freeze({ name: 'Mina', city: '東京' });
const labelRows = Array(1025).fill(label);
labelRows[255] = { name: 'a', city: 'abc' };
labelRows[256] = { city: '', name: '' };
labelRows[300] = { name: '\u8000', city: 'ab' };
labelRows[301] = { name: 'ab', city: '\u5800' };
labelRows[511] = { name: 'a🧪b', city: 'abcde' };
labelRows[512] = { name: 'a\ud800bc', city: 'abc\udfff' };
labelRows[769] = { name: 'ok', other: 'x' };
labelRows[1024] = { ...label, city: '' };
Object.freeze(labelRows);
trustedParity(labels, labelRows, 7);
assert.deepEqual(labels.validateRecords(labelRows, { trusted: true }).errors.map(
  e => [e.row, e.path[0], e.code]), [
  [256n, 'name', 'min_length'], [256n, 'city', 'min_length'],
  [512n, 'name', 'invalid_unicode'], [512n, 'city', 'invalid_unicode'],
  [769n, 'city', 'missing_field'], [769n, undefined, 'extra_field'],
  [1024n, 'city', 'min_length'],
]);
for (const width of [1, 8, 9]) {
  const keys = Array.from({ length: width }, (_, i) => 'k' + i);
  const plan = lc.object(Object.fromEntries(keys.map(k => [k, nonempty])));
  const row = Object.fromEntries(keys.map(k => [k, 'x']));
  trustedParity(plan, [row, { ...row, [keys.at(-1)]: '\udfff' }, { ...row, k0: 0 }, row], 2);
}
trustedParity(lc.object({ label: nonempty.alias(trickyName) }),
  [{ [trickyName]: 'ok' }, { [trickyName]: '' }], 1);
for (const constrained of [nonempty.maxLength(1), nonempty.maxByteLength(2),
  nonempty.startsWith('z'), nonempty.endsWith('z'), nonempty.contains('z'), nonempty.oneOf(['z'])]) {
  trustedParity(lc.object({ value: constrained }), [{ value: '東京' }], 1);
}
trustedParity(lc.object({ value: nonempty.notBlank() }), [{ value: ' ' }], 1);
assert.throws(() => labels.validateRecord({ name: 'x'.repeat(1048576), city: 'y' },
  { trusted: true, maxErrors: 0 }), { code: 'limit_exceeded' });

// Cross two batches of 64 failing rows, splitting some rows at the cap.
// The first and last fields use opposite ends of both eight-bit masks.
const textKeys = Array.from({ length: 8 }, (_, i) => 'f' + i);
const textPlan = lc.object(Object.fromEntries(textKeys.map(k => [k, nonempty]))).compile();
const textRow = Object.freeze(Object.fromEntries(textKeys.map(k => [k, 'x'])));
const textRows = Array(1300).fill(textRow);
const textFindings = [];
for (let i = 0; i < 129; i++) {
  const at = 9 + 10 * i;
  const first = i % 2 ? '' : 'x\ud800', last = i % 2 ? '\udfff' : '';
  textRows[at] = Object.freeze({ ...textRow, f0: first, f7: last });
  textFindings.push([BigInt(at), 'f0', first ? 'invalid_unicode' : 'min_length'],
    [BigInt(at), 'f7', last ? 'invalid_unicode' : 'min_length']);
}
Object.freeze(textRows);
for (const maxErrors of [0, 1, 7, 8, 9, 127, 128, 129, 255, 258, 300]) {
  const opts = { trusted: true, maxErrors };
  const result = textPlan.validateRecords(textRows, opts);
  assert.equal(result.errorCount, 258n);
  assert.equal(result.rowsExamined, 1300n);
  assert.deepEqual(result.errors.map(e => [e.row, e.path[0], e.code]), textFindings.slice(0, maxErrors));
  assert.deepEqual(result, textPlan.validateRecords(textRows, { maxErrors }));
  assert.deepEqual(textPlan.validateRecords(textRows, { ...opts, memoryBudgetBytes: result.managedBytes }), result);
  assert.throws(() => textPlan.validateRecords(textRows, { ...opts, memoryBudgetBytes: result.managedBytes - 1 }),
    { code: 'memory_budget' });
}
const emptyLabel = Object.freeze({ city: '', name: '' });
// An interrupted four-row group must replay earlier rows with pending
// surrogate bits. Exercise all lanes, chunk boundaries and short tails.
for (const offset of [0, 1, 2, 3, 1020, 1021, 1022, 1023, 1024]) {
  for (const [next, failures] of [
    [label, 0], [emptyLabel, 2], [{ name: '🧪', city: 'abcde' }, 0],
    [{ name: 0, city: 'ok' }, 1], [{ name: 'ok', other: '' }, 2], [null, 1],
  ]) {
    const rows = Array(offset + 5).fill(label);
    rows[offset] = { name: 'x\udfff', city: 'ok' };
    rows[offset + 1] = next;
    rows[offset + 2] = { name: '\ud800', city: '\udfff' };
    trustedParity(labels, Object.freeze(rows), failures + 3);
  }
}
const combinedBits = [
  { name: '\u8000', city: 'x' }, label, { name: 'x', city: '\u5800' }, label,
];
for (const tail of [0, 1, 2, 3]) {
  const rows = [...combinedBits, ...Array(4 + tail).fill(label)];
  rows[rows.length - 1] = { name: 'ok', city: '\udfff' };
  trustedParity(labels, rows, 1);
}
// After the detail batch, consecutive short failures switch to dense
// counting. A later shape or type mismatch must replay the entire row.
const denseRows = Object.freeze([
  ...Array(66).fill(emptyLabel), label, { name: '', city: 'ok' },
  { name: '🧪', city: '\ud800' }, { name: 'a'.repeat(8), city: 'x'.repeat(8) + '\udfff' },
  { name: '\udfff', city: '' }, { name: '', city: 1 }, emptyLabel, emptyLabel,
  { name: '', other: '' }, emptyLabel, emptyLabel, { ...emptyLabel, extra: 'x' }, label,
]);
trustedParity(labels, denseRows, 153);
for (const maxErrors of [127, 128, 129, 153, 154]) {
  const result = labels.validateRecords(denseRows, { trusted: true, maxErrors });
  assert.equal(result.errorCount, 153n);
  assert.deepEqual(result, labels.validateRecords(denseRows, { maxErrors }));
}
for (const maxErrors of [0, 100]) {
  const prefix = Array(66).fill(emptyLabel);
  const fit = { name: '', city: 'x'.repeat(1048576 - 8) };
  const options = { trusted: true, maxErrors };
  assert.equal(labels.validateRecords([...prefix, fit], options).errorCount, 133n);
  assert.throws(() => labels.validateRecords([...prefix, { ...fit, city: fit.city + 'x' }], options),
    { code: 'limit_exceeded' });
}
for (const width of [1, 8]) {
  const keys = textKeys.slice(0, width);
  const plan = lc.object(Object.fromEntries(keys.map(key => [key, nonempty])));
  const bad = Object.freeze(Object.fromEntries(keys.map(key => [key, ''])));
  const rows = Array(200).fill(bad);
  rows[130] = { ...bad, f0: 'valid' };
  rows[131] = { ...bad, [keys.at(-1)]: '\ud800' };
  trustedParity(plan, rows, 200 * width - 1);
}
// Finish a full 1,024-row prefix, then switch between isolated and
// consecutive failures. A changed key interrupts the counting loop.
const chunkRows = Array(4098).fill(label);
for (const i of [1024, 1025, 2047, 2048, 2049, 4096, 4097]) chunkRows[i] = emptyLabel;
chunkRows[2050] = { name: 'x', other: 'y' };
trustedParity(labels, Object.freeze(chunkRows), 16);
assert.deepEqual(labels.validateRecords(chunkRows, { trusted: true }).errors.map(e => e.row),
  [1024n, 1025n, 2047n, 2048n, 2049n, 2050n, 4096n, 4097n].flatMap(i => [i, i]));

// Templates must retain the declared name and bounded path, even when
// aliases differ and multiple fields have the same displayed prefix.
const longName = '💡'.repeat(80);
const aliasedText = lc.object({
  [longName + 'a']: nonempty.alias(trickyName),
  [longName + 'b']: nonempty.alias('second'),
}).compile();
const repeatedText = Array.from({ length: 20 }, (_, i) => Object.freeze({
  second: i % 2 ? '' : '\ud800', [trickyName]: i % 2 ? '\udfff' : '',
}));
const compactReport = aliasedText.validateRecords(repeatedText, { trusted: true });
assert.deepEqual(compactReport, aliasedText.validateRecords(repeatedText));
assert.equal(Object.hasOwn(compactReport, 'issueRefs'), false);
assert.equal(compactReport.errorCount, 40n);
assert(Object.isFrozen(compactReport) && Object.isFrozen(compactReport.errors));
for (const issue of compactReport.errors) {
  assert(Object.isFrozen(issue) && Object.isFrozen(issue.path));
  assert.equal(issue.pathTruncated, true);
}
assert.notEqual(compactReport.errors[0].path, compactReport.errors[4].path);
assert.deepEqual(compactReport.errors.slice(0, 4).map(e => [e.row, e.fieldIndex, e.code]), [
  [0n, 0, 'min_length'], [0n, 1, 'invalid_unicode'],
  [1n, 0, 'invalid_unicode'], [1n, 1, 'min_length'],
]);

const interrupted = [label, emptyLabel, { city: '\ud800', name: '' }, { name: '🧪', city: 'x' },
  { name: 'abcde', city: '' }, { name: '', other: '' }, { ...label, city: 0 },
  { name: '\u8000', city: '\u5800' }, ...Array(140).fill(emptyLabel), label];
trustedParity(labels, interrupted, 289);
assert.deepEqual(labels.validateRecords(interrupted, { trusted: true, summarize: true }),
  labels.validateRecords(interrupted, { summarize: true }));
for (const maxErrors of [0, 100]) {
  assert.throws(() => labels.validateRecords([emptyLabel, label, { name: '', city: 'x'.repeat(1048576) }],
    { trusted: true, maxErrors }), { code: 'limit_exceeded' });
}

// Two nested paths share both a root and leaf name. A skipped nullable
// object must not shift the second leaf's declaration ordinal.
const part = lc.object({ id: lc.uint32().positive(), name: nonempty.alias(trickyName) });
const branches = lc.object({ order: lc.object({ left: part.nullable(), right: part }) }).compile();
const badPart = Object.freeze({ [trickyName]: '', id: 0 });
const makeOrder = (left, right) => Object.freeze({ order: Object.freeze({ right, left }) });
const bothBad = makeOrder(badPart, badPart);
const badRight = makeOrder(null, Object.freeze({ id: 0, [trickyName]: '\ud800' }));
const repeatedOrders = Object.freeze(Array(60).fill([bothBad, badRight]).flat());
trustedParity(branches, repeatedOrders, 360);
for (const maxErrors of [7, 8, 97, 98, 99, 128, 360, 361]) {
  const opts = { trusted: true, maxErrors };
  const report = branches.validateRecords(repeatedOrders, opts);
  assert.deepEqual(report, branches.validateRecords(repeatedOrders, { maxErrors }));
  assert.equal(Object.hasOwn(report, 'issueRefs'), false);
  assert.equal(new Set(report.errors.map(e => e.path)).size, report.errors.length);
  assert(report.errors.every(e => Object.isFrozen(e) && Object.isFrozen(e.path)));
  assert.deepEqual(report.errors.slice(0, 6).map(e => [e.row, e.path.join('.'), e.code]), [
    [0n, 'order.left.id', 'lower_bound'], [0n, 'order.left.name', 'min_length'],
    [0n, 'order.right.id', 'lower_bound'], [0n, 'order.right.name', 'min_length'],
    [1n, 'order.right.id', 'lower_bound'], [1n, 'order.right.name', 'invalid_unicode'],
  ]);
  assert.deepEqual(branches.validateRecords(repeatedOrders,
    { ...opts, memoryBudgetBytes: report.managedBytes }), report);
  assert.throws(() => branches.validateRecords(repeatedOrders,
    { ...opts, memoryBudgetBytes: report.managedBytes - 1 }), { code: 'memory_budget' });
}
// Later fields force whole-row replay after provisional findings.
const replay = [bothBad, makeOrder(badPart, { id: 0, other: '' }),
  makeOrder(badPart, { id: null, [trickyName]: 0 }), badRight];
trustedParity(branches, replay, 15);
assert.deepEqual(branches.validateRecords(replay, { trusted: true, summarize: true }),
  branches.validateRecords(replay, { summarize: true }));
const nestedNumbers = lc.object({ child: lc.object({ id: lc.uint64().positive(), ok: lc.boolean() }) });
trustedParity(nestedNumbers, [0n, -1n, 1n << 100n, 1n, 42].map(id => ({ child: { id, ok: 1 } })), 9);
const nestedText = lc.object({ child: lc.object({ x: nonempty, y: lc.string().maxLength(1) }) });
trustedParity(nestedText, [32, 33, 1, 2].map(n => ({ child: { x: '', y: 'a'.repeat(n) } })), 7);
for (const maxErrors of [0, 100]) {
  assert.throws(() => nestedText.validateRecords([{ child: { x: '', y: 'a'.repeat(1048576) } }],
    { trusted: true, maxErrors }), { code: 'limit_exceeded' });
}

// Check fixed one-key objects before and after the detail cap. Null is
// allowed here, but an absent key or a second key still needs diagnostics.
const singleKey = lc.object({ customer: lc.object({ name: lc.string().nullable() }).nullable() });
trustedParity(singleKey, [
  {}, { customer: null }, { customer: {} }, { customer: { name: null } },
  { customer: { other: 'x' } }, { customer: { name: 'ok', other: 'x' } },
  { customer: { name: 'ok' }, other: 'x' },
], 6);
const customer = lc.object({ customer: lc.object({ id: lc.uint32(), name: lc.string() }) });
trustedParity(customer, [
  0, -0, 2 ** 31, 2 ** 32 - 1, -1, 2 ** 32, 2 ** 32 + 1, 1.5, NaN, Infinity, 1n, '1',
].map(id => ({ customer: { id, name: '李' } })), 8);
trustedParity(lc.object({ id: lc.uint32().gt(1).le(6).multipleOf(2), tag: lc.string() }),
  [0, 1, 2, 3, 6, 8].map(id => ({ id, tag: 'ok' })), 4);
// Exceed the per-string estimate without exceeding the real byte limit.
// The nullable field and a multibyte key still contribute their key bytes.
const split = lc.object({ a: lc.string(), b: lc.string().alias('李').nullable() });
const share = Math.floor((1048576 - 4) / 6);
trustedParity(split, [
  { a: '李'.repeat(share), 李: '李'.repeat(share) },
  { a: 'x'.repeat(share + 1), 李: null },
  { a: 'x'.repeat(1048576 - 4), 李: '' },
], 0);
for (const trusted of [false, true]) {
  assert.throws(() => split.validateRecord({ a: 'x'.repeat(1048576 - 3), 李: '' },
    { trusted, maxErrors: 0 }), { code: 'limit_exceeded' });
}
trustedParity(lc.object({
  a: lc.string().exactLength(2).exactByteLength(5),
  b: lc.string().notBlank(),
  c: lc.string().oneOf(['hi', trickyName]),
}), [
  { a: 'a🧪', b: '\ufeff', c: trickyName }, { a: 'a🧪', b: '\u0085', c: 'hi' },
  { a: 'ab', b: 'y', c: 'no' }, { a: '🧪', b: 'z', c: '\ud800' },
], 5);
trustedParity(lc.object({
  a: lc.int64().ne(-1n), b: lc.uint64().oneOf([9007199254740993n, 18446744073709551615n]),
}), [
  { a: -(1n << 63n), b: 18446744073709551615n }, { a: -1n, b: 9007199254740992n },
  { a: 1n << 63n, b: 1n << 64n }, { a: 1, b: -1n }, { a: 0n, b: 9007199254740993n },
], 6);
trustedParity(lc.object({ matrix: lc.list(lc.list(lc.uint8().positive()).minLength(1)).nullable() }),
  [{ matrix: [[0, 256, 0], [], [1, 2]] }, { matrix: null }, { matrix: [[1], [2]] }], 4);
trustedParity(lc.object({ value: lc.string().pattern('^a+$') }), [{ value: 'a' }, { value: 'b' }], 1);
const strings = lc.object({ x: lc.list(lc.string().minLength(1)) });
const directCount = { trusted: true, maxErrors: 0 };
assert.equal(strings.validateRecord({ x: Array(4094).fill('') }, directCount).errorCount, 4094n);
assert.throws(() => strings.validateRecord({ x: Array(4095).fill('') }, directCount), { code: 'limit_exceeded' });
assert.throws(() => strings.validateRecord({ x: ['a', , 'b'] }, directCount), { code: 'invalid_records' });
assert.equal(strings.validateRecord({ x: ['a'.repeat(1048575)] }, directCount).valid, true);
assert.throws(() => strings.validateRecord({ x: ['a'.repeat(1048576)] }, directCount), { code: 'limit_exceeded' });
assert.throws(() => strings.validateRecord({ x: ['', '🧪'.repeat(262144)] }, directCount), { code: 'limit_exceeded' });


// Phase 0.16 portable conversion and ownership, with the peer absent.
{
  const ids = ['9007199254740992', '9007199254740993', '0', '18446744073709551616', 'bad'];
  const rows = ids.map(order_id => ({ order_id }));
  const first = [9007199254740992n, 9007199254740993n];
  const order = lc.objectEntries([['order_id', lc.uint64().ge(1n)]]).compile({ name: 'Order' });
  assert.deepEqual(order.exportContract(), readFileSync(join(process.argv[2], 'phase16-order.json')));
  const loaded = loadContract(order.exportContract());
  const copy = order.exportContract();
  copy.fill(0);
  assert.deepEqual(loaded.exportContract(), order.exportContract());
  assert.deepEqual(lc.objectEntries([['10', lc.int32()], ['2', lc.int32()]]).outputKeys(), ['10', '2']);
  assert.throws(() => lc.objectEntries([['a', lc.int32()], ['a', lc.int32()]]), { code: 'invalid_contract' });
  const opts = { coerce: true, summarize: true };
  const codes = ['lower_bound', 'out_of_range', 'invalid_token'];
  function check(run) {
    for (const maxErrors of [0, 1, 2, 4, 100]) {
      const { report, output } = run({ ...opts, maxErrors });
      assert.equal(output, null);
      assert.equal(report.rowsExamined, 5n);
      assert.equal(report.errorCount, 3n);
      assert.equal(report.truncated, maxErrors < 3);
      assert.deepEqual(report.errors.map(e => e.code), codes.slice(0, maxErrors));
      assert.deepEqual(report.errors.map(e => e.row), [2n, 3n, 4n].slice(0, maxErrors));
      assert.deepEqual(report.failureSummary.map(e => e.code), [...codes].sort());
    }
  }
  for (const model of [order, loaded]) {
    for (const [normalize, source] of [[model.normalizeRecords, rows],
      [model.normalizeColumns, { order_id: ids }], [model.normalizeJson, JSON.stringify(rows)]]) {
      assert.deepEqual(normalize(source).report.errors.map(e => e.code), Array(5).fill('type_mismatch'));
      check(config => normalize(source, config));
    }
    check(config => model.readRecords(() => rows.values()).normalize(config));
    assert.deepEqual(model.normalizeRecords(rows.slice(0, 2), opts).output.map(x => x.order_id), first);
    assert.deepEqual(model.normalizeColumns({ order_id: ids.slice(0, 2) }, opts).output.order_id, first);
    assert.deepEqual(model.normalizeJson('[{"order_id":9007199254740992},{"order_id":9007199254740993}]').output.map(x => x.order_id), first);
    assert.equal(model.validateRecord({ order_id: 1 }).valid, false);
    for (const width of ['Utf8', 'LargeUtf8', 'Utf8View']) {
      const read = label => readFileSync(join(process.argv[2], 'phase16-' + label + '-' + width + '.arrow'));
      const source = read('orders');
      const textSources = { order_id: width };
      assert.equal(model.validateIpc(source, { textSources }).errors[0].code, 'physical_type');
      check(config => model.normalizeIpc(source, { ...config, textSources }));
      const controls = model.normalizeIpc(read('controls'), { ...opts, textSources });
      assert.deepEqual(controls.report.errors.map(e => e.row), [3n, 4n, 5n]);
      assert.equal(controls.output, null);
      const good = read('orders-pass');
      const config = { ...opts, textSources };
      assert.equal(model.checkSchemaIpc(good, config).rowsExamined, 0n);
      const output = model.normalizeIpc(good, config).output;
      assert.throws(() => model.normalizeIpc(good, { ...config, maxOutputBytes: output.length - 1 }), { code: 'limit_exceeded' });
      good.fill(0);
      assert.equal(model.validateIpc(output).valid, true);
    }
  }
  const named = lc.object({ order_id: lc.uint64().alias('orderId', { accept: ['id'] }) });
  const input = { id: ids[1] };
  const declared = named.normalizeRecord(input, opts).output;
  const alias = named.normalizeRecord(input, { ...opts, names: 'alias' }).output;
  assert.equal(declared.order_id, first[1]);
  assert.equal(alias.orderId, first[1]);
  assert.equal(named.validateRecord(declared).errors[0].code, 'forbidden_name');
  assert.equal(named.validateRecord(alias).valid, true);
  let reads = 0;
  const column = [0];
  Object.defineProperty(column, '0', { get() { reads++; } });
  assert.throws(() => named.validateColumns({ orderId: column, ignored: [] }), { code: 'invalid_records' });
  assert.equal(reads, 0);
  const log = [];
  const reader = order.readRecords(() => {
    log.push('acquire');
    return (function* () { for (const row of rows) { log.push('pull'); yield row; } })();
  }, { release() { log.push('release'); } });
  assert.equal(reader.checkSupport().supported, true);
  const estimate = reader.estimateWorkspace();
  assert.throws(() => reader.validate({ memoryBudgetBytes: estimate.requiredBytes - 1 }), { code: 'memory_budget' });
  assert.throws(() => reader.normalize({ maxOutputBytes: 63 }), { code: 'limit_exceeded' });
  assert.deepEqual(log, []);
  assert.throws(() => reader.validate({ ...opts, maxRows: 2 }), { code: 'limit_exceeded' });
  assert.deepEqual(log.splice(0), ['acquire', 'pull', 'pull', 'pull', 'release']);
  reader.open();
  assert.throws(() => reader.normalize({ ...opts, maxOutputBytes: 64 }), { code: 'limit_exceeded' });
  assert.throws(() => reader.validate(), { code: 'reader_state' });
  reader.close();
  assert.deepEqual(log, ['acquire', 'pull', 'release']);
  const failure = new Error('producer failed');
  const producer = order.readRecords(function* () { yield rows[0]; yield rows[1]; throw failure; });
  assert.throws(() => producer.validate({ ...opts, maxRows: 2 }), e => e === failure);
  assert.equal(order.readRecords([rows[4], rows[0]]).normalize({ ...opts, maxOutputBytes: 64 }).report.errorCount, 1n);
}
{
  const entry = lc.object({ issued: lc.date32(), posted: lc.timestamp('ns', 'UTC'), amount: lc.decimal(18, 2) });
  const good = { issued: '1969-12-31', posted: '1969-12-31T23:59:59.999999Z', amount: '90071992547409.93' };
  const bad = { issued: '2025-02-29', posted: '1969-12-31T23:59:59.999999999Z', amount: '1.001' };
  const opts = { coerce: true };
  assert.equal(entry.validateRecord(good).errorCount, 3n);
  const result = entry.normalizeRecord(good, opts).output;
  assert.equal(result.issued.days, -1n);
  assert.equal(result.posted.ticks, -1000n);
  assert.equal(result.amount.coefficient, 9007199254740993n);
  assert.equal(entry.validateRecord(result).valid, true);
  for (const normalized of [entry.normalizeRecords([good, bad], opts),
    entry.normalizeColumns(Object.fromEntries(Object.keys(good).map(k => [k, [good[k], bad[k]]])), opts),
    entry.normalizeJson(JSON.stringify([good, bad]), opts)]) {
    assert.equal(normalized.output, null);
    assert.deepEqual(normalized.report.errors.map(e => e.code), ['invalid_token', 'precision_loss', 'precision_loss']);
  }
  for (const width of ['Utf8', 'LargeUtf8', 'Utf8View']) {
    const source = readFileSync(join(process.argv[2], 'phase16-entry-' + width + '.arrow'));
    const textSources = Object.fromEntries(Object.keys(good).map(key => [key, width]));
    const output = entry.normalizeIpc(source, { ...opts, textSources }).output;
    source.fill(0);
    assert.equal(entry.validateIpc(output).valid, true);
  }
}
{
  const { predicates } = JSON.parse(readFileSync(join(process.argv[2], 'rules.json')));
  const model = lc.object({ left: lc.int32(), right: lc.int32() }).compile({ predicates });
  const rows = [{ left: 0, right: 1 }, { left: 2, right: 1 }];
  for (const report of [model.validateRecords(rows), model.validateJson(JSON.stringify(rows)),
    model.validateColumns({ left: [0, 2], right: [1, 1] })]) {
    assert.equal(report.errorCount, 1n);
    assert.equal(report.errors[0].row, 1n);
    assert.equal(report.errors[0].ruleId, 'less');
  }
}
{
  const schema = lc.object({ items: lc.list(lc.object({ n: lc.int32().positive() })).jsonFormat() });
  const json = '[{"n":2}]';
  const values = [json, '[{"n":0}]', '[{"n":0},', Buffer.from(json)];
  for (const result of [schema.normalizeRecords(values.map(items => ({ items }))),
    schema.normalizeColumns({ items: values })]) {
    assert.equal(result.output, null);
    assert.deepEqual(result.report.errors.map(e => [e.row, e.code, e.path]), [
      [1n, 'lower_bound', ['items', 0, 'n']], [2n, 'invalid_json', ['items']],
    ]);
  }
  assert.equal(schema.normalizeRecord({ items: json }).output.items[0].n, 2);
  assert.equal(schema.normalizeColumns({ items: [Buffer.from(json)] }).output.items[0][0].n, 2);
  assert.equal(schema.estimateWorkspace('columns').estimate, 'unknown');
  assert.equal(schema.validateColumns(null, { summarize: true }).unsupported.feature, 'embedded_summary');
}
{
  const exact = loadContract(readFileSync(join(process.argv[2], 'exact.json')));
  const source = readFileSync(join(process.argv[2], 'phase16-wide.arrow'));
  const output = exact.normalizeIpc(source).output;
  source.fill(0);
  assert.equal(exact.validateIpc(output).valid, true);
  const interval = lc.monthDayNanoInterval().component('days', lc.int32().ge(0));
  assert.equal(lc.object({ interval }).inspect().root.fields[0].rules[0].kind, 'component');
  const { predicates } = JSON.parse(readFileSync(join(process.argv[2], 'rules.json')));
  const rule = { ...predicates[0], kind: 'item', scope: { kind: 'field', path: ['items'] } };
  const model = lc.object({ items: lc.list(lc.object({ left: lc.int32().positive(), right: lc.int32() })) })
    .compile({ predicates: [rule] });
  const items = [{ left: 0, right: 0 }, { left: 2, right: 1 }, { left: 'bad', right: 1 }];
  const opts = { coerce: true, summarize: true };
  const rows = [{ items }];
  const workspace = model.estimateWorkspace('columns', opts).requiredBytes;
  assert.throws(() => model.validateColumns({ items: [items] }, { ...opts, memoryBudgetBytes: workspace - 1 }),
    { code: 'memory_budget' });
  const columns = model.validateColumns({ items: [items] }, { ...opts, memoryBudgetBytes: workspace });
  assert.equal(columns.managedBytes, workspace);
  for (const result of [columns, model.validateRecords(rows, opts), model.validateJson(JSON.stringify(rows), opts)]) {
    assert.deepEqual(result.errors.map(e => [e.ruleId, e.path]), [
      ['less', ['items', 0]], [null, ['items', 0, 'left']], ['less', ['items', 1]], [null, ['items', 2, 'left']],
    ]);
  }
}
{
  const schema = lc.object({ order_id: lc.uint64().positive() });
  const data = [{ order_id: 1n }, { order_id: 2n }];
  assert.throws(() => schema.normalizeRecords(data.slice(0, 1), { maxOutputBytes: 223 }), { code: 'limit_exceeded' });
  assert.equal(schema.normalizeRecords(data.slice(0, 1), { maxOutputBytes: 224 }).output[0].order_id, 1n);
  const borrowed = data.values();
  const single = schema.readRecords(borrowed);
  assert.throws(() => single.validate({ maxRows: 0 }), { code: 'limit_exceeded' });
  assert.equal(borrowed.next().value.order_id, 2n);
  assert.throws(() => single.validate(), { code: 'reader_state' });
  const reusable = schema.readRecords(data).open();
  assert.equal(reusable.validate().rowsExamined, 2n);
  assert.equal(reusable.validate().rowsExamined, 2n);
  reusable.close();
  const factory = schema.readRecords(function* () {
    const shared = { order_id: 1n };
    yield shared;
    shared.order_id++;
    yield shared;
  });
  assert.deepEqual(factory.normalize({ maxRows: 2 }).output.map(row => row.order_id), [1n, 2n]);
  assert.equal(factory.validate().rowsExamined, 2n);
  assert.equal(schema.readRecords([].values()).validate({ maxRows: 0 }).rowsExamined, 0n);
  const aliased = lc.object({ x: lc.int32().positive().alias('X', { accept: ['alt'] }), y: lc.int32() });
  const opts = { summarize: true };
  const conflict = aliased.validateJson('[{"X":0,"y":1,"alt":2}]', opts);
  assert.deepEqual(conflict.failureSummary.map(g => g.code), ['duplicate_field']);
  const metadata = aliased.validateColumns({ X: [0], alt: [2], y: ['bad'] }, opts);
  assert.equal(metadata.rowsExamined, 0n);
  assert.deepEqual(metadata.errors.map(e => e.code), ['duplicate_field']);
}
{
  const opts = { coerce: true };
  const flag = lc.object({ x: lc.boolean() });
  for (const x of [2, 2n, -1, -1n]) {
    assert.equal(flag.validateRecord({ x }, opts).errors[0].code, 'out_of_range');
  }
  assert.equal(flag.validateRecord({ x: '2' }, opts).errors[0].code, 'invalid_token');
  for (const field of [lc.int32(), lc.uint32(), lc.float32(), lc.float64(), lc.boolean()]) {
    const model = lc.object({ x: field });
    for (const x of [2n ** 64n, -(2n ** 63n) - 1n]) {
      assert.equal(model.validateRecord({ x }, opts).errors[0].code, 'out_of_range');
      assert.equal(model.validateRecord({ x }).errors[0].code, 'type_mismatch');
    }
  }
  const floats = lc.object({ x: lc.float64() });
  const result = floats.normalizeJson('[{"x":-0},{"x":-0.0},{"x":-0e0},{"x":"-0"}]', opts);
  result.report.raiseForErrors();
  assert.deepEqual(result.output.map(row => row.x), [0, -0, -0, -0]);
}
{
  const model = lc.object({ m: lc.object({ a: lc.int32() }) });
  const m = { a: 1, z: 2 };
  for (const maxErrors of [0, 1]) {
    const opts = { summarize: true, maxErrors };
    for (const report of [model.validateRecords([{ m }], opts), model.validateColumns({ m: [m] }, opts),
      model.validateJson(JSON.stringify([{ m }]), opts)]) {
      assert.deepEqual(report.failureSummary.map(g => [g.field, g.code, g.count]), [[null, 'extra_field', 1n]]);
      assert.deepEqual(report.errors.map(e => [e.path, e.scope, e.field, e.fieldIndex, e.sourceName]),
        maxErrors ? [[['m'], 'row', null, null, 'z']] : []);
    }
  }
}

// Scope findings precede the leaf findings even if only one detail fits.
{
  const { predicates } = JSON.parse(readFileSync(join(process.argv[2], 'rules.json')));
  const fields = lc.object({ left: lc.int32().positive(), right: lc.int32() });
  const row = { left: 0, right: 0 };
  const plan = fields.compile({ predicates });
  const nested = lc.object({ items: lc.list(fields) }).compile({ predicates: [
    { ...predicates[0], kind: 'item', scope: { kind: 'field', path: ['items'] } },
  ] });
  for (const maxErrors of [0, 1, 2, 100]) {
    const options = { maxErrors, summarize: true };
    for (const report of [
      plan.validateRecords([row], options), plan.validateJson(JSON.stringify([row]), options),
      plan.validateColumns({ left: [0], right: [0] }, options),
      nested.validateRecord({ items: [row] }, options),
    ]) {
      assert.equal(report.errorCount, 2n);
      assert.deepEqual(report.errors.map(e => e.code), ['predicate_failed', 'lower_bound'].slice(0, maxErrors));
    }
  }
}

// Logical record domains and JSON nulls do not require a text conversion.
{
  for (const [field, x] of [
    [lc.date64(), -86400000n], [lc.time32('s'), 1n], [lc.time64('us'), 2n],
    [lc.duration('ns'), -1000n], [lc.yearMonthInterval(), [4n]],
    [lc.dayTimeInterval(), [2n, 3n]], [lc.monthDayNanoInterval(), [1n, 2n, 3n]],
    [lc.largeString(), 'héllo'], [lc.largeBinary(), new Uint8Array([1, 2])],
  ]) {
    const plan = loadContract(lc.object({ x: field.nullable() }).exportContract());
    const rows = plan.normalizeRecords([{ x }, { x: null }]).output;
    assert.deepEqual(rows.map(r => r.x), [x, null]);
    if (typeof x === 'object') assert.notEqual(rows[0].x, x);
    assert.equal(plan.validateRecords(rows).valid, true);
    assert.deepEqual(plan.normalizeColumns({ x: [x] }).output.x, [x]);
    assert.equal(plan.normalizeJson('[{"x":null}]').output[0].x, null);
    assert.equal(plan.validateJson('[{"x":0}]').errors[0].code, 'type_mismatch');
  }
  assert.equal(lc.object({ x: lc.date64() }).validateRecord({ x: 1n }).errors[0].code, 'out_of_range');
  assert.equal(lc.object({ x: lc.time32('s') }).validateRecord({ x: 86400n }).errors[0].code, 'out_of_range');
  const interval = lc.object({ x: lc.dayTimeInterval().component('days', lc.int32().positive()) });
  assert.equal(interval.validateRecord({ x: [0n, 2n] }).errors[0].component, 'days');
  assert.equal(interval.validateRecord({ x: [1n] }).errors[0].code, 'type_mismatch');
  assert.equal(lc.object({ x: lc.largeString() }).normalizeJson('[{"x":"abc"}]').output[0].x, 'abc');
}

// Resolve the entire outer object before decoding any tentative spelling.
{
  const model = lc.object({ x: lc.object({ a: lc.int32() }).jsonFormat().alias('X', { accept: ['alt'] }) });
  const X = '{"a":' + '1'.repeat(1025) + '}';
  assert.throws(() => model.validateRecord({ X }), { code: 'limit_exceeded' });
  for (const [other, code] of [[{ alt: '{}' }, 'duplicate_field'], [{ x: '{}' }, 'forbidden_name']]) {
    for (const row of [{ X, ...other }, { ...other, X }]) {
      const result = model.normalizeRecord(row);
      assert.equal(result.output, null);
      assert.deepEqual(result.report.errors.map(e => e.code), [code]);
    }
  }
  const minimum = model.validateRecords([]).managedBytes;
  const log = [];
  const reader = model.readRecords(() => {
    log.push('open');
    return (function* () { log.push('pull'); yield { X: '{}' }; })();
  });
  assert.throws(() => reader.validate({ memoryBudgetBytes: minimum - 1 }), { code: 'memory_budget' });
  assert.deepEqual(log, []);
  assert.throws(() => reader.validate({ memoryBudgetBytes: minimum }), { code: 'memory_budget' });
  assert.deepEqual(log, ['open', 'pull']);
}
{
  const model = lc.object({ x: lc.int32() });
  for (const explicit of [true, false]) {
    for (const [method, config] of [['validate', { maxRows: 0 }], ['normalize', { maxOutputBytes: 64 }]]) {
      let closed = 0;
      function* source() { try { yield { x: 1 }; } finally { closed++; } }
      const reader = model.readRecords(source);
      if (explicit) reader.open();
      assert.throws(() => reader[method](config), { code: 'limit_exceeded' });
      reader.close();
      assert.equal(closed, 1);
    }
  }
  let released = 0;
  const owned = model.readRecords(() => [][Symbol.iterator](), { release() { released++; } });
  assert.equal(owned.validate().valid, true);
  assert.equal(released, 1);
}

// Compare independently authored declarations with the installed Python export.
{
  const expected = readFileSync(join(process.argv[2], 'phase16-arrow-fields.json'));
  const schema = lc.object({
    text: lc.largeString(), blob: lc.largeBinary(),
    labels: lc.list(lc.list(lc.largeString())), amounts: lc.list(lc.decimal32(7, 2)),
  }).compile({ name: 'ArrowFields' });
  assert.deepEqual(schema.exportContract(), expected);
  assert.deepEqual(loadContract(expected).exportContract(), expected);
  for (const encoded of [lc.int32().dictionary('int8'), lc.int32().runEnd('int16')]) {
    assert.equal(lc.object({ x: encoded }).validateRecord({ x: 1 }).valid, true);
    for (const x of [lc.list(encoded), lc.object({ value: encoded })]) {
      const nested = lc.object({ x }).compile();
      assert.equal(nested.checkSupport('ipc').supported, true);
      assert.equal(nested.checkSupport('records').supported, false);
    }
  }
}
{
  const payload = lc.object({ x: lc.int32() }).jsonFormat();
  const nested = lc.object({ payload });
  let opens = 0;
  const overlap = lc.object({ outer: nested.jsonFormat() });
  assert.throws(() => overlap.readRecords(() => { opens++; return []; }).validate(),
    { code: 'invalid_contract' });
  assert.equal(opens, 0);
  const model = lc.object({ outer: nested, sibling: payload });
  assert.equal(model.validateRecord({ outer: { payload: '{"x":1}' }, sibling: '{"x":2}' }).valid, true);
  for (const reason of [model.checkSupport('json').reason, model.estimateWorkspace('json').reason,
    model.validateJson('[]').unsupported, model.normalizeJson('[]').report.unsupported]) {
    assert.equal(reason.feature, 'embedded_format');
    assert.deepEqual(reason.path, ['outer', 'payload']);
  }
}
{
  const model = lc.object({ i: lc.int32(), f: lc.float64(), b: lc.boolean(), d: lc.date32(), t: lc.string() });
  const row = Object.fromEntries(['i', 'f', 'b', 'd', 't'].map(k => [k, '\ud800']));
  const columns = Object.fromEntries(Object.entries(row).map(([k, v]) => [k, [v]]));
  for (const coerce of [false, true]) {
    const code = coerce ? 'invalid_token' : 'type_mismatch';
    for (const result of [model.normalizeRecord(row, { coerce }), model.normalizeColumns(columns, { coerce }),
      model.normalizeJson(JSON.stringify([row]), { coerce })]) {
      assert.equal(result.output, null);
      assert.equal(result.report.errorCount, 5n);
      assert.deepEqual(result.report.errors.map(e => e.code), [code, code, code, code, 'invalid_unicode']);
    }
  }
  const extra = lc.object({ x: lc.int32() }).validateColumns({ x: [1], z: [2] });
  assert.deepEqual(extra.errors.map(e => [e.path, e.field, e.sourceName]), [[[], null, 'z']]);
}

// A named zone blocks host timestamps before acquisition. JSON still checks tokens.
{
  const model = lc.object({ event: lc.object({ at: lc.timestamp('us', 'Europe/Paris') }) });
  for (const coerce of [false, true]) {
    const options = { coerce };
    for (const route of ['record', 'records', 'columns']) {
      for (const result of [model.checkSupport(route, options), model.estimateWorkspace(route, options)]) {
        assert.equal(result.supported, false);
        assert.equal(result.reason.feature, 'record_timestamp_timezone');
        assert.deepEqual(result.reason.path, ['event', 'at']);
      }
    }
    let opens = 0;
    const reader = model.readRecords(() => { opens++; return []; });
    for (const result of [reader.normalize(options), model.normalizeColumns(null, options)]) {
      assert.equal(result.output, null);
      assert.equal(result.report.rowsExamined, 0n);
      assert.equal(result.report.unsupported.feature, 'record_timestamp_timezone');
    }
    assert.equal(opens, 0);
    assert.equal(model.checkSupport('json', options).supported, true);
    assert.equal(model.validateJson(JSON.stringify([{ event: { at: '\ud800' } }]), options)
      .errors[0].code, 'type_mismatch');
  }
  for (const timezone of [null, 'UTC']) {
    assert.equal(lc.object({ at: lc.timestamp('us', timezone) }).checkSupport('records').supported, true);
  }
}
{
  const model = lc.object({ x: lc.boolean() });
  const values = [0, 1, 1.5, -0.5, 2];
  const rows = values.map(x => ({ x }));
  const options = { coerce: true };
  for (const report of [model.validateRecords(rows, options), model.validateColumns({ x: values }, options),
    model.validateJson(JSON.stringify(rows), options)]) {
    assert.equal(report.errorCount, 3n);
    assert.deepEqual(report.errors.map(e => [e.row, e.code]), [
      [2n, 'type_mismatch'], [3n, 'type_mismatch'], [4n, 'out_of_range'],
    ]);
  }
}
{
  const options = { coerce: true };
  for (const field of [lc.date64(), lc.time32('s'), lc.time64('us'), lc.duration('ns'),
    lc.yearMonthInterval(), lc.dayTimeInterval(), lc.monthDayNanoInterval(), lc.decimal32(7, -2)]) {
    const model = lc.object({ x: field });
    const values = ['bad', '\ud800'];
    const rows = values.map(x => ({ x }));
    for (const report of [model.validateRecords(rows, options), model.validateColumns({ x: values }, options),
      model.validateJson(JSON.stringify(rows), options)]) {
      assert.deepEqual(report.errors.map(e => e.code), ['type_mismatch', 'type_mismatch']);
    }
  }
}

{
  const decimal = lc.decimal128(20, 2);
  const schema = lc.object({
    a: decimal.eq(2n ** 63n - 1n), b: decimal.eq(2n ** 63n),
    c: decimal.eq(2n ** 64n - 1n), d: decimal.eq(2n ** 64n),
  }).compile({ name: 'DecimalBounds' });
  const expected = readFileSync(join(process.argv[2], 'decimal-bounds.json'));
  assert.deepEqual(schema.exportContract(), expected);
  assert.deepEqual(loadContract(expected).exportContract(), expected);
}

for (const file of ['phase16-arrow-fields.json', 'phase16-order.json']) {
  const expected = readFileSync(join(process.argv[2], file));
  const input = JSON.parse(expected);
  for (const field of input.root.fields) {
    if (input.family === 'arrow') delete field.family;
    else field.family = 'base';
  }
  assert.deepEqual(loadContract(Buffer.from(JSON.stringify(input))).exportContract(), expected);
}

{
  const model = lc.object({ x: lc.int32().alias('X', { accept: ['alt'] }) }).compile();
  const rows = [{ X: 1, alt: 2 }, { alt: 2, X: 1 }, { x: 1 }, { X: 1, x: 2 }];
  for (const report of [model.validateRecords(rows), model.validateJson(JSON.stringify(rows))]) {
    assert.equal(report.errorCount, 4n);
    assert.deepEqual(report.errors.map(e => [e.row, e.field, e.path, e.code, e.sourceName]), [
      [0n, 'x', ['x'], 'duplicate_field', 'alt'],
      [1n, 'x', ['x'], 'duplicate_field', 'X'],
      [2n, 'x', ['x'], 'forbidden_name', 'x'],
      [3n, 'x', ['x'], 'forbidden_name', 'x'],
    ]);
  }
}

// Phase 17. Read the producer's actual physical layout with no Arrow JS peer.
{
  const read = name => readFileSync(join(process.argv[2], 'phase17-' + name));
  const mixed = lc.objectEntries([
    ['runs', lc.int32().runEnd('int16')], ['order_id', lc.stringView().minLength(12)],
  ]).compile();
  assert.deepEqual(mixed.validateIpc(read('runs-before-view.arrow')).errors.map(e => e.row), [3n, 5n]);
  const scores = lc.object({ score: lc.int32().positive() }).compile({ extra: 'ignore' });
  const titles = lc.object({ title: lc.stringView().minLength(4) }).compile({ extra: 'ignore' });
  for (const layout of ['large-list', 'fixed-list', 'list-view', 'large-list-view', 'map', 'runs', 'union']) {
    const batch = read('ignored-' + layout + '.arrow');
    for (const plan of [scores, titles]) {
      assert.deepEqual(plan.validateIpc(batch).errors.map(e => e.row), [1n], layout);
    }
  }
  for (const layout of ['list-view', 'large-list-view']) {
    for (const defect of ['offset', 'size', 'range']) {
      const batch = read('ignored-' + layout + '-' + defect + '.arrow');
      assert.equal(scores.checkSchemaIpc(batch).valid, true);
      assert.throws(() => scores.validateIpc(batch, { maxErrors: 0 }), { code: 'invalid_ipc' });
    }
  }
  const widths = [8, 16, 32, 64];
  const keys = labels => labels.flatMap(label => widths.map(width => `dictionary-${label}-${width}`));
  for (const layout of [...keys(['valid', 'masked']), 'dense-valid', 'sparse-valid']) {
    assert.equal(scores.validateIpc(read('ignored-' + layout + '.arrow')).rowsExamined, 3n, layout);
  }
  for (const layout of ['delta', 'replacement']) {
    assert.equal(scores.validateIpc(read('ignored-dictionary-' + layout + '.arrow')).rowsExamined, 6n, layout);
  }
  for (const layout of ['dictionary-orphan-delta', 'dictionary-shrunk',
    ...keys(['high', 'negative']), 'dense-high', 'dense-negative', 'dense-id', 'sparse-id']) {
    const batch = read('ignored-' + layout + '.arrow');
    assert.equal(scores.checkSchemaIpc(batch).valid, true);
    assert.throws(() => scores.validateIpc(batch, { maxErrors: 0 }), { code: 'invalid_ipc' }, layout);
  }
  const reference = read('reference.json');
  assert.equal(require('node:crypto').createHash('sha256').update(reference).digest('hex'),
    '362a8f35f1ecc0ac388fefc1885ab835669cab10f24f890b87439cd68ff7d8ea');
  const direct = lc.objectEntries([['order_id', lc.uint64().ge(1n)]]).compile({ name: 'Order' });
  const text = lc.object({ order_id: lc.stringView().minLength(12) });
  assert.deepEqual(text.validateIpc(read('empty.arrow')).errors.map(e => [e.row, e.code]),
    [[3n, 'min_length'], [5n, 'min_length']]);
  const config = { coerce: true, textSources: { order_id: 'Utf8View' }, summarize: true };
  for (const plan of [direct, loadContract(reference)]) {
    assert.deepEqual(plan.exportContract(), reference);
    for (const route of ['record', 'records']) {
      for (const trusted of [true, false]) {
        for (const inspect of [plan.checkSupport, plan.estimateWorkspace]) {
          assert.equal(inspect(route, { operation: 'validate', trusted }).supported, true);
          assert.equal(inspect(route, { operation: 'normalize' }).supported, true);
          assert.throws(() => inspect(route, { operation: 'normalize', trusted }), { code: 'invalid_options' });
        }
        const normalize = route === 'record' ? plan.normalizeRecord : plan.normalizeRecords;
        assert.throws(() => normalize(null, { trusted }), { code: 'invalid_options' });
      }
    }
    for (const inspect of [plan.checkSupport, plan.estimateWorkspace]) {
      const schema = { operation: 'check_schema' };
      assert.equal(inspect('table', schema).reason.feature, 'schema_check_route');
      for (const bad of [{ workers: 0 }, { coerce: true }, { textSources: { unknown: 'Utf8View' } }]) {
        assert.throws(() => inspect('table', { ...schema, ...bad }), { code: 'invalid_options' });
      }
      for (const route of ['record', 'records', 'columns', 'json']) {
        assert.equal(inspect(route, schema).reason.feature, 'schema_check_route');
        assert.throws(() => inspect(route, { ...schema, maxErrors: 2 ** 32 }), { code: 'invalid_options' });
      }
    }
    const good = read('first.arrow');
    const strict = plan.validateIpc(good, { textSources: config.textSources });
    assert.equal(strict.rowsExamined, 0n);
    assert.deepEqual(strict.errors.map(e => e.code), ['physical_type']);
    const opts = { ...config, operation: 'normalize' };
    assert.deepEqual(plan.estimateWorkspace('ipc', opts), {
      supported: true, estimate: 'unknown', requiredBytes: null, categories: [],
    });
    assert.equal(plan.checkSupport('table', opts).supported, false);
    assert.equal(plan.checkSchemaIpc(good, config).valid, true);
    const { output } = plan.normalizeIpc(good, config);
    assert.equal(plan.normalizeIpc(good, { ...config, maxOutputBytes: output.length }).report.valid, true);
    assert.throws(() => plan.normalizeIpc(good, { ...config, maxOutputBytes: output.length - 1 }), { code: 'limit_exceeded' });
    for (const file of ['split.arrow', 'empty.arrow']) {
      const bytes = read(file);
      for (const maxErrors of [0, 1, 2, 3, 4, 100]) {
        const options = { ...config, maxErrors, maxBatches: 3 };
        const norm = plan.normalizeIpc(bytes, options);
        assert.equal(norm.output, null);
        for (const report of [plan.validateIpc(bytes, options), norm.report]) {
          assert.equal(report.rowsExamined, 6n);
          assert.equal(report.errorCount, 3n);
          assert.equal(report.truncated, maxErrors < 3);
          assert.deepEqual(report.errors.map(e => [e.row, e.code]), [
            [3n, 'lower_bound'], [4n, 'out_of_range'], [5n, 'invalid_token'],
          ].slice(0, maxErrors));
          assert.deepEqual(report.failureSummary.map(g => [g.code, g.count]), [
            ['invalid_token', 1n], ['lower_bound', 1n], ['out_of_range', 1n],
          ]);
        }
      }
    }
    assert.throws(() => plan.validateIpc(read('empty.arrow'), { ...config, maxBatches: 2 }), { code: 'limit_exceeded' });
    for (const run of [plan.validateIpc, plan.normalizeIpc]) {
      assert.throws(() => run(read('late.arrow'), { ...config, maxErrors: 1 }), { code: 'invalid_ipc' });
      assert.equal(plan.validateIpc(good, config).valid, true);
    }
  }
  const scalars = lc.object({
    absent: lc.nullType().nullable(), half: lc.float16().ge(-0),
    code: lc.fixedSizeBinary(2).oneOf([Buffer.from('AB')]),
    blob: lc.binaryView().exactLength(12), title: lc.stringView().maxLength(6),
  }).compile({ name: 'Scalars' });
  for (const plan of [scalars, loadContract(read('scalars.json'))]) {
    assert.deepEqual(plan.exportContract(), read('scalars.json'));
    const input = read('scalars.arrow');
    const result = plan.validateIpc(input);
    assert.deepEqual(result.errors.map(e => [e.row, e.code]), [
      [0n, 'min_length'], [1n, 'lower_bound'], [1n, 'not_in_set'], [1n, 'max_length'],
      [2n, 'non_finite'], [2n, 'null_not_allowed'], [2n, 'max_length'],
    ]);
    assert.equal(plan.validateIpc(input, { memoryBudgetBytes: result.managedBytes }).errorCount, 7n);
    assert.throws(() => plan.validateIpc(input, { memoryBudgetBytes: result.managedBytes - 1 }), { code: 'memory_budget' });
    for (const route of ['json', 'records', 'record', 'columns', 'table']) {
      assert.equal(plan.checkSupport(route).supported, false);
      assert.equal(plan.checkSupport(route, { operation: 'check_schema' }).supported, false);
    }
    assert.equal(plan.checkSupport('ipc', { operation: 'check_schema' }).supported, true);
    const options = { operation: 'normalize', names: 'alias', maxOutputBytes: 0 };
    const support = plan.checkSupport('ipc', options);
    assert.equal(support.supported, false);
    assert.deepEqual(support.reason.path, ['absent']);
    assert.deepEqual(plan.estimateWorkspace('ipc', options), support);
    const rejected = plan.normalizeIpc(null);
    assert.equal(rejected.output, null);
    assert.deepEqual(rejected.report.unsupported, support.reason);
    assert.equal(rejected.report.copiedIpcBytes, 0);
    assert.equal(plan.checkSupport('ipc').supported, true);
    for (const bad of [{ operation: 'unknown' }, { names: 'alias' }, { operation: 'validate', maxOutputBytes: 1 }]) {
      assert.throws(() => plan.checkSupport('ipc', bad), { code: 'invalid_options' });
    }
  }
  const nested = lc.object({ items: lc.list(lc.stringView().maxByteLength(12)) });
  assert.deepEqual(nested.validateIpc(read('items.arrow')).errors.map(e => e.path), [['items', 0], ['items', 1]]);
  for (const width of [null, -1, 1.5, true, 2 ** 31]) {
    assert.throws(() => lc.fixedSizeBinary(width), { code: 'invalid_contract' });
  }
  assert.throws(() => lc.float16().ge(0.1), { code: 'invalid_contract' });
  for (const [type, field] of [['text', lc.stringView()], ['bytes', lc.binaryView()]]) {
    const required = lc.object({ x: field }), nullable = lc.object({ x: field.nullable() });
    const target = lc.object({ x: lc.uint64().nullable() });
    for (const mode of ['padding', 'span', 'utf8', 'control']) {
      const masked = read(type + '-' + mode + '-1.arrow');
      const present = read(type + '-' + mode + '-3.arrow');
      const before = Buffer.from(masked);
      assert.equal(nullable.validateIpc(masked).valid, true);
      assert.deepEqual(required.validateIpc(masked).errors.map(e => e.code), ['null_not_allowed']);
      const valid = mode === 'control' || (type === 'bytes' && mode === 'utf8');
      for (const maxErrors of [0, 1]) {
        if (valid) assert.equal(nullable.validateIpc(present, { maxErrors }).valid, true);
        else assert.throws(() => nullable.validateIpc(present, { maxErrors }), { code: 'invalid_ipc' });
        if (type === 'text') {
          const opts = { coerce: true, textSources: { x: 'Utf8View' }, maxErrors };
          assert.equal(target.validateIpc(masked, opts).valid, true);
          assert.equal(target.validateIpc(target.normalizeIpc(masked, opts).output).valid, true);
          if (!valid) assert.throws(() => target.normalizeIpc(present, opts), { code: 'invalid_ipc' });
        }
      }
      assert.deepEqual(masked, before);
    }
  }
}

for (const name of ['view', 'largeview', 'large', 'fixed', 'map', 'dense', 'sparse', 'replay']) {
  const file = ext => readFileSync(join(process.argv[2], 'phase18-' + name + ext));
  const model = loadContract(file('.json'));
  const input = file('.arrow');
  assert.equal(model.checkSchemaIpc(input).valid, true);
  assert.equal(model.validateIpc(input).stage, 'data');
}

// Phase 19 checks use the same contract bytes for authored and loaded plans.
{
  const layers = [['run_end', 'int16'], ['dictionary', 'int8']];
  const items = lc.list(lc.int32().gt(0));
  const qty = items.encodingChain(layers);
  layers[0][1] = 'int32';
  const repeated = loadContract(readFileSync(join(process.argv[2], 'phase19-empty.json')));
  const read = name => readFileSync(join(process.argv[2], 'phase19-' + name + '.arrow'));
  for (const [name, field] of [
    ['text', lc.string()], ['large', lc.largeString()], ['view', lc.stringView()], ['binary', lc.binaryView()],
  ]) {
    for (const [storage, encode] of [
      ['dict', item => item.dictionary('int8')],
      ['runs', item => item.runEnd('int16')],
    ]) {
      const bytes = read('masked-' + name + '-' + storage);
      const before = Buffer.from(bytes);
      const model = lc.object({ x: encode(field.nullable()) });
      const result = model.validateIpc(bytes);
      assert.equal(result.valid, true);
      assert.deepEqual(lc.object({ x: encode(field) }).validateIpc(bytes).errors.map(e => [e.row, e.code]),
        [[0n, 'null_not_allowed']]);
      assert.equal(model.validateIpc(bytes, { memoryBudgetBytes: result.managedBytes }).valid, true);
      assert.throws(() => model.validateIpc(bytes, { memoryBudgetBytes: result.managedBytes - 1 }),
        { code: 'memory_budget' });
      assert.deepEqual(bytes, before);
      assert.throws(() => model.validateIpc(read('live-' + name + '-' + storage)), { code: 'invalid_ipc' });
    }
  }
  for (const [name, wrap, segment] of [
    ['list', item => lc.list(item), 0],
    ['struct', a => lc.object({ a }), 'a'],
  ]) {
    for (const [storage, encode] of [
      ['dict', field => field.dictionary('int8')],
      ['runs', field => field.runEnd('int16')],
    ]) {
      const bytes = read('null-' + name + '-' + storage);
      const validate = item => lc.object({ x: encode(wrap(item)) }).validateIpc(bytes);
      assert.equal(validate(lc.int32().nullable()).valid, true);
      const required = validate(lc.int32());
      assert.deepEqual(required.errors.map(e => [e.row, e.path, e.code]),
        [[0n, ['x', segment], 'null_not_allowed']]);
    }
  }
  const lists = lc.list(lc.int32()).runEnd('int32').minLength(1);
  for (const [name, model, path] of [
    ['empty', repeated, ['items']],
    ['wrapped', lc.object({ row: lc.object({ items: lists }) }), ['row', 'items']],
    ['sibling', lc.object({ items: lists, other: lc.nullType().nullable() }), ['items']],
  ]) {
    const large = model.validateIpc(read(name), { maxErrors: 3, maxLogicalVisits: 0, summarize: true });
    assert.equal(large.errorCount, 2000000000n);
    assert.deepEqual(large.errors.map(e => [e.row, e.path]), [0n, 1n, 2n].map(row => [row, path]));
    assert.equal(large.failureSummary[0].count, large.errorCount);
  }
  const pair = lc.object({ a: lc.int32(), b: lc.int32() });
  const view = lc.object({ x: pair.dictionary('int8'), y: lc.stringView().minLength(10) });
  const result = view.validateIpc(read('view'));
  assert.deepEqual(result.errors.map(e => [e.row, e.path, e.code]), [[0n, ['y'], 'min_length']]);
  const keep = lc.object({ y: lc.int32() }).compile({ extra: 'ignore' });
  const options = { maxErrors: 0, maxLogicalVisits: 0 };
  for (const label of ['map-dict', 'map-runs', 'bad-text', 'bad-large']) {
    assert.throws(() => keep.validateIpc(read(label), options), { code: 'invalid_ipc' }, label);
  }
  const valid = read('map-unused');
  const budget = keep.validateIpc(valid, options).managedBytes;
  assert.throws(() => keep.validateIpc(valid, { ...options, memoryBudgetBytes: budget - 1 }),
    { code: 'memory_budget' });
  assert.equal(keep.validateIpc(valid, { ...options, memoryBudgetBytes: budget }).valid, true);
  assert.throws(() => items.encodingChain([['dictionary', 'int8']]));
  assert.throws(() => lc.object({ qty }).dictionary('int8').compile());
  const adjacent = lc.string().encodingChain([['dictionary', 'int8'], ['dictionary', 'int8']]);
  const adjacentPlan = lc.object({ adjacent });
  assert.equal(adjacentPlan.checkSupport('table').supported, true);
  assert.equal(adjacentPlan.checkSupport('buffers').supported, true);
  {
    const support = adjacentPlan.checkSupport('ipc');
    assert.equal(support.supported, false);
    assert.equal(support.reason.feature, 'adjacent_ipc_dictionaries');
  }
  for (const method of ['checkSchemaIpc', 'validateIpc']) {
    const report = adjacentPlan[method](new Uint8Array());
    assert.equal(report.status, 'unsupported');
    assert.equal(report.unsupported.feature, 'adjacent_ipc_dictionaries');
    assert.deepEqual(report.unsupported.path, ['adjacent']);
  }
  for (const [name, fields, rows, failures] of [
    ['Text', { sku: lc.string().dictionary('int8').minLength(2) }, 10n, [0n, 2n, 3n, 4n, 6n, 8n]],
    ['Order', { qty }, 3n, [1n, 2n]],
  ]) {
    const file = ext => readFileSync(join(process.argv[2], 'phase19-' + name.toLowerCase() + ext));
    const contract = file('.json');
    const input = file('.arrow');
    for (const model of [lc.object(fields).compile({ family: 'arrow', name }), loadContract(contract)]) {
      assert.deepEqual(Buffer.from(model.exportContract()), contract);
      assert.equal(model.checkSchemaIpc(input).valid, true);
      for (const cap of [0, 1, 100]) {
        const result = model.validateIpc(input, { maxErrors: cap, summarize: true });
        assert.equal(result.rowsExamined, rows);
        assert.equal(result.errorCount, BigInt(failures.length));
        assert.deepEqual(result.errors.map(e => e.row), failures.slice(0, cap));
        const options = { maxErrors: cap, summarize: true, memoryBudgetBytes: result.managedBytes };
        assert.equal(model.validateIpc(input, options).errorCount, result.errorCount);
        assert.throws(() => model.validateIpc(input, { ...options, memoryBudgetBytes: result.managedBytes - 1 }),
          { code: 'memory_budget' });
      }
    }
  }
}

// Arrow 26.0.1 canonical extensions and lossless dictionary placement.
{
  const read = name => readFileSync(join(process.argv[2], 'phase20-' + name + '.arrow'));
  const raw = readFileSync(join(process.argv[2], 'phase20-frame.json'));
  const dimensions = [2, null];
  const image = lc.variableShapeTensor(lc.int32(), { rank: 2, uniformShape: dimensions, permutation: [0, 1] });
  dimensions[0] = 7;
  const frame = lc.object({ image }).compile({ name: 'Frame', family: 'arrow' });
  const issues = r => r.errors.map(e => [e.row, e.path, e.code]);
  for (const model of [frame, loadContract(raw)]) {
    assert.deepEqual(Buffer.from(model.exportContract()), raw);
    for (const label of ['pass', 'short', 'null']) {
      const input = read(label);
      const maxLogicalVisits = label === 'short' ? 17 : 18;
      assert.equal(model.checkSchemaIpc(input).valid, true);
      const result = model.validateIpc(input, { maxLogicalVisits, maxIpcBytes: input.length });
      assert.equal(result.rowsExamined, 3n);
      assert.deepEqual(issues(result), label === 'pass' ? [] : [[1n, ['image'], 'invalid_tensor_shape']]);
      for (const opts of [{ maxLogicalVisits: maxLogicalVisits - 1 }, { maxIpcBytes: input.length - 1 }]) {
        assert.throws(() => model.validateIpc(input, opts), { code: 'limit_exceeded' });
      }
    }
  }
  const schema = type => lc.object({x: type}).compile({family: 'arrow'});
  for (const value of [true, false]) {
    const flags = schema(lc.bool8().eq(value));
    const expected = Array.from({length: 256}, (_, i) => i).filter(i => (i !== 128) !== value);
    for (const cap of [0, 1, 100, 256]) {
      const r = flags.validateIpc(read('bool8'), { maxErrors: cap, summarize: true, workers: 4 });
      assert.equal(r.errorCount, BigInt(expected.length));
      assert.deepEqual(issues(r), expected.slice(0, cap).map(i => [BigInt(i), ['x'], 'not_equal']));
      assert.equal(r.failureSummary[0].count, r.errorCount);
    }
    for (const route of ['records', 'columns', 'json']) assert.equal(flags.checkSupport(route).supported, false);
    assert.equal(flags.checkSupport('ipc', { operation: 'normalize' }).supported, false);
  }
  for (const [label, builder] of [['text', lc.string()], ['large', lc.largeString()], ['view', lc.stringView()]]) {
    const model = schema(lc.arrowJson(builder));
    const r = model.validateIpc(read(label));
    assert.deepEqual(issues(r), [[1n, ['x'], 'invalid_json'], [2n, ['x'], 'null_not_allowed'], [5n, ['x'], 'invalid_json']]);
    assert.equal(schema(builder).validateIpc(read(label)).errors[0].code, 'physical_type');
  }
  assert.throws(() => schema(lc.arrowJson(lc.string())).checkSchemaIpc(read('duplicate')), { code: 'invalid_ipc' });
  const names = {vendorName: 'v', typeName: 't'};
  assert.equal(schema(lc.opaque(lc.binary(), names)).validateIpc(read('opaque')).valid, true);
  assert.equal(schema(lc.arrowUuid()).validateIpc(read('uuid')).valid, true);
  assert.equal(schema(lc.fixedShapeTensor(lc.int32(), {shape:[2,3]})).validateIpc(read('fixed')).valid, true);
  assert.equal(schema(lc.fixedShapeTensor(lc.int32(), {shape:[3,2]})).validateIpc(read('fixed')).stage, 'metadata');
  assert.deepEqual(issues(schema(lc.timestampWithOffset('us')).validateIpc(read('stamp'))),
    [[2n, ['x', 'offset_minutes'], 'null_not_allowed']]);
  assert.throws(() => lc.opaque(lc.arrowUuid(), names));
  assert.throws(() => lc.arrowJson(lc.string().dictionary('int8')));
  assert.throws(() => lc.bool8().eq(1));
  for (const key of [lc.bool8(), lc.arrowJson(lc.string()), lc.opaque(lc.int8(), names)]) {
    assert.throws(() => lc.map(key, lc.int32(), {uniqueKeys:true}));
  }
  assert.throws(() => lc.fixedShapeTensor(lc.int32(), { shape: [1,,3] }));
  assert.throws(() => lc.variableShapeTensor(lc.int32(), { rank: 1, extra: true }));
  assert.throws(() => schema(lc.fixedShapeTensor(lc.int32(), { shape: [1, 1], permutation: [1, 1] })));
  const marker = (name, payload) => [
    [Buffer.from('ARROW:extension:name'), Buffer.from('arrow.' + name)],
    [Buffer.from('ARROW:extension:metadata'), Buffer.from(payload)],
  ];
  // Generated storage has one canonical spelling regardless of redundant
  // family labels or omitted labels implied by a layout or encoding.
  for (const generated of [frame, schema(lc.variableShapeTensor(lc.largeString(), {rank:2})),
    schema(lc.timestampWithOffset('ms')), schema(lc.timestampWithOffset('ms', {offsetStorage:['dictionary','int8']}))]) {
    const canonical = generated.exportContract();
    const doc = JSON.parse(canonical);
    const fields = doc.root.fields[0].type.storage.type.fields;
    for (const f of fields) {
      if (f.family === 'arrow') delete f.family;
      else f.family = 'arrow';
    }
    const load = () => loadContract(Buffer.from(JSON.stringify(doc)));
    assert.deepEqual(load().exportContract(), canonical);
    fields[1].family = 'records';
    assert.throws(load, {code:'invalid_contract'});
  }
  // A null slot can have a nonempty, unspecified payload. Slicing and the
  // validity bitmap have independent offsets. Never modify caller buffers.
  for (const [format, builder, offsets] of [
    ['u', lc.string(), Int32Array.of(0,4,5)],
    ['U', lc.largeString(), BigInt64Array.of(0n,0n,4n,5n)],
  ]) {
    for (const tagged of [false, true]) {
      const values = Buffer.from([110,117,108,108,255]);
      const model = schema((tagged ? lc.arrowJson(builder) : builder).nullable());
      const validity = Uint8Array.of(1);
      const column = { length:2, offset:offsets.length-3, validityOffset:0, validity, buffers:[offsets,values] };
      const source = { schema:{ fields:[{name:'x',format,metadata:tagged ? marker('json','') : []}] },
        batches:[{length:2,columns:[column]}] };
      const report = model.validateBuffers(source);
      assert.deepEqual([report.valid,report.rowsExamined], [true,2n]);
      assert.equal(values[4], 255);
      validity[0] = 3;
      assert.throws(() => model.validateBuffers(source), {name:'ArrowInputError',code:'invalid_buffers'});
    }
  }
  const slots = Buffer.alloc(32, 255);
  slots.fill(0, 0, 16);
  slots.writeInt32LE(4);
  slots.write('null',4);
  const view = schema(lc.arrowJson(lc.stringView()).nullable());
  const viewSource = {schema:{fields:[{name:'x',format:'vu',metadata:marker('json','')}]},
    batches:[{length:2, columns:[{length:2,validity:Uint8Array.of(1),buffers:[slots]}]}]};
  assert.equal(view.validateBuffers(viewSource).valid, true);
  assert.equal(slots[16], 255);

  const union = schema(lc.denseUnion([[0,'n',lc.int32()]]));
  const dense = {schema:{fields:[{name:'x',format:'+ud:0',children:[{name:'n',format:'i'}]}]},
    batches:[{length:1,columns:[{length:1,buffers:[Int8Array.of(0),new Uint8Array(5)],
      children:[{length:1,buffers:[Int32Array.of(7)]}]}]}]};
  assert.throws(() => union.validateBuffers(dense), {
    name:'ArrowInputError', code:'invalid_buffers', message:'partial Arrow buffer element',
  });
  dense.batches[0].columns[0].buffers[1] = Int32Array.of(0);
  assert.equal(union.validateBuffers(dense).valid, true);

  const meta = marker('opaque', '{"type_name":"t","vendor_name":"v"}');
  const keys = Int8Array.of(0, 1, 0, 1, 2);
  const columns = [{ length: 5, buffers: [keys], validity: Uint8Array.of(27),
    dictionary: { length: 4, buffers: [Int32Array.of(0,1,2,3,4), Buffer.from('abcd')] } }];
  for (const [i, declaration] of [
    lc.opaque(lc.binary(), names).dictionary('int8'), lc.opaque(lc.binary().dictionary('int8'), names),
  ].entries()) {
    const model = schema(declaration.nullable());
    assert.equal(model.checkSupport('buffers').supported, true);
    assert.equal(model.estimateWorkspace('buffers').estimate, 'unknown');
    for (const method of ['validateTable', 'validateIpc', 'checkSchemaIpc']) {
      assert.equal(model[method](null).unsupported.feature, 'ambiguous_extension_placement');
    }
    for (const j of [0, 1]) {
      const s = {fields:[{ name:'x', format:'c', metadata:j ? meta : [],
        dictionary:{format:'z', metadata:j ? [] : meta} }]};
      const input = { schema:s, batches:[{ length:5, columns }] };
      assert.equal(model.checkSchemaBuffers(s).valid, i === j);
      const r = model.validateBuffers(input, {maxIpcBytes:30});
      assert.equal(r.rowsExamined, i === j ? 5n : 0n);
      assert.deepEqual(issues(r), i === j ? [] : [[null, ['x'], 'physical_type']]);
      assert.throws(() => model.validateBuffers(input, {maxIpcBytes:29}), {code:'limit_exceeded'});
      if (i === j) {
        assert.equal(r.copiedBufferBytes, 30);
        assert.throws(() => model.validateBuffers(input, {memoryBudgetBytes:r.managedBytes-1}), {code:'memory_budget'});
        assert.equal(model.validateBuffers(input, {memoryBudgetBytes:r.managedBytes}).valid, true);
        keys[4] = 4;
        assert.throws(() => model.validateBuffers(input, {maxErrors:0}), {code:'invalid_buffers'});
        keys[4] = 2;
      }
    }
  }
  const json = schema(lc.arrowJson(lc.string()).dictionary('int8'));
  const input = { schema:{ fields:[{name:'x',format:'c',dictionary:{format:'u',metadata:marker('json','')}}] },
    batches:[{length:5,columns:[{...columns[0],dictionary:{length:4,buffers:[
      Int32Array.of(0,4,8,10,10),Buffer.from('null[1,]{}')]}}]}] };
  const r = json.validateBuffers(input, {maxErrors:0, summarize:true});
  assert.equal(r.errorCount, 3n);
  assert.deepEqual(Object.fromEntries(r.failureSummary.map(g => [g.code,g.count])), {invalid_json:2n,null_not_allowed:1n});
  // Check the same input with the marker on each dictionary value layout.
  const inline = Buffer.alloc(64);
  for (const [i, value] of ['null', '[1,]', '{}', ''].entries()) {
    inline.writeInt32LE(value.length, i * 16);
    inline.write(value, i * 16 + 4);
  }
  for (const [format, type, buffers] of [
    ['u', lc.string(), [Int32Array.of(0,4,8,10,10), Buffer.from('null[1,]{}')]],
    ['U', lc.largeString(), [BigInt64Array.of(0n,4n,8n,10n,10n), Buffer.from('null[1,]{}')]],
    ['vu', lc.stringView(), [inline]],
  ]) {
    const model = schema(lc.arrowJson(type).dictionary('int8'));
    input.schema.fields[0].dictionary.format = format;
    input.batches[0].columns[0].dictionary.buffers = buffers;
    const before = buffers.map(v => Buffer.copyBytesFrom(v));
    for (const maxErrors of [0, 1, 100]) {
      const report = model.validateBuffers(input, {maxErrors});
      assert.equal(report.errorCount, 3n);
      assert.deepEqual(issues(report), [[1n,['x'],'invalid_json'],[2n,['x'],'null_not_allowed'],
        [3n,['x'],'invalid_json']].slice(0,maxErrors));
    }
    assert.deepEqual(buffers.map(v => Buffer.copyBytesFrom(v)), before);
  }

  const text = lc.arrowJson(lc.string());
  const pair = lc.object({ x: text, y: text }).compile({family:'arrow'});
  const field = (name, payload) => ({ name, format:'u', metadata:marker('json', payload) });
  const members = n => JSON.stringify(Object.fromEntries(Array.from({length:n}, (_, i) => ['k'+i, i])));
  function emptyChecks(plan, ipc, schema) {
    return [
      [() => plan.checkSchemaIpc(ipc), 'invalid_ipc'],
      [() => plan.validateIpc(ipc), 'invalid_ipc'],
      [() => plan.checkSchemaBuffers(schema), 'invalid_buffers'],
      [() => plan.validateBuffers({schema, batches:[]}), 'invalid_buffers'],
    ];
  }
  const renamed = lc.object({x:text, y:lc.int32()}).compile({family:'arrow'});
  for (const [label, payload] of [['bytes', '{}'.padEnd(600000)], ['members', members(2049)]]) {
    const ipc = read('renamed-' + label);
    const s = {fields:[field('x', payload), {name:'z', format:'i'}]};
    for (const [check] of emptyChecks(renamed, ipc, s)) {
      assert.deepEqual(check().errors.map(e => e.code), ['missing_field', 'extra_field']);
    }
  }
  for (const [kind, format, type] of [
    ['width', '+w:3', lc.fixedSizeList(text, 2)],
    ['mode', '+us:0', lc.denseUnion([[0, 'item', text]])],
  ]) {
    const plan = schema(type);
    for (const [label, payload] of [['valid', '{}'], ['bad', '{']]) {
      const ipc = read(kind + '-' + label);
      const s = {fields:[{name:'x', format, children:[field('item', payload)]}]};
      for (const [check, code] of emptyChecks(plan, ipc, s)) {
        if (label === 'valid') assert.deepEqual(check().errors.map(e => e.code), ['physical_type']);
        else assert.throws(check, {code});
      }
    }
  }
  const nested = schema(lc.object({a:text, b:text}));
  for (const [label, payload] of [['fit', '{}'.padEnd(1048574)], ['over', '{}'.padEnd(1048575)], ['bad', '{']]) {
    const ipc = read('sibling-' + label);
    const s = {fields:[{name:'x', format:'+s', children:[field('a','[]'), field('b',payload)]}]};
    for (const [check, invalid] of emptyChecks(nested, ipc, s)) {
      if (label === 'fit') assert.deepEqual(check().errors.map(e => e.code), ['physical_type']);
      else assert.throws(check, {code:label === 'bad' ? invalid : 'limit_exceeded'});
    }
  }
  const metadataCase = (value, other) => ({ fields:[field('x',value), field('y',other)] });
  for (const [first, second, over] of [
    ['', '{}'.padEnd(1048576), '{}'.padEnd(1048577)],
    ['{}'.padEnd(524288), '{}'.padEnd(524288), '{}'.padEnd(524289)],
    ['', members(4096), members(4097)],
    [members(2048), members(2048), members(2049)],
    ['', '{"x":'+'['.repeat(31)+'0'+']'.repeat(31)+'}', '{"x":'+'['.repeat(32)+'0'+']'.repeat(32)+'}'],
  ]) {
    for (const check of [s => pair.checkSchemaBuffers(s, {maxErrors:0}),
      s => pair.validateBuffers({schema:s, batches:[]}, {maxErrors:0})]) {
      assert.equal(check(metadataCase(first, second)).valid, true);
      assert.throws(() => check(metadataCase(first, over)), {code:'limit_exceeded'});
      assert.equal(check(metadataCase(first, second)).valid, true);
    }
  }
  for (const bad of ['{"a":1,"\\u0061":2}', Buffer.of(255), '{"x":[1,]}']) {
    assert.throws(() => pair.checkSchemaBuffers(metadataCase('',bad)), {code:'invalid_buffers'});
    const keep = lc.object({x:text}).compile({family:'arrow', extra:'ignore'});
    assert.equal(keep.checkSchemaBuffers(metadataCase('',bad)).valid,true);
    const duplicate = metadataCase('',bad);
    duplicate.fields[1].metadata.push(duplicate.fields[1].metadata[0]);
    assert.throws(() => keep.checkSchemaBuffers(duplicate), {code:'invalid_buffers'});
  }
  const model = schema(text);
  const one = { fields:[field('x','')] };
  const batch = value => ({ length:1, columns:[{length:1, buffers:[Int32Array.of(0,value.length),Buffer.from(value)]}] });
  for (const [exact, excess] of [
    ['0'.padEnd(1048576), '0'.padEnd(1048577)],
    ['"'+ 'x'.repeat(262142)+'"', '"'+ 'x'.repeat(262143)+'"'],
    ['{"' + '\\n'.repeat(131071) + '":0}', '{"' + '\\n'.repeat(131071) + 'x":0}'],
    ['1'.repeat(1024), '1'.repeat(1025)],
    ['['.repeat(32)+']'.repeat(32), '['.repeat(33)+']'.repeat(33)],
    ['{'+'"k":0,'.repeat(4095)+'"k":0}', '{'+'"k":0,'.repeat(4096)+'"k":0}'],
  ]) {
    assert.equal(model.validateBuffers({schema:one,batches:[batch(exact)]}).valid,true);
    assert.throws(() => model.validateBuffers({schema:one,batches:[batch(''),batch(excess)]}, {maxErrors:0}),
      {code:'limit_exceeded'});
  }
  const bad = batch('1');
  bad.columns[0].buffers[0] = new Int32Array(new ArrayBuffer(8, {maxByteLength:16}));
  assert.throws(() => model.validateBuffers({schema:one,batches:[bad]}), {code:'unsupported_backing'});
  bad.columns[0].buffers[0] = new Int32Array(new SharedArrayBuffer(8));
  assert.throws(() => model.validateBuffers({schema:one,batches:[bad]}), {code:'invalid_buffers'});
  let touched = false;
  const getter = {get fields() {touched = true;}};
  assert.throws(() => model.checkSchemaBuffers(getter), {code:'invalid_buffers'});
  assert.equal(touched, false);
}

console.log('Verified installed CommonJS IPC, records and JSON with the optional peer absent');
