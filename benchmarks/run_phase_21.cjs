'use strict';

// Phase 0.21 Node V6 worker. See run_phase_21_node.py for the driver.
// Resolve both installed packages from the benchmark directory, never a checkout.
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { createReadStream, readFileSync } = require('node:fs');
const { createRequire } = require('node:module');
const { join, resolve } = require('node:path');
const { performance } = require('node:perf_hooks');
const { Readable } = require('node:stream');
const { finished, pipeline } = require('node:stream/promises');
const { setTimeout: sleep } = require('node:timers/promises');
const [dir, mode, op, fixture, methods, round] = process.argv.slice(2);
const local = createRequire(resolve(dir, 'package.json'));
const { parse } = local('csv-parse');
const { loadContract } = local('licanius');
const plan = loadContract(readFileSync(join(dir, 'order.json')));
const manifest = JSON.parse(readFileSync(join(dir, 'fixtures.json')));
const file = join(dir, fixture + '.csv');
const N = 1_000_000;
const windowSize = 65536;
const opts = { coerce: true, maxErrors: 100, summarize: true };
const csvOpts = { ...opts, chunkBytes: windowSize };
const parserOpts = { cast: false, encoding: 'utf8' };
if (fixture === 'alternate') {
  Object.assign(csvOpts, { delimiter: '|', quoteChar: "'", escapeChar: '\\', doubleQuote: false });
  Object.assign(parserOpts, { delimiter: '|', quote: "'", escape: '\\' });
}
const header = ['quantity', 'order_id', 'price', 'paid', 'memo', 'comment'];
const keys = ['order_id', 'quantity', 'price', 'paid', 'memo', 'comment'];
const stride = Number(fixture?.split('-')[1]);
const filter = op === 'filter' || op === 'slowBytes';
const typed = op === 'typed' || op === 'slowRows';
const normalize = op === 'normalize';
const verify = mode === 'check';
const seconds = start => (performance.now() - start) / 1000;
const stringify = x => JSON.stringify(x, (_, v) => typeof v === 'bigint' ? v.toString() : v);

function failures() {
  if (fixture === 'dense-invalid')
    return [['quantity', 'out_of_range'], ['price', 'lower_bound'], ['paid', 'invalid_token']];
  if (fixture === 'late-invalid' || fixture === 'quoted-sparse' || filter)
    return [['quantity', 'invalid_token']];
  return [];
}

function checkReport(r) {
  const groups = failures();
  const every = filter ? stride : fixture === 'quoted-sparse' ? 1009 : fixture === 'late-invalid' ? N : 1;
  const n = Math.floor(N / every);
  const count = n * groups.length;
  assert.equal(r.rowsExamined, BigInt(N));
  assert.equal(r.errorCount, BigInt(count));
  assert.equal(r.valid, count === 0);
  assert.equal(r.status, count ? 'invalid' : 'valid');
  assert.equal(r.stage, 'data');
  assert.equal(r.truncated, count > 100);
  assert.equal(r.operation, normalize ? 'normalize' : 'validate');
  assert.deepEqual(r.failureSummary, groups.map(([field, code]) =>
    ({ fieldIndex: keys.indexOf(field), field, code, count: BigInt(n) })));
  assert.equal(r.errors.length, Math.min(count, 100));
  for (const [i, e] of r.errors.entries()) {
    const [field, code] = groups[i % groups.length];
    assert.equal(e.row, BigInt((Math.floor(i / groups.length) + 1) * every - 1));
    assert.equal(e.field, field);
    assert.equal(e.fieldIndex, keys.indexOf(field));
    assert.equal(e.code, code);
    assert.equal(e.scope, 'field');
    assert.deepEqual(e.path, [field]);
  }
}

