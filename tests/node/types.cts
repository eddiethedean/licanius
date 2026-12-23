import licanius = require('licanius');

const model: licanius.CompiledContract = licanius.loadContract(new Uint8Array());
const report: licanius.ValidationReport = model.validateIpc(new Uint8Array(), { maxErrors: 0 });
void report;
// @ts-expect-error validation takes a byte view
model.validateIpc('records.arrow');
