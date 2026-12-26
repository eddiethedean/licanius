// Invoked by run_phase_16.py from an isolated npm installation.
'use strict';
const assert = require('node:assert/strict');
const { join } = require('node:path');
const { createRequire } = require('node:module');
const fs = require('node:fs');
const { lc, loadContract } = createRequire(join(process.cwd(), 'package.json'))('licanius');
const [dir, size, density, mode, repeats] = process.argv.slice(2);
const n = Number(size), coerce = mode === 'text';
const bytes = name => fs.readFileSync(join(dir, name));
const model = loadContract(bytes('order.json'));
const authored = lc.objectEntries([['order_id', lc.uint64().ge(1n)]]).compile({ name: 'Order' });
assert.deepEqual(authored.exportContract(), model.exportContract());
fs.writeFileSync(join(dir, 'node.json'), authored.exportContract());

const ids = [9007199254740992n, 9007199254740993n];
const values = [...ids.map(id => coerce ? String(id) : id), coerce ? 'bad' : 0n];
const rows = values.map(order_id => Object.freeze({ order_id }));
function index(i) {
  if (density === 'dense' || (density === 'late' && i === n - 1)
      || (density === 'sparse' && i % 1000 === 999)) return 2;
  return i % 2;
}
function* stream() {
  for (let i = 0; i < n; i++) yield rows[index(i)];
}
function prepare(route) {
  switch (route) {
    case 'Records': return Array.from(stream());
    case 'Iterator': return model.readRecords(stream);
    case 'Columns': return { order_id: Array.from({ length: n }, (_, i) => values[index(i)]) };
    case 'Json': return bytes('rows.json');
    case 'Ipc': return bytes('rows.arrow');
  }
}
for (const route of ['Records', 'Iterator', 'Columns', 'Json', 'Ipc']) {
  const start = process.hrtime.bigint();
  const data = prepare(route);
  const prepNs = Number(process.hrtime.bigint() - start);
  for (const normalize of [false, true]) for (const summarize of [false, true]) for (const maxErrors of [0, 100]) {
    const op = normalize ? 'normalize' : 'validate';
    const options = { coerce, summarize, maxErrors,
      ...(normalize && { maxOutputBytes: 2 ** 30 }),
      ...(route === 'Ipc' ? { maxBatches: 65536, ...(coerce && { textSources: { order_id: 'Utf8' } }) }
        : { maxRows: 5000000 }) };
    for (let repeat = 0; repeat < Number(repeats); repeat++) {
      const begin = process.hrtime.bigint();
      const result = route === 'Iterator' ? data[op](options) : model[op + route](data, options);
      const elapsedNs = Number(process.hrtime.bigint() - begin);
      const report = normalize ? result.report : result;
      const { output } = result;
      if (normalize) {
        if (density !== 'valid') assert.equal(output, null);
        else if (route === 'Ipc') fs.writeFileSync(join(dir, `node-${Number(summarize)}-${maxErrors}-${repeat}.arrow`), output);
        else {
          const columns = route === 'Columns';
          const list = columns ? output.order_id : output;
          assert.equal(list.length, n);
          for (let i = 0; i < n; i++) assert.equal(columns ? list[i] : list[i].order_id, ids[i % 2]);
        }
      }
      console.log(JSON.stringify({ route, normalize, summarize, maxErrors, repeat, prepNs, elapsedNs,
        managedBytes: report.managedBytes, copiedIpcBytes: report.copiedIpcBytes,
        rows: Number(report.rowsExamined), count: Number(report.errorCount), truncated: report.truncated,
        details: report.errors.map(e => [Number(e.row), e.path, e.code]),
        groups: report.failureSummary?.map(e => [e.field, e.code, Number(e.count)]) ?? null }));
    }
  }
}
