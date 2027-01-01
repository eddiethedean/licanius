'use strict';

const { join } = require('node:path');
const { types } = require('node:util');

const defaults = Object.freeze({
  workers: 1, coerce: false, textSources: undefined,
  maxErrors: 100,
  memoryBudgetBytes: 64 * 1024 ** 2,
  maxIpcBytes: 512 * 1024 ** 2,
  maxBatches: 65_536,
  maxLogicalVisits: undefined,
  summarize: false,
});
const recordDefaults = Object.freeze({
  coerce: false,
  maxErrors: defaults.maxErrors,
  memoryBudgetBytes: defaults.memoryBudgetBytes,
  maxRows: 0xffff_ffff,
  summarize: false,
});
const jsRecordDefaults = Object.freeze({ ...recordDefaults, trusted: false });
const jsonDefaults = Object.freeze({ ...recordDefaults, maxJsonBytes: defaults.maxIpcBytes });
const contractDefaults = Object.freeze({
  maxArtifactBytes: 2 * 1024 ** 2,
  maxDepth: 128,
  maxFields: 4096,
  maxMetadataBytes: 8 * 1024 ** 2,
  maxWorkspaceBytes: 256 * 1024 ** 2,
});

class LicaniusError extends Error {
  constructor(code, message, name = 'LicaniusError') {
    super(message);
    this.code = code;
    this.name = name;
  }
}

const errorNames = {
  invalid_contract: 'SchemaError',
  unsupported_contract_version: 'SchemaError',
  invalid_options: 'InvalidOptionError',
  limit_exceeded: 'LimitExceededError',
  memory_budget: 'MemoryBudgetError',
  invalid_ipc: 'ArrowInputError',
  invalid_buffers: 'ArrowInputError',
  invalid_csv: 'CsvDocumentError',
  invalid_json: 'JsonInputError',
  invalid_records: 'RecordInputError',
  unsupported_ipc_transport: 'UnsupportedInputError',
  unsupported_ipc_version: 'UnsupportedInputError',
  unsupported_ipc_layout: 'UnsupportedInputError',
  execution: 'ExecutionError',
  count_overflow: 'ExecutionError',
};

function invoke(operation) {
  try {
    return operation();
  } catch (error) {
    if (error instanceof LicaniusError) throw error;
    throw nativeFailure(error?.message ?? '');
  }
}

function nativeFailure(message) {
  const match = /^([a-z_]+):([^]*)$/.exec(message);
  if (match && Object.hasOwn(errorNames, match[1])) {
    const failure = new LicaniusError(match[1], match[2], errorNames[match[1]]);
    if (match[1] === 'invalid_csv') failure.byteOffset = Number(match[2].split(' ').at(-1));
    if (match[1] === 'limit_exceeded') failure.limitName = match[2].split(' ')[0].replace(/_([a-z])/g, (_, c) => c.toUpperCase());
    return failure;
  }
  return new LicaniusError('execution', 'Native validation could not complete', 'ExecutionError');
}

