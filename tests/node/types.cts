import licanius = require('licanius');

const model: licanius.CompiledContract = licanius.loadContract(new Uint8Array());
const report: licanius.ValidationReport = model.validateIpc(new Uint8Array(), { maxErrors: 0 });
void report;
// @ts-expect-error validation takes a byte view
model.validateIpc('records.arrow');

class Reading extends licanius.ValidationModel {
  static readonly fields = {
    at: 'int64', active: 'bool', data: 'binary',
    values: { type: 'list', item: { type: 'float64', nullable: true } },
  } as const satisfies licanius.ModelFields;
}
const reading: licanius.Infer<typeof Reading> = {
  at: 1n, active: true, data: new Uint8Array(), values: [1.25, null],
};
const compiled: licanius.CompiledContract = Reading.compile();
const authored = licanius.defineModel('Id', { id: 'uint64' });
// @ts-expect-error Inferred scalar shorthand keeps bigint.
const small: licanius.Infer<typeof authored> = { id: 3 };
void [reading, compiled, small];
