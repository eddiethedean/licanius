// Run from a clean project with the candidate tarball and pinned Arrow peer installed.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { arch, cpus, platform, release, tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { isMainThread, parentPort, Worker } from 'node:worker_threads';

import * as arrow from 'apache-arrow';
import { loadContract } from 'licanius';

const filename = fileURLToPath(import.meta.url);
const argv = process.argv.slice(2);
const elapsed = start => Number(process.hrtime.bigint() - start) / 1e6;

if (!isMainThread) {
  const baseline = process.memoryUsage.rss();
  let peak = baseline;
  const sample = setInterval(() => { peak = Math.max(peak, process.memoryUsage.rss()); }, 4);
  parentPort.once('message', () => {
    clearInterval(sample);
    parentPort.postMessage({ baseline, peak: Math.max(peak, process.memoryUsage.rss()), intervalMs: 4 });
  });
  parentPort.postMessage('ready');
} else if (argv[0] === '--control-input') {
  const [, fixtureDirectory, path] = argv;
  const schema = arrow.tableFromIPC(readFileSync(join(fixtureDirectory, 'valid.arrow'))).schema;
  writeFileSync(path, arrow.tableToIPC(orders(schema, 1_000_000, 'sparse'), 'stream'));
} else if (argv[0] === '--sample') {
  const [, fixtureDirectory, route, density, rowsText, capText, workload = 'orders'] = argv;
  const rows = Number(rowsText);
  const cap = Number(capText);
  const schema = arrow.tableFromIPC(readFileSync(join(fixtureDirectory, 'valid.arrow'))).schema;
  const fixture = readFileSync(join(fixtureDirectory, 'order.contract.json'));
  const { table, artifact } = workload === 'orders'
    ? { table: orders(schema, rows, density), artifact: fixture }
    : scalar(workload, fixture, rows);
  const input = route === 'ipc' ? arrow.tableToIPC(table, 'stream') : table;
  let start = process.hrtime.bigint();
  const contract = loadContract(artifact);
  const loadMs = elapsed(start);
  const invoke = route === 'ipc'
    ? () => contract.validateIpc(input, { maxErrors: cap })
    : () => contract.validateTable(input, { maxErrors: cap });
  const sampler = new Worker(new URL(import.meta.url));
  await message(sampler);
  let transport;
  const timingsMs = [];
  for (let i = 0; i < 4; i++) {
    start = process.hrtime.bigint();
    const report = invoke();
    timingsMs.push(elapsed(start));
    verify(report, rows, density, cap, workload);
    const { managedBytes, copiedIpcBytes, encodedIpcBytes, alignmentCopyUpperBoundBytes,
      decoderPeakUpperBoundBytes } = report;
    transport = { managedBytes, copiedIpcBytes, encodedIpcBytes, alignmentCopyUpperBoundBytes,
      decoderPeakUpperBoundBytes };
  }
  const sampled = message(sampler);
  sampler.postMessage('stop');
  const rss = await sampled;
  await sampler.terminate();
  const inputBytes = route === 'ipc' ? input.byteLength
    : table.batches.reduce((bytes, batch) => bytes + batch.data.byteLength, 0);
  console.log(JSON.stringify({ workload, route, density, rows, cap, batchSize: 25_000, loadMs, timingsMs, inputBytes, transport, rss }));
} else {
  const [fixtures, manifestPath, python] = argv;
  const artifact = JSON.parse(readFileSync(manifestPath, 'utf8'));
  const samples = [];
  function child(command, args) {
    const result = spawnSync(command, args, { encoding: 'utf8' });
    if (result.status !== 0) throw new Error(result.stderr || `benchmark exited with ${result.status ?? result.signal}`);
    return result.stdout;
  }
  function collect(workload, route, rows, density, cap) {
    for (let repetition = 0; repetition < 3; repetition++) {
      const result = child(process.execPath, [filename, '--sample', fixtures, route, density,
        String(rows), String(cap), workload]);
      samples.push({ repetition, ...JSON.parse(result) });
    }
  }
  for (const rows of [100_000, 1_000_000, 5_000_000]) {
    for (const density of ['valid', 'sparse', 'dense']) {
      for (const route of ['ipc', 'table']) {
        for (const cap of density === 'dense' ? [0, 100] : [100]) {
          collect('orders', route, rows, density, cap);
        }
      }
    }
  }
  for (const route of ['ipc', 'table']) collect('uint64', route, 100_000, 'sparse', 100);
  collect('timestamp', 'ipc', 100_000, 'sparse', 100);
  const pythonControl = [];
  if (python) {
    const temp = mkdtempSync(join(tmpdir(), 'licanius-node-control-'));
    try {
      const file = join(temp, 'orders.arrow');
      child(process.execPath, [filename, '--control-input', fixtures, file]);
      for (let repetition = 0; repetition < 3; repetition++) {
        const control = fileURLToPath(new URL('./python_control.py', import.meta.url));
        const result = child(python, ['-I', control, file, join(fixtures, 'order.contract.json')]);
        pythonControl.push({ repetition, ...JSON.parse(result) });
      }
    } finally {
      rmSync(temp, { recursive: true });
    }
  }
  const sha = path => createHash('sha256').update(readFileSync(path)).digest('hex');
  console.log(JSON.stringify({ artifact, node: process.version, producer: 'apache-arrow@21.2.0',
    benchmarkSha256: sha(filename), contractSha256: sha(join(fixtures, 'order.contract.json')),
    host: { platform: platform(), arch: arch(), release: release(), cpu: cpus()[0]?.model }, samples, pythonControl }, null, 2));
}

