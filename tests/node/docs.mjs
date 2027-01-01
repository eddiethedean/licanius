// Run each example as a standalone module against the installed tarball.
import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const fixtures = resolve(process.argv[2]);
const project = fileURLToPath(new URL('.', import.meta.url));
const scratch = mkdtempSync(join(project, 'examples-'));
const sources = [
  ['README.md', fixtures],
  ['tests/node/node_modules/licanius/README.md', fixtures],
  ['docs/guide/NODE.md', fixtures],
  ['docs/guide/CONTRACTS.md', join(fixtures, 'guide')],
];

try {
  // Compare bytes before trimming or splitting lines. A trailing log on stdout corrupts the file.
  const api = readFileSync('docs/NODE_API.md', 'utf8').replaceAll('\r\n', '\n');
  const csv = api.split('\n## CSV\n')[1].split('\n## ')[0].match(/^```js\n(.*?)^```/ms);
  assert(csv, 'Missing Node CSV example');
  const csvFile = join(scratch, 'filter.mjs');
  writeFileSync(csvFile, csv[1]);
  const result = spawnSync(process.execPath, [csvFile], { cwd: fixtures });
  assert.equal(result.status, 0, result.stderr?.toString());
  assert.deepEqual(result.stdout, Buffer.from('id,quantity\n1,2\n'));
  assert.equal(result.stderr.toString().trim(), '1n 1n');

  const routing = api.split('\n## CSV\n')[1].split('\n## ')[0].matchAll(/^```js\n(.*?)^```/msg);
  const routeFile = join(scratch, 'route.mjs');
  writeFileSync(routeFile, [...routing][1][1]);
  const routed = spawnSync(process.execPath, [routeFile], { cwd: fixtures });
  assert.equal(routed.status, 0, routed.stderr?.toString());
  assert.equal(routed.stdout.toString().trim(), '1n\n1n 1n');
  assert.match(routed.stderr.toString(), /^1n 16n 20n /);
  const gzip = readFileSync('docs/guide/CSV_RECORDS.md', 'utf8').replaceAll('\r\n', '\n')
    .split('\n## Read gzip input\n')[1].match(/^```js\n(.*?)^```/ms);
  const gzipFile = join(scratch, 'gzip.mjs');
  writeFileSync(gzipFile, gzip[1]);
  assert.equal(execFileSync(process.execPath, [gzipFile], { cwd: fixtures, encoding: 'utf8' }).trim(), '1n');

  const examples = [];
  const typescript = [];
  for (const [path, cwd] of sources) {
    const page = readFileSync(path, 'utf8').replaceAll('\r\n', '\n');
    const blocks = [...page.matchAll(/^```(js|ts)\n(.*?)^```/gms)];
    assert(blocks.length, 'Missing examples in ' + path);
    for (const [index, [, language, code]] of blocks.entries()) {
      const stem = join(scratch, 'example-' + examples.length);
      writeFileSync(stem + '.m' + language, code);
      if (language === 'ts') typescript.push(stem + '.mts');
      const expected = [...code.matchAll(/^\s*console\.log\(.*\);\s*\/\/ (.+)$/gm)].map(match => match[1]);
      const name = path + ' example ' + (index + 1);
      const printsReport = code.includes('console.log(report.status, report.errorCount, report.errors)');
      examples.push({ file: stem + '.mjs', cwd, expected, name, printsReport });
    }
  }
  assert(typescript.length);
  execFileSync(process.execPath, [
    join(project, 'node_modules/typescript/bin/tsc'), '--strict', '--target', 'ES2022',
    '--module', 'NodeNext', ...typescript,
  ], { stdio: 'inherit' });
  for (const { file, cwd, expected, name, printsReport } of examples) {
    const output = execFileSync(process.execPath, [file], { cwd, encoding: 'utf8' }).trim();
    if (printsReport) {
      // The portable contract example prints a report whose object formatting varies by Node.
      assert.match(output, /^invalid 3n \[/, name);
      assert.match(output, /code: 'not_equal'/, name);
      assert.match(output, /path: \[ 'order_id' \]/, name);
    } else {
      assert.deepEqual(output ? output.split(/\r?\n/) : [], expected, name);
    }
  }
  console.log('Verified %d installed documentation examples', examples.length + 3);
} finally {
  rmSync(scratch, { recursive: true, force: true });
}
