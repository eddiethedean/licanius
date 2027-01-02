// Installed ESM, including an installation without apache-arrow.
import assert from 'node:assert/strict';
import { once } from 'node:events';
import fs, { writeFile, mkdtemp, rm } from 'node:fs/promises';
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
for (const maxErrors of [0, 2, 5, 20]) {
  const raw = Buffer.from(header + 'bad,0,-1\n'.repeat(4) + '5,1,0');
  const report = plan.validateCsv(raw, { ...options, maxErrors, chunkBytes: 7 });
  const errors = [['order_id', 'invalid_token'], ['quantity', 'lower_bound'], ['price_cents', 'lower_bound']];
  assert.deepEqual([report.rowsExamined, report.errorCount, report.truncated], [5n, 12n, maxErrors < 12]);
  assert.deepEqual(report.errors.map(e => [e.row, e.field, e.code]),
    [0n, 1n, 2n, 3n].flatMap(i => errors.map(([f, c]) => [i, f, c])).slice(0, maxErrors));
  assert.deepEqual(report.failureSummary.map(s => [s.field, s.code, s.count]), errors.map(([f, c]) => [f, c, 4n]));
}
for (const chunkBytes of [1, 255, 256, 65536]) for (const nullTokens of [[], ['NA']]) {
  const zero = '0'.repeat(16);
  const rows = ['1,0,0', '2,0,0', '3,"NA",0', '4,NA,0', '5,"NA",0',
    '6,' + zero + ',0', '7,' + zero + '1,0', '8,' + zero + 'x,0', '9,1,0', '10,0,0', '11,1', '12,1,0,extra'];
  const input = Buffer.from(header + Array(6).fill(rows.join('\n')).join('\n'));
  const report = plan.validateCsv(input, { ...options, chunkBytes, nullTokens });
  assert.deepEqual([report.rowsExamined, report.errorCount], [72n, 60n]);
  const expected = [
    [0n, 'quantity', 'lower_bound'], [1n, 'quantity', 'lower_bound'], [2n, 'quantity', 'invalid_token'],
    [3n, 'quantity', nullTokens.length ? 'null_not_allowed' : 'invalid_token'], [4n, 'quantity', 'invalid_token'],
    [5n, 'quantity', 'lower_bound'], [7n, 'quantity', 'invalid_token'], [9n, 'quantity', 'lower_bound'],
    [10n, 'price_cents', 'missing_field'], [11n, null, 'extra_field'],
  ];
  assert.deepEqual(report.errors.map(e => [e.row, e.field, e.code]),
    [0n, 12n, 24n, 36n, 48n, 60n].flatMap(base => expected.map(([row, field, code]) => [row + base, field, code])));
}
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

// Count UTF-8 bytes, including each occurrence, before copying any token into Rust.
{
  const nullTokens = ['é', '🍎', 'é'];
  const base = text.estimateWorkspace('csv', { operation: 'normalize' }).requiredBytes;
  const requiredBytes = base + 3 * 32 + 2 + 4 + 2;
  const config = { operation: 'normalize', nullTokens };
  assert.equal(text.estimateWorkspace('csv', config).requiredBytes, requiredBytes);
  const input = Buffer.from('x\né\n🍎\n"é"\n');
  const result = text.normalizeCsv(input, { nullTokens, memoryBudgetBytes: requiredBytes });
  assert.deepEqual(result.output.map(row => row.x), [null, null, 'é']);
  assert.equal(result.report.managedBytes, requiredBytes);
  assert.throws(() => text.normalizeCsv(input, { nullTokens, memoryBudgetBytes: requiredBytes - 1 }),
    { name: 'MemoryBudgetError' });

  // A single shared JS string used to expand into two 32 MiB native copies
  // even on rejection. Peak process RSS is a coarse guard, separate from
  // the exact managed reservation above. Warm up and flatten first.
  const token = 'x'.repeat(1024 * 1024);
  const oversized = { nullTokens: Array(32).fill(token), memoryBudgetBytes: 1 };
  assert.equal(Buffer.byteLength(token), 1024 * 1024);
  const before = process.resourceUsage().maxRSS;
  assert.throws(() => text.validateCsv(input, oversized), { name: 'MemoryBudgetError' });
  assert.ok(process.resourceUsage().maxRSS - before < 24 * 1024, 'copied null tokens before reservation');
}

for (const method of ['validateCsv', 'normalizeCsv']) {
  let opens = 0;
  for (const source of [
    { get path() { opens++; return 'unused.csv'; } },
    { [Symbol.asyncIterator]() { opens++; throw new Error('unexpected acquisition'); } },
  ]) {
    await assert.rejects(text[method](source, { memoryBudgetBytes: 1 }), { name: 'MemoryBudgetError' });
    await assert.rejects(text[method](source, { nullTokens: 'NA' }), { name: 'InvalidOptionError' });
  }
  assert.equal(opens, 0);
  assert.throws(() => text[method](Buffer.alloc(0), { memoryBudgetBytes: 1 }), { name: 'MemoryBudgetError' });
}

for (const method of ['validateCsv', 'normalizeCsv', 'openValidCsv']) {
  const read = new Error('pull failed'), cleanup = new Error('release failed');
  let returns = 0;
  const source = {
    [Symbol.asyncIterator]() { return this; },
    async next() { throw read; },
    async return() { returns++; throw cleanup; },
  };
  const result = text[method](source);
  const stream = method === 'openValidCsv';
  await assert.rejects(stream ? collect(result) : result, error => {
    assert.equal(error.name, 'ProducerError');
    assert.equal(error.code, 'producer');
    assert.ok(error.cause instanceof AggregateError);
    assert.deepEqual(error.cause.errors, [read, cleanup]);
    return true;
  });
  assert.equal(returns, 1);
  if (stream) {
    assert.equal(result.report, null);
    assert.equal(result.rowsSkipped, null);
  }
}

