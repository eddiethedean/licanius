'use strict';
const { join } = require('node:path');
const { createRequire } = require('node:module');
const { readFileSync } = require('node:fs');
const assert = require('node:assert/strict');
const installed = createRequire(join(process.cwd(), 'package.json'));
const { loadContract } = installed('licanius');
const read = file => readFileSync(join(process.argv[2], file));
const plan = loadContract(read('plan.json'));
const { errors, ...cfg } = JSON.parse(read('config.json'));
const options = { workers: 1, maxErrors: 100, memoryBudgetBytes: 64 << 20, maxLogicalVisits: cfg.visits,
  maxBatches: cfg.max_batches, maxIpcBytes: ({100000:32, 1000000:320, 5000000:1536})[cfg.rows] * 1048576 };

function adjacent() {
  const a = installed('apache-arrow');
  const dict = (dictionary, type, data, nullBitmap) =>
    a.makeVector(a.makeData({type, data, dictionary, nullBitmap, nullCount: nullBitmap ? -1 : 0}));
  const text = a.vectorFromArray(['ok', ''], new a.Utf8());
  const inner = dict(text, new a.Dictionary(text.type, new a.Int16()), Int16Array.of(1, 0));
  const type = new a.Dictionary(inner.type, new a.Int8());
  const chunks = [];
  for (let start = 0; start < cfg.rows; start += 50000) {
    const data = new Int8Array(50000), mask = new Uint8Array(6250);
    for (let i = 0; i < data.length; ++i) {
      const pos = (start + i) % 3;
      data[i] = Number(pos === 2);
      if (pos !== 1) mask[i >> 3] |= 1 << (i & 7);
    }
    chunks.push(...dict(inner, type, data, mask).data);
  }
  return new a.Table({ x: new a.Vector(chunks) });
}

const direct = cfg.case === 'adjacent';
const input = direct ? adjacent() : read('input.arrow');
const validate = direct ? () => plan.validateTable(input, options) : () => plan.validateIpc(input, options);
for (let i = 0; i < cfg.samples + cfg.warmups; ++i) {
  const start = process.hrtime.bigint();
  const report = validate();
  const elapsed = Number(process.hrtime.bigint() - start);
  assert.equal(report.rowsExamined, BigInt(cfg.rows));
  assert.equal(report.errorCount, BigInt(cfg.count));
  assert.deepEqual(report.errors.map(e => [Number(e.row), e.path, e.code]), errors);
  console.log(JSON.stringify({ ...cfg, host: direct ? 'node-table' : 'node-ipc', iteration: i, elapsed_ns: elapsed,
    managed_bytes: report.managedBytes, copied_ipc_bytes: report.copiedIpcBytes,
    borrowed_buffer_bytes: report.borrowedBufferBytes, copied_buffer_bytes: report.copiedBufferBytes }));
}
