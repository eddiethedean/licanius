'use strict';

const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');

assert.throws(() => require.resolve('apache-arrow'), { code: 'MODULE_NOT_FOUND' });
const { loadContract } = require('licanius');
const plan = loadContract(readFileSync(join(process.argv[2], 'order.contract.json')));
const report = plan.validateIpc(readFileSync(join(process.argv[2], 'valid.arrow')));
assert.equal(report.valid, true);
assert.equal(report.rowsExamined, 1n);
assert.throws(() => plan.validateTable({}), { code: 'arrow_js_dependency' });
console.log('Verified installed CommonJS IPC with the optional peer absent');