// A failed iterator return must not replace the already-decided CSV error.
for (const method of ['validateCsv', 'normalizeCsv', 'openValidCsv', 'openInvalidCsv',
  'openValidCsvRows', 'openInvalidCsvRows', 'openCsvEvents', 'openValidCsvBatches', 'openRows', 'preview']) {
  let pulls = 0, returns = 0;
  const source = {
    [Symbol.asyncIterator]() { return this; },
    async next() { pulls++; return { value: Buffer.from('x\nok\nbad"quote\n') }; },
    async return() { returns++; throw new Error('close failed'); },
  };
  const result = method === 'preview' ? lc.csv.preview(source, { rows: 5 })
    : method === 'openRows' ? lc.csv.openRows(source)
    : text[method](source, method === 'openValidCsvBatches' ? { batchRows: 1 } : {});
  const streaming = method.startsWith('open');
  await assert.rejects(streaming ? drainImport(result) : result, {
    name: 'CsvDocumentError', code: 'invalid_csv', byteOffset: 8,
  });
  assert.equal(pulls, 1);
  assert.equal(returns, 1);
  if (streaming && method !== 'openRows') {
    assert.equal(result.report, null);
    assert.equal(result.rowsSkipped, null);
  }
}

// An unclosed quote is only detected once the file reports EOF.
for (const suffix of ['"bad', '']) {
  const open = fs.open;
  const cleanup = new Error('close failed');
  let closes = 0;
  fs.open = async () => {
    let read = false;
    return {
      async read(buffer) {
        if (read) return { bytesRead: 0 };
        read = true;
        return { bytesRead: buffer.write('x\nok\n' + suffix) };
      },
      async close() { closes++; throw cleanup; },
    };
  };
  try {
    const file = { path: 'fixture.csv' };
    const expected = suffix ? { name: 'CsvDocumentError', byteOffset: 9, message: /unclosed_quote/ }
      : { name: 'ProducerError', cause: cleanup };
    await assert.rejects(text.normalizeCsv(file), expected);
    const stream = text.openValidCsv(file);
    await assert.rejects(collect(stream), expected);
    assert.equal(stream.report, null);
    assert.equal(stream.rowsSkipped, null);
    await assert.rejects(drainImport(text.openValidCsvRows(file)), expected);
    await assert.rejects(lc.csv.preview(file, { rows: 5 }), expected);
    assert.equal(closes, 4);
  } finally {
    fs.open = open;
  }
}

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
// Supplied names can be much longer than a record. Detect full UTF-8 copies
// directly, independently of the allocator and process RSS.
{
  const header = ['x', 'b'.repeat(1_000_000), 'a'.repeat(1_000_000)];
  const input = Buffer.alloc(0);
  for (const maxErrors of [0, 1]) {
    const opts = { header, maxErrors, maxFields: 3, maxRecordBytes: 2, chunkBytes: 1 };
    const { requiredBytes } = text.estimateWorkspace('csv', opts);
    assert.throws(() => text.validateCsv(input, { ...opts, memoryBudgetBytes: requiredBytes - 1 }),
      { name: 'MemoryBudgetError' });
    const from = Buffer.from;
    let copies = 0, report;
    try {
      Buffer.from = function (value, ...args) {
        if (value === header[1] || value === header[2]) copies++;
        return from(value, ...args);
      };
      report = text.validateCsv(input, { ...opts, memoryBudgetBytes: requiredBytes });
    } finally {
      Buffer.from = from;
    }
    assert.equal(copies, 0, 'copied a complete supplied header name');
    assert.equal(report.managedBytes, requiredBytes);
    assert.equal(report.errorCount, 2n);
    assert.deepEqual(report.errors.map(e => e.sourceName), ['a'.repeat(256)].slice(0, maxErrors));
  }
  // Supplementary characters sort after BMP characters in Unicode scalar order.
  const names = ['🍎', '🍎z', '🍎\uE000', '🍎𐀀'];
  const keys = ['x', ...names.toReversed()];
  const columns = Object.fromEntries(keys.map(key => [key, []]));
  for (const report of [text.validateCsv(input, { header: keys }), text.validateColumns(columns)]) {
    assert.deepEqual(report.errors.map(e => e.sourceName), names);
  }
}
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

// A single producer chunk can contain many windows with no deliverable rows.
// Schedule cancellation on the next turn instead of relying on wall-clock time.
{
  const model = lc.object({ x: lc.int32() });
  const input = Buffer.from('x\n' + '!\n'.repeat(500_000));
  for (const method of ['openValidCsvRows', 'validateCsv', 'normalizeCsv', 'openValidCsv']) {
    const controller = new AbortController();
    let pulls = 0, returns = 0;
    const source = {
      [Symbol.asyncIterator]() { return this; },
      async next() {
        if (++pulls > 1) return { done: true };
        setImmediate(() => controller.abort());
        return { value: input };
      },
      async return() { returns++; return { done: true }; },
    };
    const result = model[method](source, { signal: controller.signal, coerce: true, chunkBytes: 1024 });
    const drain = method === 'openValidCsv' ? collect(result)
      : method === 'openValidCsvRows' ? result.next() : result;
    await assert.rejects(drain, { name: 'AbortError' });
    assert.equal(pulls, 1);
    assert.equal(returns, 1);
    if (method.startsWith('open')) {
      assert.equal(result.report, null);
      assert.equal(result.rowsSkipped, null);
      assert.ok(result.progress.rowsExamined < 500_000n);
    }
  }
}

// Splitting a nonzero-offset view inside a UTF-8 character must preserve the
// original bytes, decoded values and absolute positions across producer pulls.
{
  const value = 'a'.repeat(253) + 'é';
  const input = Buffer.from('!x\n' + value + '\r\nlast!').subarray(1, -1);
  const config = { chunkBytes: 1 };
  assert.deepEqual(await collect(text.openValidCsv(split(input, 17), config)), input);
  const rows = text.openValidCsvRows(input, { ...config, includeSourcePosition: true });
  const events = await drainImport(rows);
  assert.deepEqual(events.map(e => [e.row.x, e.start, e.end]), [[value, 2n, 259n], ['last', 259n, 263n]]);
  assert.equal(rows.report.rowsExamined, 2n);
  const preview = await lc.csv.preview(input, { ...config, header: true, rows: 3 });
  assert.deepEqual(preview.rows, [[value], ['last']]);
  assert.ok(preview.eof);
}