function settings(value, defaultValues) {
  if (value === undefined) return defaultValues;
  if (value === null || typeof value !== 'object' || types.isProxy(value)
    || ![Object.prototype, null].includes(Object.getPrototypeOf(value))) {
    throw new LicaniusError('invalid_options', 'Expected a plain options object', 'InvalidOptionError');
  }
  const result = { ...defaultValues };
  for (const key of Reflect.ownKeys(value)) {
    const property = Object.getOwnPropertyDescriptor(value, key);
    if (!Object.hasOwn(defaultValues, key) || !Object.hasOwn(property, 'value')) {
      throw new LicaniusError('invalid_options', 'Unknown or computed option', 'InvalidOptionError');
    }
    const option = property.value;
    if (option === undefined) continue;
    if (['release', 'textSources', 'delimiter', 'quoteChar', 'escapeChar', 'nullTokens', 'header', 'signal', 'comment', 'trim', 'headerMap', 'columnFormats', 'columnNullTokens'].includes(key)) { result[key] = option; continue; }
    if (key === 'operation') {
      if (!['validate', 'normalize', 'check_schema'].includes(option) && !(['filter', 'filter_rows', 'invalid_csv', 'invalid_rows', 'events', 'batches'].includes(option) && 'header' in defaultValues)) {
        throw new LicaniusError('invalid_options', 'Unknown operation', 'InvalidOptionError');
      }
      result[key] = option;
      continue;
    }
    if (key === 'names') {
      if (option !== 'declared' && option !== 'alias') {
        throw new LicaniusError('invalid_options', 'Expected declared or alias output names', 'InvalidOptionError');
      }
      result[key] = option;
      continue;
    }
    if (key === 'family') {
      if (!['base', 'arrow', 'records', 'columns', 'json'].includes(option)) {
        throw new LicaniusError('invalid_options', 'Unknown model family', 'InvalidOptionError');
      }
      result[key] = option;
      continue;
    }
    if (key === 'name') {
      if (typeof option !== 'string' || !option.length || !option.isWellFormed()) {
        throw new LicaniusError('invalid_options', 'Expected a nonempty model name', 'InvalidOptionError');
      }
      result[key] = option;
      continue;
    }
    if (key === 'extra') {
      if (option !== 'forbid' && option !== 'ignore') {
        throw new LicaniusError('invalid_options', 'Expected extra to be forbid or ignore', 'InvalidOptionError');
      }
      result[key] = option;
      continue;
    }
    const valid = typeof defaultValues[key] === 'boolean'
      ? typeof option === 'boolean'
      : typeof defaultValues[key] === 'object'
        ? option !== null && typeof option === 'object'
        : Number.isSafeInteger(option) && option >= 0;
    if (!valid) {
      throw new LicaniusError('invalid_options', 'Options require booleans or nonnegative safe integers', 'InvalidOptionError');
    }
    result[key] = option;
  }
  return result;
}

const arrayBuffer = Object.getPrototypeOf(Uint8Array.prototype);
const getBuffer = Object.getOwnPropertyDescriptor(arrayBuffer, 'buffer').get;
const getByteOffset = Object.getOwnPropertyDescriptor(arrayBuffer, 'byteOffset').get;
const getByteLength = Object.getOwnPropertyDescriptor(arrayBuffer, 'byteLength').get;
const getResizable = Object.getOwnPropertyDescriptor(ArrayBuffer.prototype, 'resizable').get;
const getDetached = Object.getOwnPropertyDescriptor(ArrayBuffer.prototype, 'detached').get;

function bytes(value) {
  if (!types.isUint8Array(value)) {
    throw new LicaniusError('unsupported_input', 'Expected a Uint8Array or Buffer', 'UnsupportedInputError');
  }
  const buffer = getBuffer.call(value);
  if (!types.isArrayBuffer(buffer) || getResizable.call(buffer) || getDetached.call(buffer)) {
    throw new LicaniusError('unsupported_backing', 'Expected fixed, attached, unshared backing', 'UnsupportedInputError');
  }
  return [getByteOffset.call(value), getByteLength.call(value), buffer];
}

let addon;
function native() {
  if (addon) return addon;
  const [major, minor] = process.versions.node.split('.').map(Number);
  if (!(major === 22 && minor >= 14) && major !== 24 && major !== 26) {
    throw new LicaniusError('unsupported_runtime', 'Expected Node.js 22.14+, 24.x or 26.x', 'InstallationError');
  }
  const { platform, arch } = process;
  let target = `${platform}-${arch}`;
  if (platform === 'linux' && ['x64', 'arm64'].includes(arch)) {
    const glibc = process.report.getReport().header.glibcVersionRuntime;
    const [libcMajor, libcMinor] = glibc?.split('.').map(Number) ?? [];
    if (!glibc || libcMajor < 2 || (libcMajor === 2 && libcMinor < 28)) {
      throw new LicaniusError('unsupported_platform', 'Linux requires glibc 2.28 or later', 'InstallationError');
    }
    target += '-gnu';
  } else if (target !== 'darwin-arm64' && target !== 'win32-x64') {
    throw new LicaniusError('unsupported_platform', 'This platform has no Licanius native build', 'InstallationError');
  }
  try {
    addon = require(join(__dirname, 'native', `${target}.node`));
  } catch (cause) {
    const error = new LicaniusError('native_load', `Could not load the Licanius native build for ${target}`, 'InstallationError');
    error.cause = cause;
    throw error;
  }
  return addon;
}

// Rust has already ordered and capped these field findings. Expand
// only their row and template references, keeping every public path private.
function expandIssues(templates, refs) {
  const errors = new Array(refs.length / 2);
  for (let i = 0; i < refs.length; i += 2) {
    const issue = templates[refs[i + 1]];
    errors[i / 2] = Object.freeze({
      row: BigInt(refs[i]), fieldIndex: issue.fieldIndex, field: issue.field,
      component: null, ruleId: null, sourceIndex: null, sourceName: null,
      expectedType: null, actualType: null, code: issue.code, scope: issue.scope,
      path: Object.freeze(issue.path.slice()), pathTruncated: issue.pathTruncated,
    });
  }
  return errors;
}

