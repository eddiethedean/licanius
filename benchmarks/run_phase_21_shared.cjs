'use strict';
// Shared scalar conversion controls for run_phase_21_shared.py.
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { createRequire } = require('node:module');
const { join } = require('node:path');
const { performance } = require('node:perf_hooks');
const [npm, root, out, route, mode] = process.argv.slice(2);
const plan = createRequire(join(npm, 'package.json'))('licanius').loadContract(readFileSync(join(root, 'order.json')));
const options = { coerce: true, maxErrors: 100, summarize: true };
const n = 100_000;
let data = readFileSync(join(out, route === 'arrow' ? 'orders.arrow' : 'orders.json'));
if (route === 'arrow') {
  options.textSources = { order_id: 'Utf8', quantity: 'Utf8', price: 'Utf8', paid: 'Utf8' };
} else if (route !== 'json') {
  data = JSON.parse(data);
  if (route === 'columns') data = Object.fromEntries(Object.keys(data[0]).map(k => [k, data.map(r => r[k])]));
  if (route === 'normalize') {
    for (let i = 1009; i <= n; i += 1009) data[i - 1].quantity = String(i % 20 + 1);
  }
}
const fn = { arrow: 'validateIpc', json: 'validateJson', columns: 'validateColumns',
  normalize: 'normalizeRecords', records: 'validateRecords' }[route];

function call(check = false) {
  const start = performance.now();
  const result = plan[fn](data, options);
  const report = result.report ?? result;
  const seconds = (performance.now() - start) / 1000;
  const errors = route === 'normalize' ? 0 : Math.floor(n / 1009);
  assert.equal(report.rowsExamined, BigInt(n));
  assert.equal(report.errorCount, BigInt(errors));
  assert.equal(report.errors.length, errors);
  assert.equal(report.truncated, false);
  for (const [i, e] of report.errors.entries()) {
    assert.equal(e.row, BigInt((i + 1) * 1009 - 1));
    assert.equal(e.field, 'quantity');
    assert.equal(e.code, 'invalid_token');
  }
  assert.deepEqual(report.failureSummary, errors ? [
    { fieldIndex: 1, field: 'quantity', code: 'invalid_token', count: BigInt(errors) },
  ] : []);
  if (route === 'normalize') {
    assert.equal(result.output.length, n);
    if (check) for (const [index, row] of result.output.entries()) {
      const i = index + 1;
      assert.deepEqual(Object.values(row), [BigInt(i), i % 20 + 1,
        Number(String(i % 491) + '.' + String(i % 100).padStart(2, '0')), true, 'shipment', '']);
    }
  }
  return { seconds, managedBytes: report.managedBytes, errors };
}

async function main() {
  if (mode === 'rss') {
    const input = require('node:readline').createInterface({ input: process.stdin })[Symbol.asyncIterator]();
    global.gc();
    console.log('ready');
    await input.next();
    const sample = call();
    console.log(JSON.stringify({ ...sample, highWaterBytes: process.resourceUsage().maxRSS * 1024 }));
    await input.next();
    process.exit(0);
  }
  const warmup = call(true), samples = [];
  for (let i = 0; i < 5; i++) {
    global.gc();
    samples.push(call());
  }
  console.log(JSON.stringify({ warmup, samples }));
}
main().catch(e => { console.error(e); process.exitCode = 1; });
