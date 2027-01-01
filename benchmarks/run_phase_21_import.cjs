'use strict';
// Worker for run_phase_21_import.py. Resolve the installed addon from DATA.
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { createRequire } = require('node:module');
const { readFileSync, openSync, readSync, closeSync } = require('node:fs');
const { join } = require('node:path');
const { performance } = require('node:perf_hooks');
const [root, out, mode, name, names, trial] = process.argv.slice(2);
const { lc, loadContract } = createRequire(join(root, 'package.json'))('licanius');
const oracle = JSON.parse(readFileSync(join(out, 'oracle.json')));
const item = oracle[name];
const vendor = name === 'vendor';
const source = { path: vendor ? join(out, 'vendor.tsv') : join(root, name + '.csv') };
const plan = loadContract(readFileSync(vendor ? join(out, 'vendor.json') : join(root, 'order.json')));
const sample = Buffer.alloc(65536);
const file = openSync(join(root, 'plain-valid.csv'), 'r');
assert.equal(readSync(file, sample), sample.length);
closeSync(file);
const dialect = vendor ? {
  ...lc.csv.TSV, allowUtf8Bom: true, comment: '#', skipRows: 1, skipRowsAfterHeader: 1, skipBlankLines: true,
  headerTrim: true, headerMap: { External: 'id' }, trim: 'both', columnNullTokens: { label: ['NA'] },
  columnFormats: {
    paid: { trueValues: ['Y'], falseValues: ['N'] }, price: { decimalPoint: ',', thousands: '.' },
    issued: { pattern: 'DD/MM/YYYY' }, posted: { pattern: 'MM/DD/YYYY HH:mm:ss.SSSZ' },
  },
} : name === 'alternate' ? { delimiter: '|', quoteChar: "'", escapeChar: '\\', doubleQuote: false } : {};
const options = { ...dialect, coerce: true, maxErrors: 100, summarize: true };
const stride = name.startsWith('stride-') ? Number(name.split('-')[1]) : 0;
const N = 1_000_000, skipped = stride ? Math.floor(N / stride) : 0;
const check = mode === 'check';
const line = (hash, row) => hash.update(JSON.stringify(row) + '\n');
function encode(hash, r) {
  assert.equal(typeof r.order_id, 'bigint');
  line(hash, [String(r.order_id), r.quantity, r.price.toFixed(2), r.paid, r.memo, r.comment]);
}

