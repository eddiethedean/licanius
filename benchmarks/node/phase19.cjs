'use strict';
const { join } = require('node:path');
const { createRequire } = require('node:module');
const { readFileSync } = require('node:fs');
const { loadContract } = createRequire(join(process.cwd(), 'package.json'))('licanius');
const [dir, rows] = process.argv.slice(2);
const plan = loadContract(readFileSync(join(dir, 'plan.json')));
const input = readFileSync(join(dir, 'input.arrow'));
const options = { maxErrors: 100, memoryBudgetBytes: 64 << 20, maxLogicalVisits: 2 * Number(rows) };
for (let i = 0; i < 7; ++i) {
  const start = process.hrtime.bigint();
  const report = plan.validateIpc(input, options);
  const elapsed = Number(process.hrtime.bigint() - start);
  const actual = [report.status, report.stage, Number(report.rowsExamined), Number(report.errorCount),
    report.truncated, report.errors.map(e => [Number(e.row), e.path, e.code])];
  console.log(JSON.stringify([elapsed, actual, report.managedBytes, report.copiedIpcBytes]));
}
