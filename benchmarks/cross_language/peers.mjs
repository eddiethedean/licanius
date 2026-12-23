import { existsSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { createInterface } from "node:readline/promises";
import { fileURLToPath } from "node:url";

const fields = ["id", "score", "active"];
const codes = ["lower_bound", "lower_bound", "upper_bound"];
const packageVersions = {};
const compareDetails = ([leftRow, leftField], [rightRow, rightField]) =>
  leftRow - rightRow || leftField - rightField;

function recordPackageVersion(name, entry) {
  let directory = dirname(entry);
  while (true) {
    const path = join(directory, "package.json");
    if (existsSync(path)) {
      const manifest = JSON.parse(readFileSync(path, "utf8"));
      if (manifest.name === name && typeof manifest.version === "string") {
        packageVersions[name] = manifest.version;
        return;
      }
    }
    const parent = dirname(directory);
    if (parent === directory) throw new Error(`no installed package version for ${name} at ${entry}`);
    directory = parent;
  }
}

async function importPeer(name) {
  recordPackageVersion(name, fileURLToPath(import.meta.resolve(name)));
  return import(name);
}

async function prepareRows({ engine, fixture, cap, rows: expectedRows, parseJson = false }) {
  const input = readFileSync(fixture);
  const prepared = parseJson ? null : JSON.parse(input);
  if (prepared !== null && prepared.length !== expectedRows) throw new Error("unexpected fixture length");
  let getIssues;
  let fieldName;
  if (engine === "ajv") {
    const { default: Ajv } = await importPeer("ajv");
    const validate = new Ajv({ allErrors: true, ownProperties: true }).compile({
      type: "object",
      required: fields,
      additionalProperties: false,
      properties: {
        id: { type: "integer", minimum: 1, maximum: 4294967295 },
        score: { type: "number", minimum: 0, maximum: 100 },
        active: { type: "boolean" },
      },
    });
    getIssues = record => validate(record) ? null : validate.errors;
    fieldName = issue => issue.instancePath.slice(1);
  } else if (engine === "typia") {
    const requireFromGeneratedValidator = createRequire(new URL("./build/typia.js", import.meta.url));
    recordPackageVersion("typia", requireFromGeneratedValidator.resolve("typia"));
    const { validateRecord } = await import("./build/typia.js");
    getIssues = record => {
      const result = validateRecord(record);
      return result.success ? null : result.errors;
    };
    fieldName = issue => issue.path.slice("$input.".length);
  } else if (engine === "zod") {
    const { z } = await importPeer("zod");
    const schema = z.strictObject({
      id: z.uint32().min(1), score: z.number().min(0).max(100), active: z.boolean(),
    });
    getIssues = record => {
      const result = schema.safeParse(record);
      return result.success ? null : result.error.issues;
    };
    fieldName = issue => issue.path[0];
  } else {
    throw new Error(`unknown record engine ${engine}`);
  }

  return () => {
    const records = prepared ?? JSON.parse(input);
    if (records.length !== expectedRows) throw new Error("unexpected fixture length");
    let count = 0;
    const details = [];
    for (let row = 0; row < records.length; row++) {
      const record = records[row];
      const issues = getIssues(record);
      if (!issues) continue;
      count += issues.length;
      if (details.length < cap) {
        const rowDetails = issues.map(issue => {
          const name = fieldName(issue);
          if (name === "id") return [row, 0, "lower_bound"];
          if (name === "score") return [row, 1, record.score > 100 ? "upper_bound" : "lower_bound"];
          throw new Error(`unexpected issue from ${engine}: ${JSON.stringify(issue)}`);
        });
        details.push(...rowDetails.sort(compareDetails).slice(0, cap - details.length));
      }
    }
    return { count, valid: count === 0, details };
  };
}

async function prepareNodeRecords({ engine, fixture, rows, cap, parseJson }) {
  const { lc } = await importPeer("licanius");
  const plan = lc.object({
    id: lc.uint32().ge(1),
    score: lc.float64().between(0, 100),
    active: lc.boolean(),
  }).compile();
  const input = readFileSync(fixture);
  const prepared = parseJson ? null : JSON.parse(input);
  const trusted = engine === "node-licanius-trusted";
  if (trusted && parseJson) throw new Error("Trusted access is only for prepared records");
  const options = trusted ? { maxErrors: cap, trusted: true } : { maxErrors: cap };
  return () => {
    const report = parseJson ? plan.validateJson(input, options) : plan.validateRecords(prepared, options);
    if (report.rowsExamined !== BigInt(rows) || report.truncated !== (report.errorCount > cap)) {
      throw new Error("inconsistent Licanius report");
    }
    return {
      valid: report.valid, count: Number(report.errorCount),
      details: report.errors.map(({ row, fieldIndex, code }) => [Number(row), fieldIndex, code]),
      managed_bytes: report.managedBytes,
    };
  };
}

async function prepareArrowJS({ layout, fixture, cap, rows, minimum }) {
  const { tableFromIPC } = await importPeer("apache-arrow");
  const table = tableFromIPC(readFileSync(fixture));
  const wide = layout === "arrow-u64";
  const idMinimum = wide ? BigInt(minimum) : Number(minimum);
  const expectedTypes = [wide ? "Uint64" : "Uint32", "Float64", "Bool"];
  if (table.numRows !== rows) throw new Error("unexpected Arrow table length");

  return () => {
    const schema = table.schema.fields;
    if (schema.length !== fields.length || schema.some((field, i) =>
      field.name !== fields[i] || field.type.toString() !== expectedTypes[i])) {
      throw new Error("unsupported Arrow schema");
    }
    let count = 0;
    let offset = 0;
    const details = [];
    for (const batch of table.batches) {
      const columns = fields.map(name => batch.getChild(name).data[0]);
      if (batch.numRows === 0) continue;
      if (columns.some(column => column.nullCount !== 0 || column.offset !== 0 || column.length !== batch.numRows)) {
        throw new Error("the typed-array baseline requires unsliced batches with no nulls");
      }
      const [ids, scores] = columns.map(column => column.values);
      for (let index = 0; index < batch.numRows; index++) {
        if (ids[index] < idMinimum) {
          count++;
          if (details.length < cap) details.push([offset + index, 0, "lower_bound"]);
        }
        const score = scores[index];
        if (!(score >= 0 && score <= 100)) {
          count++;
          if (details.length < cap) details.push([offset + index, 1, score > 100 ? "upper_bound" : "lower_bound"]);
        }
      }
      offset += batch.numRows;
    }
    return { count, valid: count === 0, details };
  };
}

async function preparePolars({ engine, layout, fixture, cap, rows, minimum }) {
  const { default: pl } = await importPeer("nodejs-polars");
  const frame = pl.readIPCStream(readFileSync(fixture));
  if (frame.height !== rows) throw new Error("unexpected Polars height");
  const table = frame.lazy();
  if (engine === "frictionless") {
    const { inspectTable } = await importPeer("@frictionless-ts/table");
    const schema = {
      fields: [
        { name: "id", type: "integer", constraints: { required: true, minimum: 1 } },
        { name: "score", type: "number", constraints: { required: true, minimum: 0, maximum: 100 } },
        { name: "active", type: "boolean", constraints: { required: true } },
      ],
    };
    return async () => {
      const errors = await inspectTable(table, { schema, maxErrors: cap });
      const details = errors.map(error => {
        const field = fields.indexOf(error.fieldName);
        if (field < 0 || !["cell/minimum", "cell/maximum"].includes(error.type)) {
          throw new Error(`unexpected Frictionless finding: ${JSON.stringify(error)}`);
        }
        return [error.rowNumber - 1, field, error.type === "cell/minimum" ? "lower_bound" : "upper_bound"];
      });
      return { count: null, valid: errors.length === 0, details: details.sort(compareDetails) };
    };
  }

  const type = layout === "arrow-u64" ? pl.UInt64 : pl.UInt32;
  const idMinimum = pl.lit(BigInt(minimum)).cast(type);
  const checks = [pl.col("id").lt(idMinimum), pl.col("score").lt(0), pl.col("score").gt(100)];
  const countQuery = table.select(checks.map((check, index) => check.sum().alias(`fail_${index}`)));
  const sampleQueries = cap === 0 ? [] : checks.map(check =>
    table.withRowCount().filter(check).select("row_nr").head(cap));
  return () => {
    const counts = countQuery.collectSync().toRecords()[0];
    const totals = checks.map((_, index) => Number(counts[`fail_${index}`]));
    const count = totals.reduce((total, value) => total + value, 0);
    const details = [];
    for (const [index, query] of sampleQueries.entries()) {
      if (totals[index] === 0) continue;
      const field = index === 0 ? 0 : 1;
      for (const { row_nr: row } of query.collectSync().toRecords()) {
        details.push([row, field, codes[index]]);
      }
    }
    return { count, valid: count === 0, details: details.sort(compareDetails).slice(0, cap) };
  };
}

async function prepareDuckDB({ fixture, cap, rows, minimum }) {
  const require = createRequire(import.meta.url);
  recordPackageVersion("@duckdb/duckdb-wasm", require.resolve("@duckdb/duckdb-wasm/blocking"));
  const duckdb = require("@duckdb/duckdb-wasm/blocking");
  const db = await duckdb.createDuckDB({
    mvp: { mainModule: require.resolve("@duckdb/duckdb-wasm/dist/duckdb-mvp.wasm") },
    eh: { mainModule: require.resolve("@duckdb/duckdb-wasm/dist/duckdb-eh.wasm") },
  }, new duckdb.VoidLogger(), duckdb.NODE_RUNTIME);
  await db.instantiate();
  const conn = db.connect();
  conn.query("SET threads=1");
  conn.insertArrowFromIPCStream(readFileSync(fixture), { name: "source" });
  conn.query("CREATE TABLE records AS SELECT row_number() OVER () - 1 AS ordinal, * FROM source");
  conn.query("DROP TABLE source");
  if (Number(conn.query("SELECT count(*) AS n FROM records").get(0).n) !== rows) {
    throw new Error("unexpected DuckDB table length");
  }
  const idFailure = `id < ${BigInt(minimum)}::UBIGINT`;
  const lowerScore = "score < 0";
  const upperScore = "score > 100";
  const countStmt = conn.prepare(`
    SELECT count_if(${idFailure}) + count_if(${lowerScore}) + count_if(${upperScore}) AS n
    FROM records
  `);
  const detailStmt = cap === 0 ? null : conn.prepare(`
    SELECT ordinal, 0 AS field, 0 AS rule FROM records WHERE ${idFailure}
    UNION ALL
    SELECT ordinal, 1 AS field, 1 AS rule FROM records WHERE ${lowerScore}
    UNION ALL
    SELECT ordinal, 1 AS field, 2 AS rule FROM records WHERE ${upperScore}
    ORDER BY ordinal, field LIMIT ${cap}
  `);
  return () => {
    const count = Number(countStmt.query().get(0).n);
    const details = count && detailStmt ? Array.from(detailStmt.query(), finding =>
      [Number(finding.ordinal), finding.field, codes[finding.rule]]) : [];
    return { count, valid: count === 0, details };
  };
}

async function preparePrototype({ engine, layout, fixture, cap, minimum, prototypeAddon }) {
  const requireFromPrototype = createRequire(new URL("./node_prototype/prototype.mjs", import.meta.url));
  recordPackageVersion("apache-arrow", requireFromPrototype.resolve("apache-arrow"));
  const { loadPrototype } = await import("./node_prototype/prototype.mjs");
  const validator = loadPrototype(prototypeAddon).compile([
    { name: "id", kind: layout === "arrow-u64" ? "uint64" : "uint32", minimum },
    { name: "score", kind: "float64", minimum: "0", maximum: "100" },
    { name: "active", kind: "bool" },
  ]);
  const options = { maxErrors: cap };
  const input = readFileSync(fixture);
  if (engine === "node-licanius-prepared") {
    const prepared = validator.prepareIpc(input);
    return () => validator.validatePrepared(prepared, options);
  }
  if (engine === "node-licanius-ipc") return () => validator.validateIpc(input, options);
  const { tableFromIPC } = await importPeer("apache-arrow");
  const table = tableFromIPC(input);
  return () => validator.validateTable(table, options);
}

function verifyPrototypeReport(report, settings) {
  if (report.rowsExamined !== settings.rows || report.truncated !== (report.errorCount > settings.cap)) {
    throw new Error("inconsistent Node Licanius report");
  }
  return {
    valid: report.valid,
    count: report.errorCount,
    details: report.errors.map(error => [error.row, error.fieldIndex, error.code]),
    managed_bytes: report.managedBytes,
    effective_workers: report.effectiveWorkers,
    simd_backends: report.simdBackends,
    ipc_bytes_copied: report.ipcBytesCopied ?? 0,
    ipc_bytes_encoded: report.ipcBytesEncoded ?? 0,
  };
}

async function main(settings) {
  const isPrototype = Boolean(settings.prototypeAddon);
  const setupStart = process.hrtime.bigint();
  let call, verify;
  if (settings.extended) {
    ({ call, verify } = await (await import("./extended.mjs")).prepareExtended(settings, importPeer));
  } else if (settings.engine === "node-licanius-rows" || settings.engine === "node-licanius-trusted") {
    call = await prepareNodeRecords(settings);
  } else if (isPrototype) call = await preparePrototype(settings);
  else if (settings.layout === "rows") call = await prepareRows(settings);
  else if (settings.engine === "arrow-js") call = await prepareArrowJS(settings);
  else if (settings.engine === "duckdb-wasm") call = await prepareDuckDB(settings);
  else call = await preparePolars(settings);

  const callAsync = settings.engine === "frictionless";
  const setup = Number(process.hrtime.bigint() - setupStart);
  const warmups = [];
  for (let index = 0; index < settings.warmups; index++) {
    const start = process.hrtime.bigint();
    if (callAsync) await call();
    else call();
    warmups.push(Number(process.hrtime.bigint() - start));
  }
  const input = createInterface({ input: process.stdin });
  const started = input[Symbol.asyncIterator]().next();
  console.log(JSON.stringify({ phase: "ready", node_package_versions: packageVersions }));
  if ((await started).value !== "START") throw new Error("missing start signal");
  input.close();
  process.stdin.pause();

  const timings = [];
  const outputs = [];
  for (let index = 0; index < settings.repetitions; index++) {
    const start = process.hrtime.bigint();
    const result = callAsync ? await call() : call();
    timings.push(Number(process.hrtime.bigint() - start));
    outputs.push(isPrototype ? verifyPrototypeReport(result, settings) : result);
  }
  verify?.();
  console.log(JSON.stringify({ phase: "result", setup_ns: setup, warmups_ns: warmups, timings_ns: timings, outputs }));
}

await main(JSON.parse(process.argv[2]));
