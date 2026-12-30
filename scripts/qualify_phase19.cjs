'use strict';
const assert = require('node:assert/strict');
const { createRequire } = require('node:module');
const { join } = require('node:path');
const { createInterface } = require('node:readline');
const { loadContract } = createRequire(join(process.cwd(), 'package.json'))('licanius');

async function replay() {
  let count = 0;
  for await (const line of createInterface({ input: process.stdin })) {
    const { name, contract, ipc, rows, expected, total, visits, summary, caps, budget } = JSON.parse(line);
    const model = loadContract(Buffer.from(contract));
    assert.equal(Buffer.from(model.exportContract()).toString(), contract, name);
    const bytes = Buffer.from(ipc, 'base64');
    const schema = model.checkSchemaIpc(bytes);
    assert.deepEqual([schema.status, schema.stage, schema.rowsExamined], ['valid', 'metadata', 0n], name);
    for (const maxErrors of caps) {
      for (const summarize of visits === 0 ? [true, false] : [true]) {
        const options = { maxErrors, summarize };
        if (visits === 0) options.maxLogicalVisits = 0;
        const r = model.validateIpc(bytes, options);
        assert.deepEqual([r.status, r.stage, r.rowsExamined, r.errorCount, r.truncated],
          [total ? 'invalid' : 'valid', 'data', BigInt(rows), BigInt(total), maxErrors < total], name);
        assert.deepEqual(r.errors.map(e => [Number(e.row), e.path, e.code]), expected.slice(0, maxErrors), name);
        if (name === 'groups') {
          assert.deepEqual(r.errors.map(e => e.ruleId), [null, 'orders', null, 'orders'].slice(0, maxErrors));
        }
        if (budget && maxErrors === 1 && summarize) {
          for (const memoryBudgetBytes of [0, r.managedBytes - 1]) {
            assert.throws(() => model.validateIpc(bytes, { ...options, memoryBudgetBytes }),
              { code: 'memory_budget' }, name);
          }
          const retry = model.validateIpc(bytes, { ...options, memoryBudgetBytes: r.managedBytes });
          assert.equal(retry.errorCount, r.errorCount, name);
        }
        if (summarize) {
          const counts = {};
          for (const { code, count } of r.failureSummary) counts[code] = (counts[code] || 0) + Number(count);
          assert.deepEqual(counts, summary, name);
        }
        if (total) assert.throws(() => r.raiseForErrors(), { code: 'validation' }, name);
        else r.raiseForErrors();
      }
    }
    assert.equal(bytes.toString('base64'), ipc, name);
    ++count;
  }
  console.log('Node cases', count);
}
replay().catch(error => { console.error(error); process.exitCode = 1; });