function raiseForErrors() {
  if (this.valid) return;
  const [code, name] = this.unsupported ? ['unsupported_operation', 'UnsupportedOperationError']
    : this.stage === 'metadata' ? ['schema_mismatch', 'SchemaMismatchError']
    : ['validation', 'ValidationError'];
  const error = new LicaniusError(code, this.unsupported
    ? 'Operation is unsupported' : 'Validation failed with ' + this.errorCount + ' findings', name);
  error.report = this;
  throw error;
}

function freezeReport(report) {
  // Keep reports structured-cloneable for worker threads.
  Object.defineProperty(report, 'raiseForErrors', { value: raiseForErrors });
  return Object.freeze(report);
}

function immutableIssue(issue) {
  return Object.freeze({
    row: null, fieldIndex: null, field: null, component: null, ruleId: null,
    sourceIndex: null, sourceName: null, expectedType: null, actualType: null,
    ...issue, path: Object.freeze(issue.path),
  });
}

function immutable(report, encodedIpcBytes = 0, adapter = 'arrow', workers = 1) {
  const { simdBackends = report.execution?.simdBackends ?? [], ...fields } = report;
  report = fields;
  const { errorCount = null, stage = null, unsupported = null, failureSummary = null } = report;
  let errors;
  if (Object.hasOwn(report, 'issueRefs')) {
    const { issueRefs, ...rest } = report;
    errors = expandIssues(report.errors, issueRefs);
    report = rest;
  } else {
    errors = report.errors.map(immutableIssue);
  }
  const groups = failureSummary?.map(entry => Object.freeze({ fieldIndex: null, field: null, ...entry }));
  const status = errorCount === null ? 'unsupported' : errorCount === 0n ? 'valid' : 'invalid';
  return freezeReport({
    ...report,
    execution: Object.freeze({ requestedWorkers: workers, effectiveWorkers: report.effectiveWorkers,
      simdBackends: Object.freeze(simdBackends) }),
    operation: 'validate',
    status,
    stage,
    errorCount,
    valid: status === 'valid',
    truncated: errorCount !== null && errorCount > BigInt(errors.length),
    errors: Object.freeze(errors),
    unsupported: unsupported === null ? null : Object.freeze({
      adapter, operation: 'validate', ...unsupported, path: Object.freeze(unsupported.path),
    }),
    failureSummary: groups ? Object.freeze(groups) : null,
    encodedIpcBytes,
  });
}

