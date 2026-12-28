// Replay the seeded producer cases without an Arrow JS dependency.
'use strict';
const assert = require('node:assert/strict');
const { readFileSync, writeFileSync } = require('node:fs');
const { join } = require('node:path');
const { createRequire } = require('node:module');
const { loadContract } = createRequire(join(process.cwd(), 'package.json'))('licanius');
const dir = process.argv[2];
const read = name => readFileSync(join(dir, name));
const plan = loadContract(read('order.json'));
for (const [i, item] of JSON.parse(read('cases.json')).entries()) {
  const source = read(i + '.arrow');
  const original = Buffer.from(source);
  const { report, output } = plan.normalizeIpc(source, {
    coerce: true, textSources: { order_id: item.layout }, maxErrors: item.cap, maxBatches: 3,
  });
  assert.deepEqual(source, original);
  assert.equal(report.rowsExamined, BigInt(item.size));
  assert.equal(report.errorCount, BigInt(item.count));
  assert.equal(report.truncated, item.count > item.cap);
  assert.deepEqual(report.errors.map(e => [Number(e.row), e.code]), item.errors);
  if (item.count) assert.equal(output, null);
  else writeFileSync(join(dir, i + '.out'), output);
}
