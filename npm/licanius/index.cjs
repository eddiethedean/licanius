'use strict';

const { join } = require('node:path');
const { types } = require('node:util');

const defaults = Object.freeze({
  maxErrors: 100,
  memoryBudgetBytes: 64 * 1024 ** 2,
  maxIpcBytes: 512 * 1024 ** 2,
  maxBatches: 65_536,
  summarize: false,
});
const recordDefaults = Object.freeze({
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
    const match = /^([a-z_]+):([^]*)$/.exec(error?.message ?? '');
    if (match && Object.hasOwn(errorNames, match[1])) {
      throw new LicaniusError(match[1], match[2], errorNames[match[1]]);
    }
    throw new LicaniusError('execution', 'Native validation could not complete', 'ExecutionError');
  }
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

// Rust has already ordered and capped these flat text findings. Expand
// only their row and template references, keeping every public path private.
function expandTextIssues(templates, refs) {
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

function immutable(report, encodedIpcBytes = 0, adapter = 'arrow') {
  const { errorCount = null, stage = null, unsupported = null, failureSummary = null } = report;
  let errors;
  if (Object.hasOwn(report, 'textRefs')) {
    const { textRefs, ...rest } = report;
    errors = expandTextIssues(report.errors, textRefs);
    report = rest;
  } else {
    errors = report.errors.map(issue => Object.freeze({
      row: null, fieldIndex: null, field: null, component: null, ruleId: null,
      sourceIndex: null, sourceName: null, expectedType: null, actualType: null,
      ...issue, path: Object.freeze(issue.path),
    }));
  }
  const groups = failureSummary?.map(entry => Object.freeze({ fieldIndex: null, field: null, ...entry }));
  const status = errorCount === null ? 'unsupported' : errorCount === 0n ? 'valid' : 'invalid';
  return Object.freeze({
    ...report,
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
  function records(input, configuration, single) {
    const options = settings(configuration, jsRecordDefaults);
    const unsupported = invoke(() => plan.preflightRows(options, false));
    if (unsupported) return immutable(unsupported, 0, 'records');
    const { validateRecords } = require('./records.cjs');
    return immutable(validateRecords(plan, options, input, single, bytes, LicaniusError, invoke), 0, 'records');
  }
  return Object.freeze({
    modelName: plan.modelName,
    validateRecord(input, configuration) {
      return records(input, configuration, true);
    },
    validateRecords(input, configuration) {
      return records(input, configuration, false);
    },
    validateJson(input, configuration) {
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
    },
    validateIpc(input, configuration) {
      const options = settings(configuration, defaults);
      const unsupported = invoke(() => plan.preflight(options, false));
      if (unsupported) return immutable(unsupported);
      const view = bytes(input);
      return immutable(invoke(() => plan.validateIpc(options, ...view)));
    },
    validateTable(input, configuration) {
      const options = settings(configuration, defaults);
      const unsupported = invoke(() => plan.preflight(options, true));
      if (unsupported) return immutable(unsupported);
      const { validateTable } = require('./table.cjs');
      const report = validateTable(input, options, bytes, LicaniusError, encoded => {
        const view = bytes(encoded);
        return invoke(() => plan.validateIpc(options, ...view));
      });
      return immutable(report, report.copiedIpcBytes);
    },
  });
}

const lc = require('./builders.cjs').createBuilders({
  bytes, LicaniusError,
  compile(encode, configuration) {
    const options = settings(configuration, { name: 'Model', limits: contractDefaults, extra: 'forbid' });
    const limits = settings(options.limits, contractDefaults);
    return loadContract(encode(options.name, options.extra, limits), { limits });
  },
});

module.exports = { lc, loadContract, LicaniusError };