function loadContract(input, configuration) {
  const options = settings(configuration, { limits: contractDefaults });
  const limits = settings(options.limits, contractDefaults);
  const view = bytes(input);
  const library = native();
  const plan = invoke(() => library.loadNative(limits, ...view));
  const exportContract = () => invoke(() => plan.exportContract());
  const inspect = () => JSON.parse(exportContract().toString('utf8'));
  function arrowOptions(configuration, normalize = false) {
    const options = settings(configuration, normalize ? { ...defaults, maxOutputBytes: 256 * 1024 ** 2, names: 'declared' } : defaults);
    const map = options.textSources;
    const invalid = () => { throw new LicaniusError('invalid_options', 'Conversion requires explicit Utf8, LargeUtf8 or Utf8View sources', 'InvalidOptionError'); };
    if (!options.coerce && map === undefined) return options;
    if (!map || typeof map !== 'object' || types.isProxy(map)
      || ![null, Object.prototype].includes(Object.getPrototypeOf(map))) invalid();
    const keys = new Map(inspect().root.fields.map((field, index) => [field.name, index]));
    const textLayouts = Array(keys.size).fill(0);
    for (const key of Reflect.ownKeys(map)) {
      const width = Object.getOwnPropertyDescriptor(map, key).value;
      if (!keys.has(key) || !['Utf8', 'LargeUtf8', 'Utf8View'].includes(width)) invalid();
      textLayouts[keys.get(key)] = width === 'Utf8' ? 1 : width === 'LargeUtf8' ? 2 : 3;
    }
    if (!textLayouts.some(Boolean)) invalid();
    return { ...options, mappedSources: true, textLayouts: options.coerce ? textLayouts : undefined };
  }
  // Logical capacity for 4096 source bindings, sort references and one
  // projected row. Key strings are borrowed from the source and contract.
  let columnBytes;
  function columnWorkspace() {
    if (columnBytes === undefined) {
      const { fields, excluded } = inspect().root;
      columnBytes = 4096 * 192 + 8192 + [...fields, ...excluded].reduce(
        (bytes, field) => bytes + 256 + 64 * field.accept.length, 0);
    }
    return columnBytes;
  }
  function direct(input, options, table) {
    const args = require('./buffers.cjs').snapshot(input, options, bytes, LicaniusError, table);
    return invoke(() => plan.validateBuffers(options, ...args));
  }
  function buffers(input, configuration, metadataOnly) {
    const options = { ...arrowOptions(configuration), metadataOnly };
    const reason = invoke(() => plan.preflight(options, false, true));
    const report = immutable(reason ?? direct(input, options), 0, 'arrow', options.workers);
    if (!metadataOnly) return report;
    return freezeReport({ ...report, operation: 'check_schema', unsupported: report.unsupported
      && Object.freeze({ ...report.unsupported, operation: 'check_schema' }) });
  }
  let csvAdapter;
  function csv() {
    return csvAdapter ??= require('./csv.cjs').csv({
      reader, plan, invoke, nativeFailure, immutable, immutableIssue, bytes, settings, ErrorType: LicaniusError, inspect, records, recordDefaults,
    });
  }
  function support(route, configuration, estimate) {
    if (route === 'csv') return csv().support(configuration, estimate);
    const record = route === 'records' || route === 'record' || route === 'columns';
    const json = route === 'json';
    if (!record && !json && route !== 'ipc' && route !== 'table' && route !== 'buffers') {
      throw new LicaniusError('invalid_options', 'Unknown validation route', 'InvalidOptionError');
    }
    const adapter = route === 'columns' ? 'columns' : record ? 'records' : json ? 'json' : 'arrow';
    const base = json ? jsonDefaults : route === 'columns' ? recordDefaults : record ? jsRecordDefaults : defaults;
    const { operation, ...selected } = settings(configuration, {
      ...base, operation: 'validate', names: undefined, maxOutputBytes: undefined,
    });
    const normalize = operation === 'normalize';
    if (normalize && Object.hasOwn(configuration, 'trusted')) {
      throw new LicaniusError('invalid_options', 'Trusted records require validation', 'InvalidOptionError');
    }
    if (!normalize && (selected.names !== undefined || selected.maxOutputBytes !== undefined)) {
      throw new LicaniusError('invalid_options', 'Output options require normalize', 'InvalidOptionError');
    }
    if (!normalize) { delete selected.names; delete selected.maxOutputBytes; }
    const options = record || json ? selected : arrowOptions(selected, normalize);
    const reason = invoke(() => record || json ? plan.preflightRows(options, json)
      : plan.preflight({ ...options, memoryBudgetBytes: Number.MAX_SAFE_INTEGER,
        metadataOnly: operation === 'check_schema', outputLimit: options.maxOutputBytes,
        aliasOutput: options.names === 'alias' }, route === 'table', route === 'buffers'));
    if (normalize && route === 'buffers' && !reason) {
      return Object.freeze({ supported: false, reason: Object.freeze({
        adapter, operation, feature: 'buffer_normalization', path: Object.freeze([]), pathTruncated: false,
      }) });
    }
    if (operation === 'check_schema' && route !== 'ipc' && route !== 'buffers') {
      return Object.freeze({ supported: false, reason: Object.freeze({
        adapter, operation, feature: 'schema_check_route', path: Object.freeze([]), pathTruncated: false,
      }) });
    }
    if (reason) return Object.freeze({ supported: false,
      reason: Object.freeze({ ...immutable(reason, 0, adapter).unsupported, operation }) });
    if (!estimate) return Object.freeze({ supported: true, reason: null });
    // IPC decoding depends on the actual message and buffer layout.
    if ((!record && !json) || plan.embedded()) return Object.freeze({ supported: true, estimate: 'unknown',
      requiredBytes: null, categories: Object.freeze([]) });
    const scan = invoke(() => plan.estimateRows(options, json));
    const binding = route === 'columns' ? columnWorkspace() : 0;
    const categories = [Object.freeze({ name: 'scan', bytes: scan })];
    if (binding) categories.push(Object.freeze({ name: 'column_binding', bytes: binding }));
    return Object.freeze({ supported: true, estimate: 'exact', requiredBytes: scan + binding,
      categories: Object.freeze(categories) });
  }
  function records(input, configuration, single, row) {
    const options = settings(configuration, jsRecordDefaults);
    const unsupported = invoke(() => plan.preflightRows(options, false));
    if (unsupported) return immutable(unsupported, 0, 'records');
    const { validateRecords } = require('./records.cjs');
    return immutable(validateRecords(plan, options, input, single, bytes, LicaniusError, invoke, row), 0, 'records');
  }
  function validateJson(input, configuration) {
    const options = settings(configuration, jsonDefaults);
    const unsupported = invoke(() => plan.preflightRows(options, true));
    if (unsupported) return immutable(unsupported, 0, 'json');
    if (typeof input === 'string') {
      if (!input.isWellFormed()) throw new LicaniusError('invalid_json', 'Malformed JSON text', 'JsonInputError');
      if (Buffer.byteLength(input) > options.maxJsonBytes) {
        throw new LicaniusError('limit_exceeded', 'maxJsonBytes exceeds its configured ceiling', 'LimitExceededError');
      }
      input = Buffer.from(input, 'utf8');
    }
    const view = bytes(input);
    return immutable(invoke(() => plan.validateJson(options, options.maxJsonBytes, ...view)), 0, 'json');
  }
  function normalizeArrow(input, configuration, table) {
    const options = arrowOptions(configuration, true);
    const nativeOptions = { ...options, outputLimit: options.maxOutputBytes, aliasOutput: options.names === 'alias' };
    const unsupported = invoke(() => plan.preflight(nativeOptions, table));
    let encodedBytes = 0;
    const scan = encoded => {
      if (table) encodedBytes += encoded.byteLength;
      return invoke(() => plan.validateIpc(nativeOptions, ...bytes(encoded)));
    };
    const raw = unsupported ?? (table
      ? require('./table.cjs').validateTable(input, options, bytes, LicaniusError, scan)
      : scan(input));
    const { output = null, ...fields } = raw;
    const report = immutable(fields, encodedBytes, 'arrow', options.workers);
    return reader().normalized(report, output && table ? require('./table.cjs').decode(input, LicaniusError, output) : output);
  }
  let extensions;
  function reader() {
    return extensions ??= require('./readers.cjs').readers({
      root: inspect().root, columnWorkspace,
      metadataIssue: (index, code) => invoke(() => plan.metadataIssue(index, code)),
      minimum: options => invoke(() => plan.estimateRows(options, false)), exactValue: (index, token) => invoke(() => plan.exactValue(index, token)), settings, records, validateJson, support, bytes, ErrorType: LicaniusError,
      immutable, freezeReport, recordDefaults, jsonDefaults,
    });
  }
  return Object.freeze({
    modelName: plan.modelName,
    validateCsv: (source, config) => csv().run(source, config, 'validate'),
    normalizeCsv: (source, config) => csv().run(source, config, 'normalize'),
    openInvalidCsv: (source, config) => csv().run(source, config, 'invalid_csv'),
    openInvalidCsvRows: (source, config) => csv().run(source, config, 'invalid_rows'),
    openCsvEvents: (source, config) => csv().run(source, config, 'events'),
    openValidCsvBatches: (source, config) => csv().run(source, config, 'batches'),
    openValidCsvRows: (source, config) => csv().run(source, config, 'filter_rows'),
    openValidCsv: (source, config) => csv().run(source, config, 'filter'),
    readRecords: (source, config) => reader().readRecords(source, config),
    validateColumns: (input, config) => reader().validateColumns(input, config),
    normalizeColumns: (input, config) => reader().normalizeColumns(input, config),
    normalizeRecord: (input, config) => reader().normalizeRecord(input, config),
    normalizeRecords: (input, config) => reader().normalizeRecords(input, config),
    normalizeJson: (input, config) => reader().normalizeJson(input, config),
    exportContract, inspect,
    checkSupport: (route, options) => support(route, options, false),
    estimateWorkspace: (route, options) => support(route, options, true),
    outputKeys(path = [], names = 'declared') {
      const bad = () => { throw new LicaniusError('invalid_options', 'Invalid output path or naming mode', 'InvalidOptionError'); };
      if (!Array.isArray(path) || !['declared', 'alias'].includes(names)) bad();
      let type = inspect().root;
      for (const key of path) {
        type = type.fields.find(field => field.name === key)?.type;
        while (type?.item) type = type.item.type;
        if (type?.kind !== 'struct') bad();
      }
      return Object.freeze(type.fields.map(field => names === 'alias' ? field.alias ?? field.name : field.name));
    },
    validateRecord(input, configuration) {
      return records(input, configuration, true);
    },
    validateRecords(input, configuration) {
      return records(input, configuration, false);
    },
    validateJson,
    normalizeIpc: (input, config) => normalizeArrow(input, config, false),
    normalizeTable: (input, config) => normalizeArrow(input, config, true),
    checkSchemaBuffers: (input, configuration) => buffers(input, configuration, true),
    validateBuffers: (input, configuration) => buffers(input, configuration, false),
    checkSchemaIpc(input, configuration) {
      const options = { ...arrowOptions(configuration), metadataOnly: true };
      const unsupported = invoke(() => plan.preflight(options, false));
      const raw = unsupported ?? invoke(() => plan.validateIpc(options, ...bytes(input)));
      const report = immutable(raw, 0, 'arrow', options.workers);
      return freezeReport({ ...report, operation: 'check_schema', unsupported: report.unsupported
        && Object.freeze({ ...report.unsupported, operation: 'check_schema' }) });
    },
    validateIpc(input, configuration) {
      const options = arrowOptions(configuration);
      const unsupported = invoke(() => plan.preflight(options, false));
      if (unsupported) return immutable(unsupported, 0, 'arrow', options.workers);
      const view = bytes(input);
      return immutable(invoke(() => plan.validateIpc(options, ...view)), 0, 'arrow', options.workers);
    },
    validateTable(input, configuration) {
      const options = arrowOptions(configuration);
      const unsupported = invoke(() => plan.preflight(options, true));
      if (unsupported) return immutable(unsupported, 0, 'arrow', options.workers);
      const { validateTable } = require('./table.cjs');
      const report = validateTable(input, options, bytes, LicaniusError, encoded => {
        const view = bytes(encoded);
        return invoke(() => plan.validateIpc(options, ...view));
      }, plan.directTable() ? table => direct(input, options, table) : null);
      return immutable(report, report.copiedIpcBytes, 'arrow', options.workers);
    },
  });
}