// An immediately resolving producer must leave time for timer-based aborts.
for (const operation of ['validateCsv', 'normalizeCsv', 'openValidCsv']) {
  const controller = new AbortController();
  let pulls = 0, closed = 0;
  const fast = {
    [Symbol.asyncIterator]() { return this; },
    async next() {
      if (++pulls === 1) setTimeout(() => controller.abort(), 0);
      return pulls > 50000 ? { done: true } : { value: Buffer.from(pulls === 1 ? 'x\n' : 'ok\n') };
    },
    async return() { closed++; return { done: true }; },
  };
  const result = text[operation](fast, { signal: controller.signal });
  if (operation === 'openValidCsv') await assert.rejects(collect(result), { name: 'AbortError' });
  else await assert.rejects(result, { name: 'AbortError' });
  assert.ok(pulls <= 512, `${operation} pulled ${pulls} chunks before cancellation`);
  assert.equal(closed, 1);
}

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
const exactRows = entry.openValidCsvRows(Buffer.from(good + bad), options);
assert.deepEqual((await exactRows.next()).value, row);
assert.equal((await exactRows.next()).done, true);
assert.deepEqual(exactRows.report.errors, failure.report.errors);

const excess = {
  pulls: 0, closed: 0,
  [Symbol.asyncIterator]() { return this; },
  async next() { return { value: Buffer.from(['x\none\r', '\n', '', '"'][this.pulls++]) }; },
  async return() { this.closed++; return { done: true }; },
};
await assert.rejects(text.validateCsv(excess, { maxRows: 1 }), { limitName: 'maxRows' });
assert.equal(excess.pulls, 4);
assert.equal(excess.closed, 1);
const cappedInput = { ...excess, pulls: 0, closed: 0 };
const cappedRows = text.openValidCsvRows(cappedInput, { maxRows: 1 });
assert.equal((await cappedRows.next()).value.x, 'one');
assert.equal(cappedInput.pulls, 2);
await assert.rejects(cappedRows.next(), { limitName: 'maxRows' });
assert.equal(cappedInput.pulls, 4);
assert.equal(cappedInput.closed, 1);
assert.equal(cappedRows.report, null);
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
  async function closedStream(exit, positional) {
    const buffer = Buffer.alloc(1024 * 1024);
    const view = buffer.subarray(100, 106);
    view.write(exit === 'failure' ? 'x\n"abc' : 'x\nabc\n');
    if (positional) {
      const stream = lc.csv.openRows(view, { header: true });
      if (exit === 'end') await drainImport(stream);
      else if (exit === 'failure') await assert.rejects(stream.next(), { code: 'invalid_csv' });
      else {
        if (exit === 'partial') await stream.next();
        await stream.return();
      }
      return { stream, input: new WeakRef(view), backing: new WeakRef(buffer.buffer) };
    }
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
  for (const positional of [false, true]) for (const exit of ['end', 'failure', 'partial', 'unread']) {
    const { stream, input, backing } = await closedStream(exit, positional);
    for (let i = 0; i < 8; i++) {
      await new Promise(resolve => setImmediate(resolve));
      global.gc();
      if (!input.deref() && !backing.deref()) break;
    }
    assert.ok(!input.deref(), exit + ' retained the input view');
    assert.ok(!backing.deref(), exit + ' retained the backing allocation');
    if (positional) {
      assert.equal(stream.location?.end ?? null, ['end', 'partial'].includes(exit) ? 6n : null);
    } else {
      assert.equal(stream.report?.valid ?? null, exit === 'end' ? true : null);
      assert.equal(stream.rowsSkipped, exit === 'end' ? 0n : null);
    }
  }
}

async function allRows(rows) {
  const result = [];
  for await (const row of rows) result.push({ ...row });
  return result;
}

{
  // Interleaved types and reordered columns must survive scratch reuse.
  const model = lc.object({
    x: lc.string().nullable(), ok: lc.boolean(), id: lc.uint64(), y: lc.string(),
    delta: lc.int64().nullable(), n: lc.float64(),
  });
  const input = Buffer.from('id,x,delta,y,n,ok\r\n' +
    '18446744073709551615,é,-9223372036854775808,"a,b",-0,true\r\n' +
    '0,NA,NA,東京,1.25,false\r\n9007199254740993,"NA",42,,0,1');
  const original = Buffer.from(input);
  const opts = { coerce: true, nullTokens: ['NA'] };
  const expected = model.normalizeCsv(input, opts).output;
  assert.equal(expected.length, 3);
  for (const chunkBytes of [1, 13, 128, 65536]) {
    const rows = model.openValidCsvRows(split(input, 95), { ...opts, chunkBytes });
    const steps = await Promise.all(Array.from({ length: 4 }, () => rows.next()));
    assert.deepEqual(steps.slice(0, 3).map(s => s.value), expected);
    assert.equal(steps[3].done, true);
    assert.equal(rows.report.rowsExamined, 3n);
    assert.deepEqual(input, original);
  }
}

{
  let pulls = 0, closed = 0;
  async function* blocks() {
    try {
      pulls++;
      yield Buffer.from('x\nfirst\nsecond\n"bad"quote\n');
      pulls++;
      yield Buffer.from('extra\n');
    } finally { closed++; }
  }
  const rows = text.openValidCsvRows(blocks());
  const first = (await rows.next()).value;
  assert.equal((await rows.next()).value.x, 'second');
  await assert.rejects(rows.next(), { code: 'invalid_csv' });
  assert.equal(first.x, 'first');
  assert.equal(pulls, 1);
  assert.equal(closed, 1);
  assert.equal(rows.report, null);
}

