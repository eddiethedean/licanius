'use strict';

// Use the same exported model, fixture manifest and expected digests as Python.
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { createReadStream, readFileSync } = require('node:fs');
const { join } = require('node:path');
const { loadContract } = require('licanius');

async function hash(source) {
  const h = createHash('sha256');
  for await (const chunk of source) h.update(chunk);
  return h.digest('hex');
}

async function verify(directory) {
  const plan = loadContract(readFileSync(join(directory, 'order.json')));
  const opts = { coerce: true, summarize: true, maxRows: 5_000_000 };
  const sizes = {};
  for (const fixture of JSON.parse(readFileSync(join(directory, 'manifest.json')))) {
    const input = { path: join(directory, fixture.name) };
    assert.equal(await hash(createReadStream(input.path)), fixture.digest);
    const report = await plan.validateCsv(input, opts);
    const normalized = await plan.normalizeCsv(input, { ...opts, maxOutputBytes: 2 ** 30 });
    assert.equal(normalized.output, null);
    const stream = plan.openValidCsv(input, opts);
    assert.equal(await hash(stream), fixture.accepted);
    assert.equal(stream.rowsSkipped, BigInt(fixture.skipped));
    for (const [op, result] of Object.entries({ validate: report, normalize: normalized.report, filter: stream.report })) {
      assert.equal(result.rowsExamined, BigInt(fixture.count));
      assert.equal(result.errorCount, BigInt(fixture.skipped));
      assert.deepEqual(result.errors, report.errors);
      assert.deepEqual(result.failureSummary, report.failureSummary);
      assert.ok(result.errors.every(e => e.field === 'quantity' && e.code === 'invalid_token'));
      sizes[op] ??= result.managedBytes;
      assert.equal(sizes[op], result.managedBytes);
    }
    console.log(fixture.name, sizes);
  }
}

verify(process.argv[2]).catch(error => { console.error(error); process.exitCode = 1; });
