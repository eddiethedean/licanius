// Invoked by run_phase_17.py with the same source and exported plan as Python.
'use strict';
const { join } = require('node:path');
const { createRequire } = require('node:module');
const { readFileSync, writeFileSync } = require('node:fs');
const { loadContract } = createRequire(join(process.cwd(), 'package.json'))('licanius');
const [dir, layout, mode, repeats] = process.argv.slice(2);
const plan = loadContract(readFileSync(join(dir, 'order.json')));
const source = readFileSync(join(dir, 'input.arrow'));
const options = mode === 'strict' ? {} : { coerce: true, textSources: { order_id: layout } };
for (let i = 0; i < Number(repeats); ++i) {
  const start = process.hrtime.bigint();
  const result = mode === 'normalize' ? plan.normalizeIpc(source, options) : plan.validateIpc(source, options);
  const elapsed = Number(process.hrtime.bigint() - start);
  const report = result.report ?? result;
  if (result.output) writeFileSync(join(dir, i + '.arrow'), result.output);
  console.log(JSON.stringify([elapsed, Number(report.rowsExamined), Number(report.errorCount),
    report.truncated, report.errors.map(e => [Number(e.row), e.path, e.code]),
    report.managedBytes, report.copiedIpcBytes]));
}