{
  const rows = numbers.openValidCsvRows(mixedNumbers, numericOptions);
  assert.deepEqual((await rows.next()).value, numericRow);
  assert.equal((await rows.next()).done, true);
  assert.equal(rows.rowsSkipped, 1n);
  assert.deepEqual(rows.report.errors, invalidNumbers.report.errors);

  const model = lc.object({ x: lc.string().nullable().alias('é'), n: lc.int32() });
  const opts = { header: ['n', 'é'], names: 'alias', coerce: true, nullTokens: ['NA'] };
  // 64 + (48 + 2 + 64 + 2) + (48 + 1 + 32) bytes for the first row.
  const input = Buffer.from('-0,é\n10,NA\n11,東京');
  const limited = model.openValidCsvRows(input, { ...opts, maxRowOutputBytes: 261 });
  const first = (await limited.next()).value;
  assert.equal(Object.getPrototypeOf(first), null);
  assert.deepEqual({ ...first }, { é: 'é', n: 0 });
  assert.deepEqual({ ...(await limited.next()).value }, { é: null, n: 10 });
  await assert.rejects(limited.next(), /maxRowOutputBytes/);
  assert.equal(limited.report, null);
  assert.equal(first.é, 'é');
  const rejected = model.openValidCsvRows(Buffer.from('bad,x\n'), { ...opts, maxRowOutputBytes: 1 });
  assert.deepEqual(await allRows(rejected), []);
  assert.equal(rejected.rowsSkipped, 1n);
}

{
  const opts = { delimiter: '|', quoteChar: "'", escapeChar: '\\', doubleQuote: false, allowBareCR: true };
  const input = Buffer.from("a|b\r\nx\"y|one\r\nx\\|y|'it\\'s'\nplain|two\rend|three");
  const expected = [{ a: 'x"y', b: 'one' }, { a: 'x|y', b: "it's" },
    { a: 'plain', b: 'two' }, { a: 'end', b: 'three' }];
  for (let i = 0; i <= input.length; i++) {
    assert.deepEqual(await allRows(pair.openValidCsvRows(split(input, i), opts)), expected);
    assert.deepEqual(await collect(pair.openValidCsv(split(input, i), opts)), input);
  }
  const literal = Buffer.from('a|b\n"one"|two\\\n');
  assert.deepEqual(await allRows(pair.openValidCsvRows(literal, { delimiter: '|', quoteChar: null })),
    [{ a: '"one"', b: 'two\\' }]);
  const malformed = pair.openValidCsvRows(Buffer.from("a|b\nx|y\nz|a'b\n"), opts);
  assert.deepEqual({ ...(await malformed.next()).value }, { a: 'x', b: 'y' });
  await assert.rejects(malformed.next(), { code: 'invalid_csv', byteOffset: 11 });
}

{
  const dialect = { allowUtf8Bom: true, allowBareCR: true, skipInitialSpace: true,
    quoteChar: "'", escapeChar: '\\', doubleQuote: false, skipBlankLines: true };
  const head = "\uFEFF'a', b\r";
  const good = "  'd\\'été',x\\,y\r\n'one\ntwo',\\東京\n";
  const bytes = Buffer.from(head + '\r\n' + good + 'bad\r');
  for (let i = 0; i <= bytes.length; i++) {
    const filtered = pair.openValidCsv(split(bytes, i), dialect);
    assert.deepEqual(await collect(filtered), Buffer.from(head + good));
    assert.equal(filtered.blankRowsSkipped, 1n);
    const rows = pair.openValidCsvRows(split(bytes, i), dialect);
    assert.equal(rows.report, null);
    assert.deepEqual(await allRows(rows), [{ a: "d'été", b: 'x,y' }, { a: 'one\ntwo', b: '東京' }]);
    assert.equal(rows.report.rowsExamined, 4n);
    assert.equal(rows.report.errors[0].row, 3n);
    assert.equal(rows.rowsSkipped, 1n);
    assert.equal(rows.blankRowsSkipped, 1n);
  }
  assert.deepEqual(text.normalizeCsv(Buffer.from('x\none\\\r\ntwo\n"q"\n'),
    { quoteChar: null, escapeChar: '\\', chunkBytes: 1 }).output.map(r => r.x), ['one\r\ntwo', '"q"']);
  assert.deepEqual(text.normalizeCsv(Buffer.from("x\n NA\n 'NA'\n"),
    { ...dialect, nullTokens: ['NA'] }).output.map(r => r.x), [null, 'NA']);
  for (const config of [{ quoteChar: ',' }, { delimiter: null }, { escapeChar: '"' }, { escapeChar: 'é' },
    { doubleQuote: 1 }, { skipInitialSpace: true, delimiter: ' ' }, { maxFieldBytes: 0 }]) {
    assert.throws(() => text.validateCsv(data, config), { code: 'invalid_options' });
  }
  for (const [input, offset] of [["x\na\\", 3], ["x\n'a''b'", 5]]) {
    for (let i = 0; i <= input.length; i++) {
      await assert.rejects(text.validateCsv(split(Buffer.from(input), i), dialect), { code: 'invalid_csv', byteOffset: offset });
    }
  }
  const limits = { ...dialect, header: ['x'], maxRows: 1, maxFieldBytes: 3, maxRecordBytes: 7, chunkBytes: 1 };
  const exact = Buffer.from("\uFEFF'x'\r");
  assert.ok(text.validateCsv(exact, limits).valid);
  assert.throws(() => text.validateCsv(exact, { ...limits, maxFieldBytes: 2 }), /max_field_bytes/);
  assert.throws(() => text.validateCsv(Buffer.concat([exact, Buffer.from('!')]), limits), /max_rows/);
}