// Only inert JSON values can enter the v1 rule compiler. Check the expanded
// size before serializing, including repeated references in a shared tree.
function declarations(input, limits) {
  const invalid = () => { throw new LicaniusError('invalid_contract', 'Expected portable rule declarations', 'SchemaError'); };
  if (types.isProxy(input) || !Array.isArray(input)) invalid();
  let remaining = limits.maxArtifactBytes;
  function copy(value, depth) {
    if (--remaining < 0 || depth > Math.min(128, limits.maxDepth)) invalid();
    if (value === null || typeof value === 'boolean') return value;
    if (typeof value === 'string') {
      if (!value.isWellFormed() || (remaining -= Buffer.byteLength(value)) < 0) invalid();
      return value;
    }
    if (typeof value !== 'object' || types.isProxy(value)) invalid();
    const array = Array.isArray(value);
    if (!array && ![null, Object.prototype].includes(Object.getPrototypeOf(value))) invalid();
    const out = array ? [] : Object.create(null);
    for (const key of Reflect.ownKeys(value)) {
      if (array && key === 'length') continue;
      const property = Object.getOwnPropertyDescriptor(value, key);
      if (!property.enumerable || !Object.hasOwn(property, 'value') || typeof key !== 'string'
        || (array && key !== String(out.length)) || (remaining -= Buffer.byteLength(key)) < 0) invalid();
      out[key] = copy(property.value, depth + 1);
    }
    if (array && out.length !== value.length) invalid();
    return out;
  }
  return input.length ? copy(input, 0) : [];
}

const lc = require('./builders.cjs').createBuilders({
  bytes, LicaniusError,
  csv: require('./csv-strings.cjs')({ native, invoke, bytes, settings, ErrorType: LicaniusError }),
  compile(encode, configuration) {
    const options = settings(configuration, { name: 'Model', limits: contractDefaults, extra: 'forbid', family: undefined, predicates: [], datasetRules: [] });
    const limits = settings(options.limits, contractDefaults);
    return loadContract(encode(options.name, options.extra, limits, options.family,
      declarations(options.predicates, limits), declarations(options.datasetRules, limits)), { limits });
  },
});

module.exports = { lc, loadContract, LicaniusError };
