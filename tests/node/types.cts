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

const dynamicOptions: licanius.NormalizeOptions = { names: 'alias' };
const dynamicRow = orderPlan.normalizeRecord({ orderId: 1n }, dynamicOptions).output;
if (dynamicRow) {
  // @ts-expect-error A runtime naming mode cannot guarantee a declared key.
  const id: bigint = dynamicRow.order_id;
  const safe: bigint = 'orderId' in dynamicRow ? dynamicRow.orderId : dynamicRow.order_id;
  void [id, safe];
}
const dynamicColumns = orderPlan.normalizeColumns({}, dynamicOptions).output;
// @ts-expect-error Alias output may omit the declared column.
dynamicColumns?.order_id;
for (const batch of [orderPlan.normalizeRecords([], dynamicOptions), orderPlan.normalizeJson('[]', dynamicOptions),
  orderPlan.readRecords([]).normalize(dynamicOptions)]) {
  // @ts-expect-error Alias output may omit the declared key.
  batch.output?.[0].order_id;
}

const views = lc.object({
  x: lc.nullType().nullable(), f: lc.float16().ge(0), b: lc.binaryView(),
  code: lc.fixedSizeBinary(0), s: lc.stringView(),
});
const scalarRow: licanius.lc.Infer<typeof views> = {
  x: null, f: 0, b: new Uint8Array(), code: new Uint8Array(), s: 'ok',
};
views.checkSupport('ipc', { operation: 'check_schema' });
views.checkSupport('record', { trusted: true });
views.estimateWorkspace('records', { operation: 'validate', trusted: false });
// @ts-expect-error trusted is a record validation option
views.checkSupport('record', { operation: 'normalize', trusted: false });
// @ts-expect-error normalization estimates reject trusted input
views.estimateWorkspace('records', { operation: 'normalize', trusted: true });
views.estimateWorkspace('ipc', { operation: 'normalize', textSources: { f: 'Utf8View' }, names: 'alias' });
// @ts-expect-error names select normalized output only
views.checkSupport('ipc', { operation: 'validate', names: 'alias' });
// @ts-expect-error not a text source
views.checkSupport('ipc', { textSources: { f: 'BinaryView' } });
lc.float16().dictionary('int8');
lc.string().encodingChain([['run_end', 'int32'], ['dictionary', 'int8']]);
// @ts-expect-error run ends are signed
lc.list(lc.int32()).runEnd('uint32');
// @ts-expect-error a single marker does not form a chain
lc.string().encodingChain([['dictionary', 'int8']]);
// @ts-expect-error Null fields have no value rules
lc.nullType().eq(null);
// @ts-expect-error nullable fields remain required
const missingNull: licanius.lc.Infer<typeof views> = { f: 0, b: new Uint8Array(), code: new Uint8Array(), s: '' };
void [scalarRow, missingNull];

const union18 = lc.denseUnion([[7, 'qty', lc.int32()], [2, 'label', lc.string()]]);
const collection18 = lc.object({
  counts: lc.fixedSizeList(lc.largeList(lc.int32()), 2),
  choices: lc.listView(union18),
  pairs: lc.map(lc.int32(), lc.largeListView(lc.int64().nullable()), { uniqueKeys: true }),
});
const parsed18: licanius.lc.Infer<typeof collection18> = {
  counts: [[2], [1]], choices: [{ typeId: 7, name: 'qty', value: 2 }], pairs: [[0, [null, 1n]]],
};
collection18.validateIpc(new Uint8Array(), { maxLogicalVisits: 1 });
const arm18 = parsed18.choices[0];
if (arm18.typeId === 7) {
  const qty: number = arm18.value;
  const name: 'qty' = arm18.name;
  void [qty, name];
}
// @ts-expect-error The type ID must match the name.
parsed18.choices.push({ typeId: 2, name: 'qty', value: 3 });
// @ts-expect-error A key cannot be nullable.
lc.map(lc.int32().nullable(), lc.string());
// @ts-expect-error Null is not a key domain.
lc.map(lc.nullType(), lc.string());
// @ts-expect-error Nullability belongs to the union.
lc.sparseUnion([[1, 'x', lc.string().nullable()]]);