for (const maxErrors of [0, 1]) {
  const settings = { ...options, header: ['order_id', 'quantity', 'price_cents'], maxErrors };
  const estimate = plan.estimateWorkspace('csv', { ...settings, operation: 'filter_rows' });
  assert.ok(estimate.supported);
  const input = data.subarray(header.length);
  assert.throws(() => plan.openValidCsvRows(input, { ...settings, memoryBudgetBytes: estimate.requiredBytes - 1 }),
    { code: 'memory_budget' });
  const rows = plan.openValidCsvRows(input, { ...settings, memoryBudgetBytes: estimate.requiredBytes });
  assert.deepEqual((await allRows(rows)).map(r => r.order_id), [1n, 3n]);
  assert.equal(rows.report.managedBytes, estimate.requiredBytes);
  assert.equal(rows.report.errorCount, 3n);
  assert.equal(rows.report.errors.length, maxErrors);
  assert.equal(rows.rowsSkipped, 2n);
}
{
  const input = Buffer.from('values\n[1]\n\nBAD\n[2]\n');
  const rows = nested.openValidCsvRows(input, { skipBlankLines: true, maxRowOutputBytes: 300 });
  assert.deepEqual(await allRows(rows), [{ values: [1n] }, { values: [2n] }]);
  assert.equal(rows.report.errors[0].row, 2n);
  assert.equal(rows.blankRowsSkipped, 1n);
  assert.equal(rows.rowsSkipped, 1n);
  const limited = text.openValidCsvRows(Buffer.from('x\na\nb\n'), { maxRowOutputBytes: 177 });
  await assert.rejects(limited.next(), /maxRowOutputBytes/);
  const late = text.openValidCsvRows(Buffer.from('x\na\n"bad'));
  assert.equal((await late.next()).value.x, 'a');
  await assert.rejects(late.next(), { code: 'invalid_csv' });
  assert.equal(late.report, null);
  for (const abort of [true, false]) {
    let closed = 0, pulls = 0;
    const controller = new AbortController();
    async function* source() {
      try { pulls++; yield data; pulls++; yield data; } finally { closed++; }
    }
    const partial = order.openValidCsvRows(source(), { coerce: true, signal: controller.signal });
    assert.equal((await partial.next()).value.order_id, 1n);
    if (abort) controller.abort();
    await partial.return();
    assert.equal(closed, 1);
    assert.equal(pulls, 1);
    assert.equal(partial.report, null);
  }
}

{
  // Aborting during next() must discard its result and close the producer once.
  const controller = new AbortController();
  const pending = Promise.withResolvers();
  let pulls = 0, closed = 0;
  const source = {
    [Symbol.asyncIterator]() { return this; },
    next() { pulls++; return pending.promise; },
    async return() { closed++; return { done: true }; },
  };
  const rows = order.openValidCsvRows(source, { coerce: true, signal: controller.signal });
  const first = rows.next();
  await new Promise(resolve => setImmediate(resolve));
  controller.abort();
  pending.resolve({ value: data });
  await assert.rejects(first, { name: 'AbortError' });
  assert.equal(pulls, 1);
  assert.equal(closed, 1);
  assert.equal(rows.report, null);
  assert.equal(rows.rowsSkipped, null);
}

{
  const { Readable } = await import('node:stream');
  const source = Readable.from([data.subarray(0, 4), data.subarray(4)], { objectMode: false });
  const rows = order.openValidCsvRows(source, { coerce: true });
  assert.deepEqual((await allRows(rows)).map(r => r.order_id), [1n, 3n]);
  assert.equal(rows.rowsSkipped, 2n);
  const csv = Buffer.from('x\n1\n\n0\n');
  const positive = lc.object({ x: lc.int64().ge(1n) });
  const opts = { coerce: true, skipBlankLines: true };
  const valid = positive.openValidCsvRows(csv, { ...opts, maxRowOutputBytes: 145 });
  assert.deepEqual(await allRows(valid), [{ x: 1n }]);
  assert.equal(valid.report.errors[0].row, 2n);
  assert.equal(valid.blankRowsSkipped, 1n);
  assert.throws(() => positive.validateCsv(csv, { ...opts, maxRows: 2 }), /max_rows/);
  assert.throws(() => text.validateCsv(Buffer.from('wide\nok'), { maxFieldBytes: 3 }), /max_field_bytes/);
}

