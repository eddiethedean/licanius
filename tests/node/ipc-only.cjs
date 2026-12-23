'use strict';

const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');

assert.throws(() => require.resolve('apache-arrow'), { code: 'MODULE_NOT_FOUND' });
const { loadContract, defineModel, ValidationModel } = require('licanius');
const plan = loadContract(readFileSync(join(process.argv[2], 'order.contract.json')));
const report = plan.validateIpc(readFileSync(join(process.argv[2], 'valid.arrow')));
assert.equal(report.valid, true);
assert.equal(report.rowsExamined, 1n);
assert.throws(() => plan.validateTable({}), { code: 'arrow_js_dependency' });
class Order extends ValidationModel {
  static fields = { id: { type: 'uint64', alias: 'order_id', eq: 9007199254740993n } };
}
for (const model of [Order.compile({ extra: 'ignore' }), defineModel('Order', Order.fields, { extra: 'ignore' })]) {
  assert.equal(model.validateIpc(readFileSync(join(process.argv[2], 'invalid.arrow'))).errorCount, 2n);
}
console.log('Verified installed CommonJS IPC with the optional peer absent');