// @ts-expect-error Collection items cannot be excluded.
lc.largeList(lc.int32().exclude());
// @ts-expect-error Collection items cannot be excluded.
lc.listView(lc.int32().exclude());
// @ts-expect-error Collection items cannot be excluded.
lc.largeListView(lc.int32().exclude());
// @ts-expect-error Embedded JSON requires an ordinary list or struct.
lc.map(lc.int32(), lc.int32()).jsonFormat();
// @ts-expect-error Unions cannot be JSON targets.
union18.jsonFormat();
// @ts-expect-error Arrow list layouts cannot be JSON targets.
lc.fixedSizeList(lc.int32(), 2).jsonFormat();
lc.list(lc.int32()).nullable().jsonFormat();
// @ts-expect-error Embedded formats belong on fields, not collection items.
lc.largeList(lc.list(lc.int32()).jsonFormat());
// @ts-expect-error Union variants cannot carry field formats.
lc.denseUnion([[1, 'item', lc.object({ x: lc.int32() }).jsonFormat()]]);

model.checkSupport('records', { trusted: true });
model.estimateWorkspace('ipc', { maxLogicalVisits: 1 });
model.checkSupport('json', { maxJsonBytes: 512 });
// @ts-expect-error trusted reads apply to records only
model.checkSupport('ipc', { trusted: true });
// @ts-expect-error text sources require Arrow input
model.estimateWorkspace('records', { textSources: { v: 'Utf8View' } });
// @ts-expect-error workers require Arrow input
model.checkSupport('json', { workers: 2 });
const arrowLimits = { maxErrors: 1, maxLogicalVisits: 10 };
// @ts-expect-error row inspection cannot use Arrow visit limits
model.checkSupport('columns', arrowLimits);

const recordInspection: licanius.InspectionOptions = { trusted: true };
model.checkSupport('records', recordInspection);
declare const mixedRoute: 'records' | 'ipc';
model.checkSupport(mixedRoute, { maxErrors: 1 });
model.estimateWorkspace(mixedRoute, { operation: 'normalize', names: 'alias' });
// @ts-expect-error IPC does not accept trusted reads
model.checkSupport(mixedRoute, { trusted: true });
// @ts-expect-error records do not accept Arrow visit limits, even via a variable
model.estimateWorkspace(mixedRoute, arrowLimits);
// @ts-expect-error unparameterized options cannot bypass the route check
model.checkSupport(mixedRoute, recordInspection);
// @ts-expect-error a fully dynamic route only supports common options
const dynamicInspection: licanius.InspectionOptions<licanius.Route> = { workers: 2 };
declare const rowRoute: 'records' | 'json';
model.checkSupport(rowRoute, { maxRows: 10 });
// @ts-expect-error only the JSON route accepts a byte limit
model.estimateWorkspace(rowRoute, { maxJsonBytes: 20 });
if (mixedRoute === 'records') model.checkSupport(mixedRoute, { trusted: true });
else model.estimateWorkspace(mixedRoute, arrowLimits);

lc.map(lc.int32().gt(0), lc.string(), { uniqueKeys: true });
lc.map(lc.largeBinary(), lc.string(), { uniqueKeys: true });
lc.map(lc.stringView(), lc.int32(), { uniqueKeys: false });
// @ts-expect-error floats cannot enforce unique keys
lc.map(lc.float16(), lc.int32(), { uniqueKeys: true });
// @ts-expect-error view keys do not support uniqueness
lc.map(lc.binaryView(), lc.int32(), { uniqueKeys: true });
// @ts-expect-error fixed-size binary keys do not support uniqueness
lc.map(lc.fixedSizeBinary(3), lc.int32(), { uniqueKeys: true });

const uuid = lc.arrowUuid();
const extensions = lc.object({
  id: uuid, flag: lc.bool8().eq(true), json: lc.arrowJson(lc.string()),
  image: lc.variableShapeTensor(lc.int32(), {rank:2, uniformShape:[2,null] as const}),
  at: lc.timestampWithOffset('us', {offsetStorage:['dictionary','int8'] as const}),
});
extensions.checkSupport('buffers');
extensions.checkSchemaBuffers({fields: [{name:'flag',format:'c'}]});
type CheckExtension<T extends true> = T;
type RequiredId = CheckExtension<null extends licanius.lc.Infer<typeof uuid> ? false : true>;
type Flag = CheckExtension<licanius.lc.Infer<typeof extensions>['flag'] extends boolean ? true : false>;
// @ts-expect-error Bool8 uses logical booleans.
lc.bool8().eq(1);
// @ts-expect-error Run-end indices are signed.
lc.timestampWithOffset('ms', {offsetStorage:['run_end','uint16']});