// Check every key, type, value and accepted ordinal independently of either parser.
function inspect(row, i, hash) {
  const memo = i % 7 || fixture === 'plain-valid' ? 'shipment' :
    fixture === 'alternate' ? "priority|O'Brien\r\n東京" : 'priority, "west"\r\n東京';
  assert.equal(Object.keys(row).join(','), keys.join(','));
  assert.equal(row.order_id, BigInt(i));
  assert.equal(row.quantity, i % 20 + 1);
  assert.equal(row.price, Number((i % 491) + '.' + String(i % 100).padStart(2, '0')));
  assert.equal(row.paid, true);
  assert.equal(row.memo, memo);
  assert.equal(row.comment, '');
  hash.update(JSON.stringify([String(row.order_id), row.quantity, row.price, row.paid, row.memo, row.comment]) + '\n');
}

function aggregate() {
  const errors = [], groups = new Map();
  let rowsExamined = 0n, errorCount = 0n, managedBytes = 0;
  return {
    merge(r) {
      managedBytes = Math.max(managedBytes, r.managedBytes);
      for (const e of r.errors) {
        if (errors.length === 100) break;
        errors.push({ ...e, row: rowsExamined + e.row });
      }
      for (const g of r.failureSummary) {
        const k = g.fieldIndex + ':' + g.code;
        if (groups.has(k)) groups.get(k).count += g.count;
        else groups.set(k, { ...g });
      }
      rowsExamined += r.rowsExamined;
      errorCount += r.errorCount;
    },
    report() {
      return { rowsExamined, errorCount, managedBytes, errors, failureSummary: [...groups.values()],
        valid: errorCount === 0n, truncated: errorCount > 100n, stage: 'data',
        status: errorCount ? 'invalid' : 'valid', operation: normalize ? 'normalize' : 'validate' };
    },
  };
}

function bind(names) {
  assert.deepEqual(names, header);
  return names;
}

async function recordsControl(consume) {
  const totals = aggregate();
  const batch = [];
  let output = normalize ? [] : null;
  const options = { ...opts, maxOutputBytes: 2 ** 30 };
  function flush() {
    const result = normalize || typed ? plan.normalizeRecords(batch, options) : null;
    totals.merge(result ? result.report : plan.validateRecords(batch, opts));
    if (normalize) {
      if (!result.output) output = null;
      else if (output) output.push(...result.output);
    } else if (typed) {
      // Only valid fixtures have a batch normalization control.
      assert(result.output);
      for (const row of result.output) consume(row);
    }
    batch.length = 0;
  }
  const parser = parse({ ...parserOpts, columns: bind });
  parser.on('data', row => {
    batch.push(row);
    if (batch.length === 4096) flush();
  });
  await pipeline(createReadStream(file, { highWaterMark: windowSize }), parser);
  if (batch.length) flush();
  return { report: totals.report(), output };
}

async function parseOnly(objects) {
  let rows = objects ? 0 : -1;
  const parser = parse({ ...parserOpts, columns: objects ? bind : false });
  parser.on('data', () => { rows++; });
  await pipeline(createReadStream(file, { highWaterMark: windowSize }), parser);
  return { rows };
}

