// Invoked by run_phase_17.py with the same source and exported plan as Python.
'use strict';
const { join } = require('node:path');
const { createRequire } = require('node:module');
const { readFileSync, writeFileSync } = require('node:fs');
const { loadContract } = createRequire(join(process.cwd(), 'package.json'))('licanius');
const [dir, layout, mode, repeats, route] = process.argv.slice(2);
const plan = loadContract(readFileSync(join(dir, 'order.json')));
const source = readFileSync(join(dir, 'input.arrow'));
const table = route === 'table'
  ? createRequire(join(process.cwd(), 'package.json'))('apache-arrow').tableFromIPC(source)
  : null;
const options = mode === 'strict' ? {} : { coerce: true, textSources: { order_id: layout } };
options.maxBatches = 65536;
if (mode === 'normalize') options.maxOutputBytes = 2 ** 30;
for (let i = 0; i < Number(repeats); ++i) {
  const start = process.hrtime.bigint();
  const result = table ? plan.validateTable(table, options)
    : mode === 'normalize' ? plan.normalizeIpc(source, options) : plan.validateIpc(source, options);
  const elapsed = Number(process.hrtime.bigint() - start);
  const report = result.report ?? result;
  if (result.output) writeFileSync(join(dir, i + '.arrow'), result.output);
  console.log(JSON.stringify([elapsed, Number(report.rowsExamined), Number(report.errorCount),
    report.truncated, report.errors.map(e => [Number(e.row), e.path, e.code]),
    report.managedBytes, report.copiedIpcBytes, report.encodedIpcBytes, report.decoderPeakUpperBoundBytes]));
}