const extensionItems = [
  uuid, lc.opaque(lc.binary(), {vendorName:'v', typeName:'t'}),
  lc.variableShapeTensor(lc.int32(), {rank:1}), lc.fixedShapeTensor(lc.int32(), {shape:[1]}),
  lc.timestampWithOffset('ns'),
] as const;
for (const item of extensionItems) {
  const optional = item.nullable();
  const absent: licanius.lc.Infer<typeof optional> = null;
  // @ts-expect-error Every required extension value excludes null.
  const required: licanius.lc.Infer<typeof item> = null;
  lc.map(item, lc.int32());
  lc.denseUnion([[0, 'value', item]]);
  lc.sparseUnion([[0, 'value', item]]);
  // @ts-expect-error A nullable extension cannot be a key.
  lc.map(optional, lc.int32());
  // @ts-expect-error An immediate union variant must be required.
  lc.denseUnion([[0, 'value', optional]]);
  // @ts-expect-error An immediate union variant must be required.
  lc.sparseUnion([[0, 'value', optional]]);
}
// @ts-expect-error JSON storage does not grant a uniqueness rule.
lc.map(lc.arrowJson(lc.string()), lc.int32(), {uniqueKeys:true});

// @ts-expect-error CSV is a reader route, not a portable model family.
sources.compile({ family: 'csv' });
const csvResult = sources.normalizeCsv(new Uint8Array(), { coerce: true });
const csvId: bigint | undefined = csvResult.output?.[0]?.id;
const csvCheck: Promise<licanius.ValidationReport> = sources.validateCsv({ path: 'orders.csv' });
const csvStream = sources.openValidCsv(new Uint8Array());
const skipped: bigint | null = csvStream.rowsSkipped;
sources.estimateWorkspace('csv', { operation: 'filter', nullTokens: ['NA'] });
// @ts-expect-error null tokens are a sequence of whole strings.
sources.validateCsv(new Uint8Array(), { nullTokens: 'NA' });
// @ts-expect-error bare strings are ambiguous.
sources.validateCsv('orders.csv');
void [csvId, csvCheck, skipped];
const typedRows = sources.openValidCsvRows(new Uint8Array(), {
  header: ['id'], quoteChar: null, allowBareCR: true, maxRowOutputBytes: 1024,
});
async function consumeCsv() {
  for await (const row of typedRows) {
    const id: bigint = row.id;
    void id;
  }
}
void consumeCsv;
sources.checkSupport('csv', { operation: 'filter_rows', escapeChar: '\\' });
// @ts-expect-error Row streams have a per-row output ceiling
sources.openValidCsvRows(new Uint8Array(), { maxOutputBytes: 64 });

const events = sources.openCsvEvents(new Uint8Array(), { maxRowErrors: 2, includeRaw: true });
const importModel = lc.object({ id: lc.int64().alias('ID') });
const imported = importModel.openValidCsvBatches(new Uint8Array(), { names: 'alias', batchRows: 2 });
const located = sources.openValidCsvRows(new Uint8Array(), { includeSourcePosition: true });
async function checkImportTypes() {
  for await (const item of events) {
    const offset: bigint = item.start;
    if (item.kind === 'accepted') {
      const id: bigint = item.row.id;
      void id;
    } else {
      const n: bigint = item.errorCount;
      // @ts-expect-error a rejection has no typed row
      void item.row;
      void n;
    }
    void offset;
  }
  for await (const batch of imported) {
    const id: bigint = batch[0].ID;
    // @ts-expect-error alias mode
    void batch[0].id;
    void id;
  }
  for await (const item of located) {
    const label: string = item.row.label;
    void label;
  }
  const strings: string[][] = (await lc.csv.preview(new Uint8Array(), { rows: 1, ...lc.csv.TSV })).rows;
  void strings;
}
void checkImportTypes;
sources.estimateWorkspace('csv', { operation: 'events', maxRowErrors: 2 });
// @ts-expect-error batchRows is mandatory
sources.openValidCsvBatches(new Uint8Array(), {});
// @ts-expect-error positional reads never convert
lc.csv.openRows(new Uint8Array(), { coerce: true });
// @ts-expect-error raw data is opt-in on events and rejected rows only
sources.openValidCsvRows(new Uint8Array(), { includeRaw: true });