// csv-parse raw:true can drop the LF of CRLF. Retain only input chunks
// intersecting the current group and slice by cumulative info.bytes.
async function filterControl(emit) {
  const totals = aggregate();
  const chunks = [], group = [], ends = [];
  let offset = 0, skipped = 0, received = 0, peak = 0, headerSeen = false;
  function forward(end, keep) {
    while (offset < end) {
      const { block, base } = chunks[0];
      const next = Math.min(end, base + block.length);
      if (keep) emit(block.subarray(offset - base, next - base));
      offset = next;
      if (next === base + block.length) chunks.shift();
    }
  }
  function flush() {
    const r = plan.validateRecords(group, opts);
    assert(!r.truncated);
    totals.merge(r);
    let rejected = 0;
    for (let i = 0; i < ends.length; i++) {
      const bad = rejected < r.errors.length && Number(r.errors[rejected].row) === i;
      if (bad) rejected++;
      forward(ends[i], !bad);
    }
    assert.equal(rejected, r.errors.length);
    skipped += rejected;
    group.length = ends.length = 0;
  }
  const parser = parse({ ...parserOpts, info: true, columns: false });
  parser.on('data', ({ record, info }) => {
    if (!headerSeen) {
      bind(record);
      headerSeen = true;
      forward(info.bytes, true);
      return;
    }
    const row = {};
    for (let i = 0; i < header.length; i++) row[header[i]] = record[i];
    group.push(row);
    ends.push(info.bytes);
    if (group.length === 100) flush();
  });
  const source = createReadStream(file, { highWaterMark: windowSize });
  source.on('data', block => {
    chunks.push({ block, base: received });
    received += block.length;
    peak = Math.max(peak, received - chunks[0].base);
    assert(peak <= 3 * windowSize);
  });
  await pipeline(source, parser);
  if (group.length) flush();
  assert.equal(offset, received);
  return { report: totals.report(), skipped: BigInt(skipped), retainedInput: peak };
}

async function run(method) {
  const hash = verify ? createHash('sha256') : null;
  const prefix = Buffer.from(header.join(',') + '\r\n2,1,1.01,true,shipment,\r\n');
  const buf = filter ? Buffer.alloc(windowSize) : null;
  let first = null, size = 0, number = 0, ordinal = 0;
  function emit(block) {
    // Both paths drain into the same fixed-size, reusable byte sink.
    let pos = 0;
    while (pos < block.length) {
      const startAt = size % windowSize;
      const part = block.subarray(pos, pos + windowSize - startAt);
      buf.set(part, startAt);
      size += part.length;
      pos += part.length;
      if (first === null && size >= prefix.length) {
        first = seconds(start);
        assert(buf.subarray(0, prefix.length).equals(prefix));
      }
    }
    if (hash) hash.update(block);
  }
  function consume(row) {
    if (number++ === 0) first = seconds(start);
    if (hash) {
      ordinal++;
      if (fixture === 'quoted-sparse' && ordinal % 1009 === 0) ordinal++;
      inspect(row, ordinal, hash);
    }
  }
  const source = { path: file };
  const start = performance.now();
  let result;
  if (op === 'parse') {
    result = await parseOnly(method === 'objects');
  } else if (method === 'control') {
    result = filter ? await filterControl(emit) : await recordsControl(consume);
  } else if (typed || filter) {
    const stream = typed ? plan.openValidCsvRows(source, csvOpts) : plan.openValidCsv(source, csvOpts);
    let nextPause = 262144;
    for await (const value of stream) {
      if (typed) consume(value);
      else emit(value);
      if (op === 'slowRows' && number % 8192 === 0) await sleep(1);
      if (op === 'slowBytes' && size >= nextPause) {
        await sleep(1);
        nextPause += 262144;
      }
    }
    result = { report: stream.report, skipped: stream.rowsSkipped };
  } else if (normalize) {
    result = await plan.normalizeCsv(source, { ...csvOpts, maxOutputBytes: 2 ** 30 });
  } else {
    result = { report: await plan.validateCsv(source, csvOpts) };
  }
  const time = seconds(start);
  if (op === 'parse') {
    assert.equal(result.rows, N);
    return { time, rows: N };
  }
  const r = result.report;
  checkReport(r);
  if (filter) {
    assert.equal(result.skipped, BigInt(Math.floor(N / stride)));
    const golden = manifest['accepted-' + stride + '.csv'];
    assert.equal(size, golden.bytes);
    if (hash) assert.equal(hash.copy().digest('hex'), golden.sha256);
  }
  if (typed) {
    assert.equal(number, N - Number(r.errorCount));
    if (method === 'native') assert.equal(result.skipped, r.errorCount);
  }
  if (normalize) {
    if (!r.valid) assert.equal(result.output, null);
    else {
      assert.equal(result.output.length, N);
      if (hash) for (let i = 0; i < N; i++) inspect(result.output[i], i + 1, hash);
    }
  }
  if (mode === 'rss') globalThis.heldResult = result;
  const sample = { time, managedBytes: r.managedBytes, retainedInput: result.retainedInput };
  if (typed || filter) Object.assign(sample, { first, delivered: typed ? number : N - Number(r.errorCount),
    skipped: Number(r.errorCount), outputBytes: filter ? size : undefined });
  if (verify) {
    const { errors, failureSummary, errorCount, rowsExamined, truncated, operation, status } = r;
    sample.report = { errors, failureSummary, errorCount, rowsExamined, truncated, operation, status };
    if (typed || filter || result.output) sample.sha256 = hash.digest('hex');
  }
  return sample;
}