// Import and one-pass routing. Expected offsets include CRLF, with no final LF.
async function drainImport(stream) {
  const result = [];
  for await (const item of stream) result.push(item);
  return result;
}
for (const [maxErrors, maxRowErrors] of [[0, 1], [1, 0], [100, 100], [1, 5]]) {
  const config = { ...options, maxErrors };
  const expected = plan.validateCsv(data, config);
  for (let i = 0; i <= data.length; i++) {
    const stream = plan.openCsvEvents(split(data, i), { ...config, maxRowErrors, includeRaw: true });
    assert.equal(stream.progress.rowsExamined, 0n);
    const events = await drainImport(stream);
    assert.deepEqual(events.map(e => [e.kind, e.rowIndex, e.start, e.end, e.errorCount ?? 0n]), [
      ['accepted', 0n, 31n, 42n, 0n], ['rejected', 1n, 42n, 50n, 2n],
      ['accepted', 2n, 50n, 57n, 0n], ['rejected', 3n, 57n, 63n, 1n],
    ]);
    assert.deepEqual(events.filter(e => e.row).map(e => e.row.order_id), [1n, 3n]);
    for (const event of events) {
      assert.deepEqual(Buffer.from(event.rawBytes), data.subarray(Number(event.start), Number(event.end)));
      if (event.kind === 'rejected') {
        assert.equal(event.errors.length, Math.min(maxRowErrors, Number(event.errorCount)));
        assert.equal(event.truncated, event.errorCount > BigInt(maxRowErrors));
        assert.ok(event.errors.every(e => e.row === event.rowIndex));
      }
    }
    assert.deepEqual(stream.report.errors, expected.errors);
    assert.deepEqual(stream.report.failureSummary, expected.failureSummary);
    assert.equal(stream.report.errorCount, 3n);
    assert.equal(stream.progress.bytesProcessed, BigInt(data.length));
    assert.ok(Object.isFrozen(stream.progress));
    assert.equal(stream.rowsAccepted, 2n);
    assert.equal(stream.rowsRejected, 2n);
  }
  const failures = await drainImport(order.openInvalidCsvRows(data, { ...config, maxRowErrors }));
  assert.ok(failures.every(e => !('rawBytes' in e)));
  assert.deepEqual(failures.map(e => e.errorCount), [2n, 1n]);
  const invalid = order.openInvalidCsv(data, { ...config, chunkBytes: 1 });
  assert.deepEqual(await collect(invalid), Buffer.from(header + '2,0,-1\r\n4,0,25'));
  assert.deepEqual(invalid.report.errors, expected.errors);
}
{
  const vendor = lc.object({ name: lc.string().nullable().alias('id'), label: lc.string().nullable() });
  const bom = '\ufeff', pre = bom + '# "\r\n"one\ntwo"\n', names = ' External \t,label\r\n';
  const body = ' NA\t , NULL \n"NA"," a\n#b "\r\n';
  const input = Buffer.from(pre + names + '#u\n\n\n' + body + 'short');
  const config = { allowUtf8Bom: true, comment: '#', skipRows: 1, skipRowsAfterHeader: 1,
    skipBlankLines: true, headerTrim: true, headerMap: { External: 'id' }, trim: 'both',
    nullTokens: ['NA', 'NULL'], columnNullTokens: { name: ['NA'], label: [] }, maxPreambleBytes: Buffer.byteLength(pre) };
  for (let i = 0; i <= input.length; i++) {
    const rows = vendor.openValidCsvRows(split(input, i), { ...config, names: 'alias', includeSourcePosition: true });
    const events = await drainImport(rows);
    assert.deepEqual(events.map(e => ({ ...e.row })), [{ id: null, label: 'NULL' }, { id: 'NA', label: ' a\n#b ' }]);
    assert.deepEqual(events.map(e => e.rowIndex), [3n, 4n]);
    assert.equal(input.subarray(Number(events[0].start), Number(events[1].end)).toString(), body);
    assert.equal(rows.report.rowsExamined, 6n);
    assert.deepEqual([rows.commentsSkipped, rows.rowsSkippedAfterHeader, rows.blankRowsSkipped], [1n, 1n, 1n]);
  }
  for (const [method, suffix] of [['openValidCsv', body], ['openInvalidCsv', 'short']]) {
    assert.deepEqual(await collect(vendor[method](input, { ...config, chunkBytes: 1 })), Buffer.from(bom + names + suffix));
  }
  assert.throws(() => vendor.validateCsv(input, { ...config, maxPreambleBytes: config.maxPreambleBytes - 1 }), { code: 'limit_exceeded' });
  assert.throws(() => vendor.validateCsv(input, { ...config, maxRows: 5 }), { code: 'limit_exceeded' });
}
{
  const sale = lc.object({ active: lc.boolean(), cost: lc.decimal(10, 2), day: lc.date32(), time: lc.timestamp('ms', 'UTC') });
  const columnFormats = { active: { trueValues: ['Y'], falseValues: ['N'] }, cost: { decimalPoint: ',', thousands: '.' },
    day: { pattern: 'DD/MM/YYYY' }, time: { pattern: 'MM/DD/YYYY HH:mm:ss.SSSZ' } };
  const good = 'active;cost;day;time\nY;1.234,50;01/02/2024;01/02/2024 12:30:00.123Z\n';
  const bad = 'true;12.34,50;29/02/2023;02/29/2024 12:30:00.1234Z\n';
  const input = Buffer.from(good + bad);
  const opts = { coerce: true, delimiter: ';', columnFormats };
  const failure = sale.normalizeCsv(input, opts);
  assert.equal(failure.output, null);
  assert.equal(failure.report.errorCount, 4n);
  const events = sale.openCsvEvents(input, opts);
  columnFormats.active.trueValues.length = 0;
  const [first, second] = await drainImport(events);
  assert.equal(first.row.active, true);
  assert.equal(first.row.cost.coefficient, 123450n);
  assert.equal(first.row.day.days, BigInt(Date.UTC(2024, 1, 1) / 86400000));
  assert.equal(first.row.time.ticks, BigInt(Date.UTC(2024, 0, 2, 12, 30, 0, 123)));
  assert.equal(second.errorCount, 4n);
  const producer = { [Symbol.asyncIterator]() { assert.fail('preflight pulled a producer'); } };
  for (const format of [{ day: { decimalPoint: '.' } }, { missing: {} }, { cost: { decimalPoint: ',', thousands: ',' } },
    { active: { trueValues: ['X'], falseValues: ['X'] } }]) {
    assert.throws(() => sale.openCsvEvents(producer, { ...opts, columnFormats: format }), { code: 'invalid_options' });
  }
  assert.throws(() => sale.openCsvEvents(producer, { columnFormats: { day: { pattern: 'DD/MM/YYYY' } } }), { code: 'invalid_options' });
}
{
  const { gzipSync, createGunzip } = await import('node:zlib');
  const { Readable } = await import('node:stream');
  const model = lc.object({ x: lc.int64() });
  const input = Buffer.from('x\n1\n0\nb\n3\n');
  const source = Readable.from([gzipSync(input)]).pipe(createGunzip());
  const batches = model.openValidCsvBatches(source, { coerce: true, batchRows: 2 });
  assert.deepEqual((await drainImport(batches)).map(b => b.map(r => r.x)), [[1n, 0n], [3n]]);
  assert.equal(batches.rowsRejected, 1n);
  const settings = { coerce: true, batchRows: 2, maxBatchOutputBytes: 217 };
  assert.deepEqual((await drainImport(model.openValidCsvBatches(input, settings))).map(b => b.length), [1, 1, 1]);
  const small = model.openValidCsvBatches(input, { ...settings, maxBatchOutputBytes: 216 });
  await assert.rejects(small.next(), /maxBatchOutputBytes/);
  assert.equal(small.report, null);
  const [e] = await drainImport(model.openCsvEvents(Buffer.from('\ufeff7\n'), { coerce: true, header: ['x'], allowUtf8Bom: true, includeRaw: true }));
  assert.deepEqual([e.start, e.end, Buffer.from(e.rawBytes).toString()], [3n, 5n, '7\n']);
  for (const [operation, method, config] of [['events', 'openCsvEvents', { maxRowErrors: 4 }],
    ['invalid_rows', 'openInvalidCsvRows', { maxRowErrors: 0 }], ['invalid_csv', 'openInvalidCsv', {}],
    ['batches', 'openValidCsvBatches', { batchRows: 1 }]]) {
    const opts = { ...config, coerce: true };
    const { requiredBytes } = model.estimateWorkspace('csv', { ...opts, operation });
    assert.throws(() => model[method](input, { ...opts, memoryBudgetBytes: requiredBytes - 1 }), { code: 'memory_budget' });
    const it = model[method](input, { ...opts, memoryBudgetBytes: requiredBytes });
    await drainImport(it);
    assert.equal(it.report.managedBytes, requiredBytes);
  }
}
{
  const suggestion = lc.csv.sniff(Buffer.from('a,b\n"c,d",e\n"unfinished'));
  assert.deepEqual([suggestion.delimiter, suggestion.records, suggestion.quoteChar], [',', 2, '"']);
  for (const sample of ['a,b\n', 'a,b;c\nd,e;f\n', 'x'.repeat(65536)]) {
    assert.equal(lc.csv.sniff(Buffer.from(sample)).inconclusive, true);
  }
  assert.throws(() => lc.csv.sniff(Buffer.alloc(65537)), { code: 'limit_exceeded' });
  const input = Buffer.from('a\tb\n1\t\n2\n');
  for (let i = 0; i <= input.length; i++) {
    const preview = await lc.csv.preview(split(input, i), { rows: 3, header: true, ...lc.csv.TSV });
    assert.deepEqual(preview.rows, [['1', ''], ['2']]);
    assert.deepEqual(preview.header, ['a', 'b']);
    assert.deepEqual(preview.locations.map(l => [l.rowIndex, l.start, l.end]), [[0n, 4n, 7n], [1n, 7n, 9n]]);
    assert.ok(preview.eof);
  }
  const strings = lc.csv.openRows(input, lc.csv.TSV);
  assert.deepEqual(await drainImport(strings), [['a', 'b'], ['1', ''], ['2']]);
  assert.equal(strings.progress.rowsExamined, 3n);
  const first = Buffer.from('h,i\n"é\n\0",\n');
  const raw = Buffer.concat([first, Buffer.from('#ignored\n\n"unfinished')]);
  for (let i = 0; i <= raw.length; i++) {
    const rows = lc.csv.openRows(split(raw, i), { header: true, comment: '#', skipBlankLines: true });
    assert.equal(rows.location, null);
    const row = await rows.next();
    assert.deepEqual(rows.header, ['h', 'i']);
    await assert.rejects(rows.next(), { code: 'invalid_csv' });
    assert.deepEqual(rows.location, { rowIndex: 0n, start: 4n, end: BigInt(first.length) });
    assert.deepEqual(row.value, ['é\n\0', '']);
  }
  const dir = await mkdtemp(join(tmpdir(), 'licanius-strings-'));
  try {
    const path = join(dir, 'rows.csv');
    await writeFile(path, 'a\nb\n');
    const config = { chunkBytes: 8 * 1024 ** 2, maxRecordBytes: 4, maxFields: 1 };
    const minimum = source => {
      let low = 1, high = 64 * 1024 ** 2;
      while (low < high) {
        const memoryBudgetBytes = Math.floor((low + high) / 2);
        try { lc.csv.openRows(source, { ...config, memoryBudgetBytes }); high = memoryBudgetBytes; }
        catch (error) { assert.equal(error.code, 'memory_budget'); low = memoryBudgetBytes + 1; }
      }
      return low;
    };
    // The file window is live alongside the scratch copy.
    const memoryBudgetBytes = minimum({ path });
    const bufferBudget = minimum(Buffer.from('a\nb\n'));
    assert.equal(memoryBudgetBytes - bufferBudget, config.chunkBytes);
    assert.deepEqual(await drainImport(lc.csv.openRows({ path }, { ...config, memoryBudgetBytes })), [['a'], ['b']]);
    assert.deepEqual((await lc.csv.preview({ path }, { ...config, rows: 2, memoryBudgetBytes })).rows, [['a'], ['b']]);
    await assert.rejects(lc.csv.preview({ path }, { ...config, rows: 2, memoryBudgetBytes: memoryBudgetBytes - 1 }),
      { code: 'memory_budget' });

    // A byte view or async iterable can carry path metadata without reading a file.
    for (const source of [
      Object.assign(Buffer.from('x\n'), { path }),
      Object.assign(new Uint8Array([120, 10]), { path }),
      { path, async *[Symbol.asyncIterator]() { yield Buffer.from('x\n'); } },
    ]) {
      const exact = { ...config, memoryBudgetBytes: bufferBudget };
      assert.deepEqual(await drainImport(lc.csv.openRows(source, exact)), [['x']]);
      assert.deepEqual((await lc.csv.preview(source, { ...exact, rows: 1 })).rows, [['x']]);
      assert.throws(() => lc.csv.openRows(source, { ...config, memoryBudgetBytes: bufferBudget - 1 }),
        { code: 'memory_budget' });
    }

    // Only acquisition may invoke source getters, including on failure.
    for (const [key, budget] of [['path', memoryBudgetBytes], [Symbol.asyncIterator, bufferBudget]]) {
      let reads = 0;
      const cause = new Error('source unavailable');
      const source = { get [key]() { reads++; throw cause; } };
      const short = { ...config, memoryBudgetBytes: budget - 1 };
      assert.throws(() => lc.csv.openRows(source, short), { code: 'memory_budget' });
      await assert.rejects(lc.csv.preview(source, { ...short, rows: 1 }), { code: 'memory_budget' });
      const rows = lc.csv.openRows(source, { ...config, memoryBudgetBytes: budget });
      assert.equal(reads, 0);
      const failed = error => error.code === 'producer' && error.cause === cause;
      await assert.rejects(rows.next(), failed);
      await assert.rejects(lc.csv.preview(source, { ...config, rows: 1, memoryBudgetBytes: budget }), failed);
      assert.equal(reads, 2);
    }
  } finally { await rm(dir, { recursive: true }); }
  const earlyRows = lc.csv.openRows(Buffer.from('a,b\rx\n'), { allowBareCR: true });
  assert.deepEqual((await earlyRows.next()).value, ['a', 'b']);
  await earlyRows.return();
  assert.deepEqual(earlyRows.location, { rowIndex: 0n, start: 0n, end: 4n });
  await assert.rejects(lc.csv.preview(input, { rows: 2, maxRows: 1 }), { code: 'invalid_options' });
  assert.equal((await lc.csv.preview(Buffer.from('a\n'), { rows: 1, maxOutputBytes: 305 })).eof, false);
  await assert.rejects(lc.csv.preview(Buffer.from('a\n'), { rows: 1, maxOutputBytes: 304 }), { code: 'limit_exceeded' });
  let closed = 0;
  async function* prefix() {
    try { yield Buffer.from('x\n1\n'); assert.fail('excess pull'); }
    finally { closed++; }
  }
  assert.deepEqual((await lc.csv.preview(prefix(), { header: true, rows: 1 })).rows, [['1']]);
  assert.equal(closed, 1);
  const nestedInput = Buffer.from('values\n[1]\nbad\n');
  const [one, rejected] = await drainImport(nested.openCsvEvents(nestedInput, { includeRaw: true }));
  assert.deepEqual(one.row.values, [1n]);
  assert.ok(rejected.errors.length);
  assert.equal(Buffer.from(rejected.rawBytes).toString(), 'bad\n');
  assert.equal((await collect(nested.openInvalidCsv(nestedInput))).toString(), 'values\nbad\n');
  const wide = Buffer.from('values\n[1]\n[2],extra\n');
  const expected = {
    row: 1n, code: 'extra_field', scope: 'row', path: [], pathTruncated: false,
    fieldIndex: null, field: null, component: null, ruleId: null,
    sourceIndex: null, sourceName: null, expectedType: null, actualType: null,
  };
  for (const maxErrors of [0, 1]) {
    for (const method of ['openCsvEvents', 'openInvalidCsvRows']) {
      const stream = nested[method](wide, { maxErrors });
      const rejection = (await drainImport(stream)).at(-1);
      assert.equal(rejection.kind, 'rejected');
      assert.deepEqual(rejection.errors, [expected]);
      assert.ok(Object.isFrozen(rejection.errors[0]) && Object.isFrozen(rejection.errors[0].path));
      assert.equal(stream.report.errorCount, 1n);
      assert.deepEqual(stream.report.errors, [expected].slice(0, maxErrors));
    }
  }
  for (const [source, settings] of [[Buffer.from('x\n1\n"'), {}], [Buffer.from([35, 255, 10]), { comment: '#' }],
    [Buffer.from('"bad'), { skipRows: 1 }], [Buffer.from('x\n'), { skipRows: 2 }]]) {
    const it = text.openCsvEvents(source, settings);
    await assert.rejects(drainImport(it), { code: 'invalid_csv' });
    assert.equal(it.report, null);
  }
}

