'use strict';

// Use the same exported model, fixture manifest and expected digests as Python.
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { createReadStream, readFileSync, statSync } = require('node:fs');
const { join } = require('node:path');
const { lc, loadContract } = require('licanius');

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
    const typed = plan.openValidCsvRows(input, opts);
    let delivered = 0;
    for await (const row of typed) {
      delivered++;
      if (fixture.name.startsWith('scale-')) {
        assert.equal(row.quantity, 1);
        assert.equal(row.order_id, 1n);
      }
    }
    assert.equal(delivered, fixture.count - fixture.skipped);
    assert.equal(typed.rowsSkipped, BigInt(fixture.skipped));
    assert.equal(typed.blankRowsSkipped, 0n);
    const invalid = plan.openInvalidCsv(input, opts);
    assert.equal(await hash(invalid), fixture.rejected);
    const failures = plan.openInvalidCsvRows(input, { ...opts, includeRaw: true });
    const rejects = createHash('sha256').update('quantity,order_id,price,paid,memo,comment\r\n');
    for await (const event of failures) {
      assert.equal(event.errorCount, 1n);
      assert.equal(event.errors[0].row, event.rowIndex);
      rejects.update(event.rawBytes);
    }
    assert.equal(rejects.digest('hex'), fixture.rejected);
    const events = plan.openCsvEvents(input, opts);
    let seen = 0;
    for await (const event of events) {
      assert.equal(event.rowIndex, BigInt(seen));
      if (seen % 4096 === 0) assert.equal(events.progress.rowsExamined, BigInt(seen + 1));
      seen++;
    }
    assert.equal(events.rowsRejected, BigInt(fixture.skipped));
    assert.equal(events.rowsAccepted, BigInt(delivered));
    assert.equal(events.progress.bytesProcessed, BigInt(statSync(input.path).size));
    const batches = plan.openValidCsvBatches(input, { ...opts, batchRows: 512 });
    let batched = 0;
    for await (const batch of batches) batched += batch.length;
    assert.equal(batched, delivered);
    let strings = 0;
    for await (const row of lc.csv.openRows(input, { header: true })) strings++;
    assert.equal(strings, fixture.count);
    for (const [op, result] of Object.entries({ validate: report, normalize: normalized.report,
      filter: stream.report, filter_rows: typed.report, invalid_csv: invalid.report,
      invalid_rows: failures.report, events: events.report, batches: batches.report })) {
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