async function probes() {
  const splits = [];
  for (const parts of [
    ['order_id,quantity,price_cents\r\n', '1,"2",100\r\n', '2,0,-1\r\n', '3,1,0\r\n', '4,0,25'],
    ['id,x\r\n', '1,"a, ""b""\r\n東京"\r\n', '2,ok\r\n'],
  ]) {
    const b = Buffer.from(parts.join(''));
    for (let cut = 0; cut <= b.length; cut++) {
      const p = parse({ cast: false, info: true, columns: false });
      let offset = 0, k = 0;
      p.on('data', ({ info }) => {
        assert.equal(b.subarray(offset, info.bytes).toString(), parts[k++]);
        offset = info.bytes;
      });
      await pipeline(Readable.from([b.subarray(0, cut), b.subarray(cut)]), p);
      assert.equal(k, parts.length);
      assert.equal(offset, b.length);
    }
    splits.push(b.length + 1);
  }
  const h = header.join(',') + '\r\n';
  const row = '2,1,1.01,true,shipment,\r\n';
  const reject = 'oops,2,1.01,true,shipment,\r\n';
  for (const accepted of ['', row]) {
    for (const count of [0, 5000]) {
      const stream = plan.openValidCsv(Buffer.from(h + accepted + reject.repeat(count)), csvOpts);
      let s = '';
      for await (const b of stream) s += b.toString();
      assert.equal(s, h + accepted);
      assert.equal(stream.rowsSkipped, BigInt(count));
      assert.equal(stream.report.rowsExamined, BigInt(count + Number(!!accepted)));
    }
  }
  for (const open of ['openValidCsv', 'openValidCsvRows']) {
    const stream = plan[open]({ path: join(dir, 'plain-valid.csv') }, csvOpts);
    for await (const item of stream) { assert(item); break; }
    assert.equal(stream.report, null);
    assert.equal(stream.rowsSkipped, null);
    const broken = plan[open](Buffer.from(h + row + '"unfinished'), csvOpts);
    await assert.rejects(async () => { for await (const item of broken) assert(item); });
    assert.equal(broken.report, null);
    assert.equal(broken.rowsSkipped, null);
  }
  return { splits, rejectedTail: true, cancellation: true, lateFailure: true };
}

async function main() {
  if (mode === 'probe') return probes();
  if (mode === 'rss') {
    global.gc();
    const lines = require('node:readline').createInterface({ input: process.stdin })[Symbol.asyncIterator]();
    console.log('ready');
    await lines.next();
    const result = await run(methods);
    console.log(stringify({ ...result, highWaterBytes: process.resourceUsage().maxRSS * 1024 }));
    await lines.next();
    process.exit(0);
  }
  if (verify) return run(methods);
  const rounds = [];
  for (let i = 0; i < 6; i++) {
    const order = methods.split(',');
    if ((Number(round) + i) % 2) order.reverse();
    const pair = {};
    for (const m of order) {
      global.gc();
      pair[m] = await run(m);
    }
    rounds.push(pair);
  }
  return { warmup: rounds[0], samples: rounds.slice(1) };
}

main().then(v => console.log(stringify(v))).catch(e => { console.error(e); process.exitCode = 1; });
