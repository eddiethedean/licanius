// Installed ESM, including an installation without apache-arrow.
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { writeFile, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { lc, loadContract } from 'licanius';

const order = lc.object({
  order_id: lc.int64(), quantity: lc.int64().ge(1n), price_cents: lc.int64().ge(0n),
});
const plan = loadContract(order.exportContract());
const header = 'order_id,quantity,price_cents\r\n';
const data = Buffer.from(header + '1,"2",100\r\n2,0,-1\r\n3,1,0\r\n4,0,25');
const accepted = Buffer.from(header + '1,"2",100\r\n3,1,0\r\n');
const options = { coerce: true, summarize: true };
const split = async function* (bytes, i) {
  yield bytes.subarray(0, i);
  yield Buffer.alloc(0);
  yield bytes.subarray(i);
};
async function collect(stream) {
  assert.equal(stream.report, null);
  const result = [];
  for await (const part of stream) result.push(part);
  return Buffer.concat(result);
}

assert.equal(order.validateCsv(data).errorCount, 12n);
assert.equal(order.normalizeCsv(data, options).output, null);
const view = Buffer.concat([Buffer.from('!'), accepted, Buffer.from('!')]).subarray(1, -1);
assert.deepEqual(plan.normalizeCsv(view, options).output.map(row => row.order_id), [1n, 3n]);
for (const maxErrors of [0, 1, 3, 100]) {
  const opts = { ...options, maxErrors };
  const control = plan.validateRecords([
    { order_id: '1', quantity: '2', price_cents: '100' }, { order_id: '2', quantity: '0', price_cents: '-1' },
    { order_id: '3', quantity: '1', price_cents: '0' }, { order_id: '4', quantity: '0', price_cents: '25' },
  ], opts);
  for (let i = 0; i <= data.length; i++) {
    const stream = plan.openValidCsv(split(data, i), opts);
    assert.deepEqual(await collect(stream), accepted);
    assert.equal(stream.rowsSkipped, 2n);
    assert.equal(stream.report.rowsExamined, 4n);
    assert.equal(stream.report.errorCount, 3n);
    assert.equal(stream.report.truncated, maxErrors < 3);
    assert.deepEqual(stream.report.errors, control.errors);
    assert.deepEqual(stream.report.failureSummary, control.failureSummary);
  }
}
const dir = await mkdtemp(join(tmpdir(), 'licanius-csv-'));
try {
  const path = join(dir, 'orders.csv');
  await writeFile(path, data);
  const opts = { ...options, chunkBytes: 1 };
  assert.equal((await plan.validateCsv({ path }, opts)).errorCount, 3n);
  assert.equal((await plan.normalizeCsv({ path }, opts)).output, null);
  assert.deepEqual(await collect(plan.openValidCsv({ path }, opts)), accepted);
} finally {
  await rm(dir, { recursive: true });
}

const text = lc.object({ x: lc.string().nullable() });
const nulls = text.normalizeCsv(Buffer.from('x\nN\nA\nNA\n"NA"\n'), { nullTokens: ['NA'] });
assert.deepEqual(nulls.output.map(r => r.x), ['N', 'A', null, 'NA']);
const pair = lc.object({ a: lc.string(), b: lc.string() });
const quote = Buffer.from('a,b\n1,"é\n""b"\r\n');
for (let i = 0; i <= quote.length; i++) {
  assert.equal((await pair.normalizeCsv(split(quote, i))).output[0].b, 'é\n"b');
}
for (const [bytes, byteOffset] of [[Buffer.from('x\na"b\n'), 3], [Buffer.from('x\n"a'), 4],
  [Buffer.from([120, 10, 255]), 2], [Buffer.from('\ufeffx'), 0], [Buffer.from('x\r'), 1]]) {
  for (let i = 0; i <= bytes.length; i++) {
    await assert.rejects(text.normalizeCsv(split(bytes, i)), { name: 'CsvDocumentError', byteOffset });
  }
}
const badHeader = Buffer.from('a,"a",z\n"bad');
assert.deepEqual(pair.validateCsv(badHeader).errors.map(e => e.code), ['duplicate_field', 'missing_field', 'extra_field']);
for (const maxErrors of [0, 1]) {
  for (const [model, source, bound, count] of [
    [text, 'x,x,z\n', [], 1n],
    [pair, 'a,a,a,z,y\n', [['b', 'missing_field', 1n]], 2n],
  ]) {
    const report = model.validateCsv(Buffer.from(source), { summarize: true, maxErrors });
    assert.equal(report.errorCount, 2n * count + BigInt(bound.length));
    assert.deepEqual(report.errors.map(e => [e.code, e.sourceIndex]), [['duplicate_field', 1]].slice(0, maxErrors));
    assert.deepEqual(report.failureSummary.map(g => [g.field, g.code, g.count]), [
      ...bound, [null, 'duplicate_field', count], [null, 'extra_field', count],
    ]);
  }
}
for (const [name, prefix] of [
  ['\n'.repeat(255), '\n'.repeat(124)],
  ['\x01'.repeat(100), '\x01'.repeat(41)],
  ['a'.repeat(256), 'a'.repeat(256)],
]) {
  const model = lc.object({ [name]: lc.string() }).compile();
  for (const report of [model.validateCsv(Buffer.from('z\n')), model.validateColumns({ z: [] })]) {
    const [issue] = report.errors;
    assert.equal(issue.code, 'missing_field');
    assert.equal(issue.field, name);
    assert.deepEqual(issue.path, [prefix]);
    assert.equal(issue.pathTruncated, prefix !== name);
  }
}
await assert.rejects(collect(pair.openValidCsv(badHeader)), { name: 'SchemaMismatchError' });
assert.deepEqual(pair.validateCsv(Buffer.from('b,a\nx\na,b,c,d')).errors.map(e => e.code), ['missing_field', 'extra_field']);
assert.throws(() => text.validateCsv(Buffer.from('x\n"'), { maxRows: 0 }), { limitName: 'maxRows' });
assert.throws(() => text.validateCsv(Buffer.from('x\n1,2'), { maxRecordBytes: 2, maxFields: 1 }), { limitName: 'maxFields' });
assert.throws(() => text.normalizeCsv(Buffer.from('x\nabc'), { maxOutputBytes: 100 }), { name: 'LimitExceededError' });

// The byte ceiling includes the final LF. At the comma it takes precedence
// over a simultaneous field overflow, even at a producer boundary.
for (const [value, size] of [['x', 9], ['é', 10]]) {
  const wire = Buffer.from('1,"' + value + '\ny"\r\n');
  const two = { header: ['a', 'b'], maxFields: 2 };
  const one = { header: ['x'], maxFields: 1 };
  for (let i = 0; i <= wire.length; i++) {
    const result = await pair.normalizeCsv(split(wire, i), { ...two, maxRecordBytes: size });
    assert.equal(result.report.valid, true);
    assert.deepEqual(result.output.map(r => [r.a, r.b]), [['1', value + '\ny']]);
    for (const [model, settings, maxRecordBytes, limitName] of [
      [pair, two, size - 1, 'maxRecordBytes'],
      [text, one, 1, 'maxRecordBytes'],
      [text, one, size, 'maxFields'],
    ]) {
      await assert.rejects(model.validateCsv(split(wire, i), { ...settings, maxRecordBytes }),
        { name: 'LimitExceededError', limitName });
    }
  }
}

const numbers = lc.object({
  i: lc.int64(), u: lc.uint64(), f: lc.float32(), d: lc.float64(), b: lc.boolean(),
});
const validNumbers = Buffer.from('i,u,f,d,b\n-9223372036854775808,"18446744073709551615",-0.0,-1e-999,TrUe\r\n');
const mixedNumbers = Buffer.concat([validNumbers, Buffer.from('-9223372036854775809,18446744073709551616,0.1,1e309,yes')]);
const numericOptions = { coerce: true, chunkBytes: 1 };
assert.deepEqual(numbers.validateCsv(validNumbers).errors.map(e => e.code), Array(5).fill('type_mismatch'));
const [numericRow] = numbers.normalizeCsv(validNumbers, numericOptions).output;
assert.deepEqual(Object.values(numericRow), [-(2n ** 63n), 2n ** 64n - 1n, -0, -0, true]);
const invalidNumbers = numbers.normalizeCsv(mixedNumbers, numericOptions);
assert.equal(invalidNumbers.output, null);
assert.deepEqual(invalidNumbers.report.errors.map(e => [e.row, e.field, e.code]), [
  [1n, 'i', 'out_of_range'], [1n, 'u', 'out_of_range'], [1n, 'f', 'precision_loss'],
  [1n, 'd', 'non_finite'], [1n, 'b', 'invalid_token'],
]);
const numericStream = numbers.openValidCsv(mixedNumbers, { ...numericOptions, maxErrors: 0 });
assert.deepEqual(await collect(numericStream), validNumbers);
assert.equal(numericStream.rowsSkipped, 1n);
assert.equal(numericStream.report.errorCount, 5n);
assert.equal(numericStream.report.truncated, true);
assert.deepEqual(numericStream.report.errors, []);

const nested = lc.object({ values: lc.list(lc.int64()).jsonFormat() });
const stream = nested.openValidCsv(Buffer.from('values\n"[1,2]"\nBAD\n'));
assert.equal((await collect(stream)).toString(), 'values\n"[1,2]"\n');
assert.equal(stream.report.errors[0].code, 'invalid_json');
assert.equal(stream.rowsSkipped, 1n);

let pulls = 0, releases = 0;
const producer = {
  [Symbol.asyncIterator]() { return this; },
  async next() { pulls++; return { value: data }; },
  async return() { releases++; return { done: true }; },
};
const { requiredBytes } = plan.estimateWorkspace('csv', { operation: 'filter' });
for (const type of [lc.int32().dictionary('int8'), lc.int32().runEnd('int16')]) {
  const model = lc.object({ x: type }).compile();
  let pulls = 0;
  async function* source() {
    pulls++;
    yield Buffer.from('x\n12\n');
  }
  for (const operation of ['validate', 'normalize', 'filter']) {
    const opts = { operation, coerce: true };
    const support = model.checkSupport('csv', opts);
    assert.equal(support.supported, false);
    assert.equal(support.reason.feature, 'csv_storage');
    assert.deepEqual(model.estimateWorkspace('csv', opts).reason, support.reason);
  }
  assert.equal((await model.validateCsv(source(), options)).unsupported.feature, 'csv_storage');
  const normalized = await model.normalizeCsv(source(), options);
  assert.equal(normalized.report.unsupported.feature, 'csv_storage');
  assert.equal(normalized.output, null);
  assert.throws(() => model.openValidCsv(source(), options), { name: 'UnsupportedOperationError' });
  assert.equal(pulls, 0);
}
assert.throws(() => plan.openValidCsv(producer, { memoryBudgetBytes: requiredBytes - 1 }), { name: 'MemoryBudgetError' });
assert.throws(() => plan.openValidCsv(producer, { nullTokens: 'NA' }), { name: 'InvalidOptionError' });
assert.throws(() => plan.openValidCsv(producer, { header: ['x'] }), { name: 'UnsupportedOperationError' });
await assert.rejects(plan.validateCsv(producer, { signal: AbortSignal.abort() }), { name: 'AbortError' });
assert.equal(pulls, 0);
const early = plan.openValidCsv(producer, { memoryBudgetBytes: requiredBytes });
await once(early, 'readable');
assert.equal(pulls, 1);
early.destroy();
await once(early, 'close');
assert.equal(early.report, null);
assert.equal(releases, 1);
const late = plan.openValidCsv(split(Buffer.concat([accepted, Buffer.from('4,"bad')]), accepted.length), options);
await assert.rejects(collect(late), { name: 'CsvDocumentError' });
assert.equal(late.report, null);
assert.equal(late.rowsSkipped, null);
const controller = new AbortController();
const pending = Promise.withResolvers();
producer.next = () => { pulls++; return pending.promise; };
const aborted = plan.openValidCsv(producer, { signal: controller.signal });
const drain = collect(aborted);
await new Promise(resolve => setImmediate(resolve));
controller.abort();
pending.resolve({ value: data });
await assert.rejects(drain, { name: 'AbortError' });
assert.equal(aborted.report, null);
assert.equal(releases, 2);
assert.equal(pulls, 2);

const entry = lc.object({
  issued: lc.date32(), posted: lc.timestamp('ns', 'UTC'), amount: lc.decimal(18, 2),
});
const good = 'issued,posted,amount\n1969-12-31,1969-12-31T23:59:59.999999Z,90071992547409.93\n';
const bad = '2025-02-29,1969-12-31T23:59:59.999999999Z,1.001';
const [row] = entry.normalizeCsv(Buffer.from(good), options).output;
assert.deepEqual([row.issued.days, row.posted.ticks, row.amount.coefficient], [-1n, -1000n, 9007199254740993n]);
const failure = entry.normalizeCsv(Buffer.from(good + bad), options);
assert.equal(failure.output, null);
assert.deepEqual(failure.report.errors.map(e => e.code), ['invalid_token', 'precision_loss', 'precision_loss']);

const excess = {
  pulls: 0, closed: 0,
  [Symbol.asyncIterator]() { return this; },
  async next() { return { value: Buffer.from(['x\none\r', '\n', '', '"'][this.pulls++]) }; },
  async return() { this.closed++; return { done: true }; },
};
await assert.rejects(text.validateCsv(excess, { maxRows: 1 }), { limitName: 'maxRows' });
assert.equal(excess.pulls, 4);
assert.equal(excess.closed, 1);
const rejected = plan.openValidCsv(Buffer.from(header + '2,0,-1\n'.repeat(10000)), { ...options, maxErrors: 0 });
assert.equal((await collect(rejected)).toString(), header);
assert.equal(rejected.rowsSkipped, 10000n);
assert.equal(rejected.report.errorCount, 20000n);
assert.equal(plan.checkSupport('csv', { operation: 'filter', header: ['id'] }).reason.feature, 'filter_header');
assert.throws(() => text.validateCsv(new Uint8Array(new SharedArrayBuffer(2))), { name: 'UnsupportedInputError' });
await assert.rejects(text.validateCsv('x\none'), { name: 'UnsupportedInputError' });

for (const nullable of [false, true]) {
  const rule = {
    kind: 'row', rule_id: 'ordered', on_null: 'fail',
    expression: { kind: 'compare', op: '<=', left: { kind: 'field', path: ['a'] }, right: { kind: 'field', path: ['b'] } },
  };
  const model = lc.object({ a: nullable ? lc.int64().nullable() : lc.int64(), b: lc.int64() })
    .compile({ predicates: [rule] });
  const opts = { ...options, maxErrors: 1, nullTokens: ['NA'] };
  const report = model.validateCsv(Buffer.from('a,b\nNA,2\n'), opts);
  assert.equal(report.errorCount, 1n);
  assert.equal(report.errors[0].code, nullable ? 'predicate_null' : 'null_not_allowed');
  assert.equal(report.truncated, false);
}

const malformed = Buffer.from('x\na\na"\n');
for (const chunkBytes of [1, 2, 3, 4, 65536]) {
  const opts = { maxOutputBytes: 100, chunkBytes };
  assert.throws(() => text.normalizeCsv(malformed, opts), { name: 'LimitExceededError' });
  assert.throws(() => text.normalizeCsv(malformed, { chunkBytes }), { name: 'CsvDocumentError', byteOffset: 5 });
  for (let i = 0; i <= malformed.length; i++) {
    await assert.rejects(text.normalizeCsv(split(malformed, i), opts), { name: 'LimitExceededError' });
    await assert.rejects(text.normalizeCsv(split(malformed, i), { chunkBytes }), { name: 'CsvDocumentError', byteOffset: 5 });
  }
}
assert.throws(() => text.normalizeCsv(malformed, { maxRows: 1 }), { limitName: 'maxRows' });
assert.throws(() => text.normalizeCsv(malformed, { maxRows: 1, maxOutputBytes: 100 }), { name: 'LimitExceededError', message: /maxOutputBytes/ });

const child = lc.object({ a: lc.int64(), b: lc.binary() });
for (const v of [child.jsonFormat(), lc.list(child).jsonFormat()]) {
  const model = lc.object({ v, after: lc.int64() }).compile();
  for (const operation of ['validate', 'normalize', 'filter']) {
    const reason = model.checkSupport('csv', { operation }).reason;
    assert.equal(reason.feature, 'csv_target');
    assert.deepEqual(reason.path, ['v', 'b']);
    assert.equal(reason.pathTruncated, false);
    assert.deepEqual(model.estimateWorkspace('csv', { operation }).reason, reason);
  }
  assert.deepEqual(model.validateCsv(Buffer.alloc(0)).unsupported.path, ['v', 'b']);
  assert.deepEqual(model.normalizeCsv(Buffer.alloc(0)).report.unsupported.path, ['v', 'b']);
  assert.throws(() => model.openValidCsv(producer), { name: 'UnsupportedOperationError' });
}
for (const type of [lc.binary(), lc.list(lc.int64())]) {
  const longName = 'x'.repeat(1000);
  const reason = lc.object({ [longName]: type }).checkSupport('csv').reason;
  assert.equal(reason.pathTruncated, true);
  assert.deepEqual(reason.path, [longName.slice(0, 249)]);
}

// A late failure must follow every earlier accepted byte, even when the
// scanner sees the whole document in one call or the bad byte ends a chunk.
for (const [suffix, opts, expected] of [
  ['c"\n', {}, { name: 'CsvDocumentError', byteOffset: 7 }],
  ['c"', {}, { name: 'CsvDocumentError', byteOffset: 7 }],
  ['c\n', { maxRows: 2 }, { name: 'LimitExceededError', limitName: 'maxRows' }],
]) {
  const source = Buffer.from('x\na\nb\n' + suffix);
  for (const chunkBytes of [1, 4, 65536]) {
    let pulls = 0;
    async function* oneChunk() {
      pulls++;
      yield source;
      pulls++;
    }
    for (const input of [source, oneChunk()]) {
      const stream = text.openValidCsv(input, { ...opts, chunkBytes });
      const parts = [];
      await assert.rejects(async () => {
        for await (const part of stream) parts.push(part);
      }, expected);
      assert.equal(Buffer.concat(parts).toString(), 'x\na\nb\n');
      assert.equal(stream.report, null);
      assert.equal(stream.rowsSkipped, null);
    }
    assert.equal(pulls, 1);
  }
}

// Keep small output buffers alive across many scratch-window reuses.
async function* tinyBlocks() {
  yield Buffer.from('x\n');
  for (let i = 0; i < 1024; i++) yield Buffer.from(String(i).padStart(4, '0') + '\n');
}
const small = text.openValidCsv(tinyBlocks());
assert.equal((await collect(small)).toString(),
  'x\n' + Array.from({ length: 1024 }, (_, i) => String(i).padStart(4, '0') + '\n').join(''));
const embeddedBytes = Buffer.from('values\n' + '[1]\n[2]\n'.repeat(512));
assert.deepEqual(await collect(nested.openValidCsv(embeddedBytes)), embeddedBytes);

// A consumer can retain the stream for its report long after the source
// should be collectible. Exercise each exit with a view into a larger buffer.
if (global.gc) {
  async function closedStream(exit) {
    const buffer = Buffer.alloc(1024 * 1024);
    const view = buffer.subarray(100, 106);
    view.write(exit === 'failure' ? 'x\n"abc' : 'x\nabc\n');
    const stream = text.openValidCsv(view);
    const closed = new Promise(resolve => stream.once('close', resolve));
    if (exit === 'end') await collect(stream);
    else if (exit === 'failure') await assert.rejects(collect(stream), { name: 'CsvDocumentError' });
    else {
      if (exit === 'partial') await once(stream, 'readable');
      stream.destroy();
    }
    await closed;
    return { stream, input: new WeakRef(view), backing: new WeakRef(buffer.buffer) };
  }
  for (const exit of ['end', 'failure', 'partial', 'unread']) {
    const { stream, input, backing } = await closedStream(exit);
    for (let i = 0; i < 8; i++) {
      await new Promise(resolve => setImmediate(resolve));
      global.gc();
      if (!input.deref() && !backing.deref()) break;
    }
    assert.ok(!input.deref(), exit + ' retained the input view');
    assert.ok(!backing.deref(), exit + ' retained the backing allocation');
    assert.equal(stream.report?.valid ?? null, exit === 'end' ? true : null);
    assert.equal(stream.rowsSkipped, exit === 'end' ? 0n : null);
  }
}