function message(worker) {
  return new Promise((resolve, reject) => {
    worker.once('message', resolve);
    worker.once('error', reject);
  });
}

function orders(schema, rows, density) {
  const cols = schema.fields.map(field => field.type);
  const itemType = cols[2].children[0].type;
  const batches = [];
  for (let start = 0; start < rows; start += 25_000) {
    const length = Math.min(25_000, rows - start);
    const quantities = new BigInt64Array(length * 4).fill(1n);
    if (density !== 'valid') {
      for (let index = 0; index < length; index++) {
        if (density === 'dense' || ((start + index + 1) % 4096 === 0)) {
          quantities[4 * index] = 0n;
        }
      }
    }
    const fields = [
      arrow.makeData({ type: cols[0], data: new BigUint64Array(length).fill(9007199254740993n), length, nullCount: 0 }),
      arrow.makeData({ type: cols[1], data: new Uint8Array(0), valueOffsets: new Int32Array(length + 1),
        nullBitmap: new Uint8Array(Math.ceil(length / 8)), length, nullCount: length }),
      arrow.makeData({
        type: cols[2], length, nullCount: 0,
        valueOffsets: Int32Array.from({ length: length + 1 }, (_, index) => index * 4),
        child: arrow.makeData({
          type: itemType, length: length * 4, nullCount: 0,
          children: [arrow.makeData({ type: itemType.children[0].type, data: quantities, length: length * 4, nullCount: 0 })],
        }),
      }),
    ];
    batches.push(new arrow.RecordBatch(schema, arrow.makeData({ type: new arrow.Struct(schema.fields),
      length, children: fields, nullCount: 0 })));
  }
  return new arrow.Table(schema, batches);
}

function scalar(workload, fixture, rows) {
  const order = JSON.parse(fixture);
  const field = order.root.fields[0];
  const timestamp = workload === 'timestamp';
  const type = timestamp ? new arrow.TimestampNanosecond('UTC') : new arrow.Uint64();
  const values = timestamp ? new BigInt64Array(rows).fill(-1n)
    : new BigUint64Array(rows).fill(9007199254740993n);
  for (let row = 4095; row < rows; row += 4096) values[row] = timestamp ? 0n : 9007199254740994n;
  if (timestamp) {
    field.type = { kind: 'timestamp', unit: 'ns', timezone: 'UTC' };
    field.rules = [{ kind: 'eq', value: { kind: 'ticks', value: { kind: 'i64', value: '-1' } } }];
  }
  order.root.fields = [field];
  const chunks = [];
  for (let start = 0; start < rows; start += 25_000) {
    const data = values.subarray(start, start + 25_000);
    chunks.push(arrow.makeData({ type, data, length: data.length }));
  }
  const table = new arrow.Table({ order_id: arrow.makeVector(chunks) });
  return { table, artifact: Buffer.from(JSON.stringify(order)) };
}

function verify(report, rows, density, cap, workload) {
  const count = density === 'valid' ? 0 : density === 'dense' ? rows : Math.floor(rows / 4096);
  assert.equal(report.rowsExamined, BigInt(rows));
  assert.equal(report.errorCount, BigInt(count));
  assert.equal(report.errors.length, Math.min(count, cap));
  for (let index = 0; index < report.errors.length; index++) {
    const issue = report.errors[index];
    assert.equal(issue.row, BigInt(density === 'dense' ? index : 4096 * (index + 1) - 1));
    assert.deepEqual(issue.path, workload === 'orders' ? ['items', 0, 'quantity'] : ['order_id']);
    assert.equal(issue.code, workload === 'orders' ? 'lower_bound' : 'not_equal');
  }
}
