'use strict';

const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');

assert.throws(() => require.resolve('apache-arrow'), { code: 'MODULE_NOT_FOUND' });
const symbols = Reflect.ownKeys(Symbol);
const api = require('licanius');
assert.deepEqual(Reflect.ownKeys(Symbol), symbols);
assert.deepEqual(Object.keys(api).sort(), ['LicaniusError', 'lc', 'loadContract']);
const { lc, loadContract } = api;
const plan = loadContract(readFileSync(join(process.argv[2], 'order.contract.json')));
const report = plan.validateIpc(readFileSync(join(process.argv[2], 'valid.arrow')));
assert.equal(report.valid, true);
assert.equal(report.rowsExamined, 1n);
assert.throws(() => plan.validateTable({}), { code: 'arrow_js_dependency' });
const { plan: compiled } = require('./compiled/builders.cjs');
const Id = lc.uint64().eq(9007199254740993n);
const Order = lc.object({ id: Id.alias('order_id') });
for (const model of [compiled, Order.compile({ extra: 'ignore' })]) {
  assert.equal(model.validateIpc(readFileSync(join(process.argv[2], 'invalid.arrow'))).errorCount, 2n);
}
console.log('Verified installed CommonJS IPC with the optional peer absent');