{
  const model = lc.object({ x: lc.int64() });
  const skip = { skipRowsAfterHeader: 1, chunkBytes: 1 };
  for (const header of ['x', 'x\n', '"x"', 'x\r\n']) {
    const input = Buffer.from(header);
    const expected = { code: 'invalid_csv', byteOffset: input.length, message: /short_preamble/ };
    assert.throws(() => model.validateCsv(input, skip), expected);
    await assert.rejects(model.normalizeCsv(split(input, 1), skip), expected);
    for (const method of ['openValidCsv', 'openCsvEvents', 'openValidCsvRows']) {
      const stream = model[method](input, skip);
      await assert.rejects(drainImport(stream), expected);
      assert.equal(stream.report, null);
      assert.equal(stream.rowsSkipped, null);
    }
    await assert.rejects(lc.csv.preview(input, { ...skip, header: true, rows: 1 }), expected);
  }
  assert.equal(model.validateCsv(Buffer.from('wrong'), skip).stage, 'metadata');
  assert.ok(model.validateCsv(Buffer.from('x\nunits'), skip).valid);
  assert.ok(model.validateCsv(Buffer.from('x')).valid);
  const file = Buffer.from('\ufeff#\nx\n7\n');
  assert.throws(() => lc.csv.sniff(Buffer.from([97, 255])), { code: 'invalid_csv' });
  for (let n = 0; n < 5; n++) {
    assert.throws(() => model.validateCsv(file, { comment: '#', allowUtf8Bom: true, maxPreambleBytes: n }), { code: 'limit_exceeded' });
  }
  assert.ok(model.validateCsv(file, { comment: '#', allowUtf8Bom: true, maxPreambleBytes: 5, coerce: true }).valid);
  const valid = Buffer.from('x\n1\n2\n');
  assert.equal((await collect(model.openInvalidCsv(valid, options))).toString(), 'x\n');
  const settings = { coerce: true, batchRows: 8 };
  const invalid = model.openValidCsvBatches(Buffer.from('x\n' + '!\n'.repeat(2000)), settings);
  assert.deepEqual(await drainImport(invalid), []);
  assert.equal(invalid.rowsRejected, 2000n);
  const it = model.openValidCsvBatches(valid, settings);
  const batch = (await it.next()).value;
  await it.return();
  assert.equal(it.report, null);
  assert.deepEqual(batch.map(r => r.x), [1n, 2n]);
  const late = model.openValidCsvBatches(Buffer.from('x\n1\n"'), settings);
  await assert.rejects(late.next(), { code: 'invalid_csv' });
  assert.equal(late.report, null);
  for (const open of [
    (input, signal) => model.openCsvEvents(input, { ...options, signal }),
    (input, signal) => model.openInvalidCsvRows(input, { ...options, signal }),
    (input, signal) => model.openValidCsvBatches(input, { ...settings, signal }),
    (input, signal) => lc.csv.openRows(input, { signal }),
  ]) {
    const controller = new AbortController();
    let release, started, returns = 0;
    const pulling = new Promise(resolve => { started = resolve; });
    const producer = {
      [Symbol.asyncIterator]() { return this; },
      next() { started(); return new Promise(resolve => { release = resolve; }); },
      async return() { returns++; return { done: true }; },
    };
    const stream = open(producer, controller.signal);
    const pending = stream.next();
    await pulling;
    controller.abort();
    release({ value: valid });
    await assert.rejects(pending, { name: 'AbortError' });
    await stream.return();
    assert.equal(returns, 1);
    assert.ok(stream.report == null);
  }
}