async function once(method) {
  if (method === 'preview' || method === 'sniff') {
    const loops = check ? 1 : 100;
    let v;
    const start = performance.now();
    for (let i = 0; i < loops; i++) {
      v = method === 'preview' ? await lc.csv.preview(sample, { header: true, rows: 100 }) : lc.csv.sniff(sample);
    }
    const result = { seconds: (performance.now() - start) / loops / 1000, loops };
    if (check) {
      const h = createHash('sha256');
      line(h, method === 'preview'
        ? [v.header, v.rows, v.locations.map(p => [Number(p.rowIndex), Number(p.start), Number(p.end)]), v.eof]
        : [v.delimiter, v.records, v.candidates, v.quoteChar, v.escapeChar, v.inconclusive]);
      result.sha256 = h.digest('hex');
      assert.equal(result.sha256, oracle.prefix[method]);
    }
    return result;
  }

  const h = createHash('sha256'), markers = createHash('sha256'), raw = createHash('sha256');
  if (method === 'events' || method === 'invalid_rows') raw.update('quantity,order_id,price,paid,memo,comment\r\n');
  let count = 0, delivered = 0, first = 0, polls = 0, stream;
  const start = performance.now();
  switch (method) {
    case 'positional': stream = lc.csv.openRows(source, { header: true, ...dialect }); break;
    case 'invalid_csv': stream = plan.openInvalidCsv(source, options); break;
    case 'invalid_rows': stream = plan.openInvalidCsvRows(source, { ...options, includeRaw: true }); break;
    case 'events': stream = plan.openCsvEvents(source, { ...options, includeRaw: true }); break;
    case 'batches': stream = plan.openValidCsvBatches(source, { ...options, batchRows: 512 }); break;
    default: stream = plan.openValidCsvRows(source, { ...options, includeSourcePosition: method === 'located' });
  }
  for await (const v of stream) {
    if (method === 'invalid_csv') {
      count += v.length;
      if (!first && count >= item.firstBytes) first = performance.now();
      if (check) raw.update(v);
      continue;
    }
    if (!first) first = performance.now();
    count++;
    if (method === 'batches') {
      delivered += v.length;
      if (check) {
        assert.ok(v.length > 0 && v.length <= 512);
        for (const row of v) encode(h, row);
      }
    }
    if (method === 'poll' && count % 4096 === 0) {
      polls++;
      assert.equal(stream.progress.rowsExamined, BigInt(count));
    }
    if (!check) continue;
    if (['events', 'invalid_rows', 'located'].includes(method)) {
      const failed = v.kind === 'rejected';
      line(markers, [Number(v.rowIndex), Number(v.start), Number(v.end), failed]);
      if (method !== 'located') {
        raw.update(v.rawBytes);
        assert.equal(v.end - v.start, BigInt(v.rawBytes.length));
      }
      if (failed) {
        assert.equal(v.errorCount, 1n);
        assert.equal(v.errors.length, 1);
        assert.equal(v.truncated, false);
        assert.equal(v.errors[0].row, v.rowIndex);
        assert.equal(v.errors[0].code, 'invalid_token');
      } else encode(h, v.row);
    } else if (method === 'formats') {
      line(h, [String(v.id), v.paid, String(v.price.coefficient), String(v.issued.days), String(v.posted.ticks), v.label]);
    } else if (method === 'positional') line(h, v);
    else if (method !== 'batches') encode(h, v);
  }
  const r = stream.report, p = stream.progress;
  const seconds = (performance.now() - start) / 1000;
  assert.ok(first);
  assert.equal(p.bytesProcessed, BigInt(item.bytes));
  assert.equal(p.rowsExamined, BigInt(N + (vendor ? 3 : 0)));
  assert.equal(p.rowsAccepted, BigInt(N - skipped));
  assert.equal(p.rowsRejected, BigInt(skipped));
  if (vendor) assert.deepEqual([p.commentsSkipped, p.rowsSkippedAfterHeader, p.blankRowsSkipped], [1n, 1n, 1n]);
  if (method !== 'positional') {
    assert.equal(r.rowsExamined, p.rowsExamined);
    assert.equal(r.errorCount, BigInt(skipped));
    assert.equal(r.truncated, skipped > 100);
    assert.equal(r.errors.length, Math.min(100, skipped));
    assert.deepEqual(r.failureSummary, skipped ? [
      { fieldIndex: 1, field: 'quantity', code: 'invalid_token', count: BigInt(skipped) },
    ] : []);
    for (const [i, e] of r.errors.entries()) {
      assert.equal(e.row, BigInt((i + 1) * stride - 1));
      assert.equal(e.field, 'quantity');
      assert.equal(e.code, 'invalid_token');
    }
  }
  if (method === 'batches') {
    assert.equal(delivered, N - skipped);
    assert.equal(count, Math.ceil(delivered / 512));
  } else if (method === 'invalid_rows') assert.equal(count, skipped);
  else if (method !== 'invalid_csv') assert.equal(count, N);
  const result = { seconds, first: (first - start) / 1000, count, rejected: skipped, polls,
    bytes: Number(p.bytesProcessed), examined: Number(p.rowsExamined), managedBytes: r?.managedBytes ?? null };
  if (check) {
    if (method !== 'invalid_csv' && method !== 'invalid_rows') {
      result.sha256 = h.digest('hex');
      assert.equal(result.sha256, method === 'positional' ? item.positional : item.typed);
    }
    if (['events', 'located', 'invalid_rows'].includes(method)) {
      result.locations = markers.digest('hex');
      assert.equal(result.locations, method === 'invalid_rows' ? item.locations : item.events);
    }
    if (['events', 'invalid_csv', 'invalid_rows'].includes(method)) {
      result.raw = raw.digest('hex');
      assert.equal(result.raw, method === 'events' ? item.sha256 : item.rejected);
    }
  }
  return result;
}

async function main() {
  const methods = names.split(',');
  if (mode === 'rss') {
    const input = require('node:readline').createInterface({ input: process.stdin })[Symbol.asyncIterator]();
    global.gc();
    console.log('ready');
    await input.next();
    const result = await once(methods[0]);
    result.highWaterBytes = process.resourceUsage().maxRSS * 1024;
    console.log(JSON.stringify(result));
    await input.next();
    process.exit(0);
  }
  const runs = [];
  for (let i = 0; i < (check ? 1 : 6); i++) {
    const sample = {};
    global.gc();
    for (const m of (i + Number(trial)) % 2 === 0 ? methods : [...methods].reverse()) sample[m] = await once(m);
    runs.push(sample);
  }
  console.log(JSON.stringify(check ? runs[0] : { warmup: runs[0], samples: runs.slice(1) }));
}
main().catch(e => { console.error(e); process.exitCode = 1; });
