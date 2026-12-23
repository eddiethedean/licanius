// Prepared records only. BigInt construction and schema compilation occur
// before warmup for every engine. Inputs have two findings per bad row.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const minimum = 9007199254740993n;
const maxId = (1n << 64n) - 1n;
const maxCents = (1n << 63n) - 1n;

function schema(layout, { object, list, name, id, cents, positive }) {
  switch (layout) {
    case "strings": return object({ name, city: name });
    case "bigint": return object({ id, cents });
    case "nested": return object({ customer: object({ id: positive, name }) });
    case "arrays": return object({ values: list(positive) });
    case "orders": return object({
      id, customer: object({ name }), items: list(object({ sku: name, quantity: positive })),
    });
    default: throw new Error("unknown extended layout");
  }
}

async function compile(engine, layout, unicode, importPeer) {
  if (engine.startsWith("node-licanius-")) {
    const { lc } = await importPeer("licanius");
    const plan = schema(layout, {
      object: lc.object, list: item => lc.list(item).minLength(1), name: lc.string().minLength(1),
      id: lc.uint64().ge(minimum), cents: lc.int64().positive(), positive: lc.uint32().positive(),
    }).compile();
    const trusted = engine === "node-licanius-trusted";
    return { plan, trusted, issues: row => plan.validateRecord(row, { trusted }).errors };
  }
  const wellFormed = unicode ? (await import("./build/unicode.js")).wellFormed : null;
  if (engine === "ajv") {
    const { default: Ajv } = await importPeer("ajv");
    const ajv = new Ajv({ allErrors: true, ownProperties: true });
    if (unicode) ajv.addFormat("wellFormed", wellFormed);
    // JSON Schema has no BigInt scalar. Use an explicit check on the same
    // prepared values, without coercion or a lossy Number conversion.
    ajv.addKeyword({ keyword: "bigintRange", errors: false,
      compile: kind => kind === "id"
        ? v => typeof v === "bigint" && minimum <= v && v <= maxId
        : v => typeof v === "bigint" && 1n <= v && v <= maxCents });
    const validate = ajv.compile(schema(layout, {
      object: properties => ({ type: "object", properties, required: Object.keys(properties), additionalProperties: false }),
      list: items => ({ type: "array", items, minItems: 1 }),
      name: { type: "string", minLength: 1, ...(unicode && { format: "wellFormed" }) },
      id: { bigintRange: "id" }, cents: { bigintRange: "cents" },
      positive: { type: "integer", minimum: 1, maximum: 4294967295 },
    }));
    return { issues: row => validate(row) ? null : validate.errors,
      path: issue => issue.instancePath.slice(1).split("/").join(".") };
  }
  if (engine === "typia") {
    await importPeer("typia");
    const validate = (await import("./build/typia.js")).validateExtended[unicode ? layout + "Unicode" : layout];
    return { issues: row => validate(row).errors,
      path: issue => issue.path.slice("$input.".length).replace(/\[(\d+)\]/g, ".$1") };
  }
  if (engine === "zod") {
    const { z } = await importPeer("zod");
    const name = z.string().min(1);
    const model = schema(layout, {
      object: z.strictObject, list: item => z.array(item).min(1), name: unicode ? name.refine(wellFormed) : name,
      id: z.uint64().min(minimum), cents: z.int64().positive(), positive: z.uint32().positive(),
    });
    return { issues: row => model.safeParse(row).error?.issues, path: issue => issue.path.join(".") };
  }
  throw new Error("unknown engine");
}

export async function prepareExtended({ engine, layout, rows, fixture, cap, unicode }, importPeer) {
  const data = JSON.parse(readFileSync(fixture));
  assert.equal(data.length, rows);
  const shape = ["unique", "mixed", "surrogates"].includes(layout) ? "strings" : layout;
  const { plan, trusted, issues, path } = await compile(engine, shape, unicode, importPeer);
  function verifyUnicode() {
    // Probe the very same compiled validators, after the timed calls so
    // these extra input shapes do not change the warmup of the fixture.
    // Independent vectors, including a valid pair and an ambiguous OR mask.
    for (const [value, expected] of [
      ["a", 0], ["🧪", 0], ["\u8000\u5800", 0], ["x".repeat(33), 0], ["", 1],
      ["\ud800", 1], ["a\udfff", 1], ["\ud800a", 1], ["x".repeat(32) + "\ud800", 1],
    ]) {
      const examples = shape === "nested" ? [{ customer: { id: 1, name: value } }]
        : [{ name: value, city: "X" }, { name: "X", city: value }];
      for (const row of examples) assert.equal(issues(row)?.length ?? 0, expected);
    }
  }
  if (layout === "bigint" || layout === "orders") {
    const example = layout === "orders"
      ? { customer: { name: "A" }, items: [{ sku: "X", quantity: 1 }] } : { cents: maxCents };
    for (const id of [minimum - 1n, minimum, Number(minimum), maxId, maxId + 1n]) {
      assert.equal(issues({ id, ...example })?.length ?? 0, id === minimum || id === maxId ? 0 : 1);
    }
    for (const row of data) {
      row.id = BigInt(row.id);
      if (layout === "bigint") row.cents = BigInt(row.cents);
    }
  }
  const verify = unicode ? verifyUnicode : undefined;
  if (plan) {
    const options = { trusted, maxErrors: cap };
    const call = () => {
      const report = plan.validateRecords(data, options);
      assert.equal(report.rowsExamined, BigInt(rows));
      assert.equal(report.truncated, report.errorCount > cap);
      return { valid: report.valid, count: Number(report.errorCount), managed_bytes: report.managedBytes,
        details: report.errors.map(e => [Number(e.row), e.path.join("."), e.code]) };
    };
    return { call, verify };
  }
  const call = () => {
    let count = 0;
    const details = [];
    for (let i = 0; i < rows; ++i) {
      const errors = issues(data[i]);
      if (!errors) continue;
      count += errors.length;
      for (let j = 0; j < errors.length && details.length < cap; ++j) {
        const key = path(errors[j]);
        // Normalize only the known injected rule for each fixture and path.
        const code = layout === "surrogates" ? "invalid_unicode"
          : ["name", "city", "customer.name"].includes(key) ? "min_length" : "lower_bound";
        details.push([i, key, code]);
      }
    }
    return { valid: count === 0, count, details };
  };
  return { call, verify };
}
