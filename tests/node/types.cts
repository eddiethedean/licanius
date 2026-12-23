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
