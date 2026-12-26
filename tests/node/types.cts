import licanius = require('licanius');

const model: licanius.CompiledContract = licanius.loadContract(new Uint8Array());
const report: licanius.ValidationReport = model.validateIpc(new Uint8Array(), { maxErrors: 0 });
void report;
// @ts-expect-error validation takes a byte view
model.validateIpc('records.arrow');

const { lc } = licanius;
const Reading = lc.object({
  at: lc.int64(), active: lc.boolean(), data: lc.binary(),
  values: lc.list(lc.float64().nullable()),
});
const reading: licanius.lc.Infer<typeof Reading> = {
  at: 1n, active: true, data: new Uint8Array(), values: [1.25, null],
};
const compiled: licanius.CompiledContract = Reading.compile();
// @ts-expect-error Inferred scalars keep bigint.
const small: licanius.lc.Infer<typeof Reading> = { ...reading, at: 3 };
void [reading, compiled, small];

const sources = lc.object({ id: lc.uint64(), label: lc.string() });
sources.validateRecord({ id: 1n, label: 'example' });
sources.validateRecords([{ id: 1n, label: 'example' }] as const, { maxRows: 1 });
sources.compile().validateJson(new TextEncoder().encode('[{"id":1,"label":"example"}]'), { maxJsonBytes: 1024 });
sources.validateJson('[]');
// @ts-expect-error JSON accepts only text and byte views.
sources.validateJson([{ id: 1n }]);
// @ts-expect-error Records options do not accept an IPC transport limit.
sources.validateRecords([], { maxIpcBytes: 1 });

const direct: licanius.RecordValidationOptions = { trusted: true, maxErrors: 2 };
sources.validateRecords([], direct);
compiled.validateRecord(reading, { trusted: false });
compiled.validateRecords([], { trusted: true });
// @ts-expect-error Trusted reads require a boolean.
sources.validateRecords([], { trusted: 'true' });
// @ts-expect-error Trusted reads apply to JavaScript records only.
compiled.validateJson('[]', { trusted: true });

const orderEntries = lc.objectEntries([['order_id', lc.uint64().ge(1n).alias('orderId')]]);
const orderPlan = orderEntries.compile();
const order: licanius.lc.Infer<typeof orderPlan> = { order_id: 1n };
// @ts-expect-error required field
const absent: licanius.lc.Infer<typeof orderEntries> = {};
// @ts-expect-error Number bound
lc.uint64().ge(1);
// @ts-expect-error Number input
const rounded: licanius.lc.Infer<typeof orderPlan> = { order_id: 1 };
const aliasOutput: { orderId: bigint } | null = orderPlan.normalizeRecord({}, { names: 'alias' }).output;
const declaredOutput: typeof order | null = orderEntries.normalizeRecord({}).output;
void [absent, rounded, aliasOutput, declaredOutput];

const embeddedAliases = lc.object({ o: lc.object({ k: lc.int32().alias('K') }).jsonFormat() });
const embeddedResult = embeddedAliases.normalizeRecord({ o: '{"K":1}' }, { names: 'alias' });
if (embeddedResult.output) {
  const value: number = embeddedResult.output.o.K;
  void value;
  // @ts-expect-error alias output omits the declared key
  embeddedResult.output.o.k;
}
