'use strict';

const { types } = require('node:util');

// Both readers supply well-formed names. Compare Unicode scalars directly
// to preserve UTF-8 order without encoding arbitrarily long supplied headers.
function compareNames(a, b) {
  for (let i = 0; i < a.length && i < b.length;) {
    const left = a.codePointAt(i), right = b.codePointAt(i);
    if (left !== right) return left - right;
    i += left > 0xffff ? 2 : 1;
  }
  return a.length - b.length;
}

function readers({ root, columnWorkspace, metadataIssue, minimum, exactValue, settings, records, validateJson, support, bytes, ErrorType, immutable, freezeReport,
  recordDefaults, jsonDefaults }) {
  const { exactTokens } = require('./records.cjs');
  let leaf = 0;
  function numberLeaves(type) {
    if (type.kind === 'struct') for (const field of type.fields) numberLeaves(field.type);
    else if (type.kind === 'list') numberLeaves(type.item.type);
    else type.index = leaf++;
  }
  numberLeaves(root);
  const fail = (code, message) => {
    const names = { invalid_records: 'RecordInputError', limit_exceeded: 'LimitExceededError',
      memory_budget: 'MemoryBudgetError', invalid_options: 'InvalidOptionError', reader_state: 'ReaderStateError' };
    throw new ErrorType(code, message, names[code]);
  };
  const limit = name => fail('limit_exceeded', name + ' exceeds its configured ceiling');
  const shape = () => fail('invalid_records', 'Expected plain, dense data columns of equal length');
  const resolve = (field, source) => {
    if (!field.alias) return field.name;
    if (Object.hasOwn(source, field.alias)) return field.alias;
    return field.accept.find(name => Object.hasOwn(source, name)) ?? field.name;
  };
  function optionsFor(config, defaults, normalize) {
    const options = settings(config, normalize ? {
      ...defaults, maxRows: 1_000_000, maxOutputBytes: 256 * 1024 ** 2, names: 'declared',
    } : defaults);
    const { names, maxOutputBytes, ...validation } = options;
    return { names, maxOutputBytes, validation };
  }

  function normalized(report, output) {
    const unsupported = report.unsupported && Object.freeze({ ...report.unsupported, operation: 'normalize' });
    return Object.freeze({ report: freezeReport({ ...report, unsupported, operation: 'normalize' }), output });
  }

  // Projection runs only on checked values. The native scan decides token
  // grammar, range, representability, rule failures and diagnostic order.
  function projector(names, remaining, ceiling = 'maxOutputBytes') {
    function charge(size) {
      if (size > remaining) limit(ceiling);
      remaining -= size;
    }
    const outputKey = f => names === 'alias' ? f.alias ?? f.name : f.name;
    function object(type, get) {
      charge(64);
      const result = Object.create(null);
      for (const field of type.fields) {
        const key = outputKey(field);
        charge(48 + Buffer.byteLength(key));
        result[key] = get(field);
      }
      return result;
    }
    function value(type, input) {
      if (input === null) { charge(32); return null; }
      switch (type.kind) {
        case 'struct': return object(type, f => fieldValue(f, input[resolve(f, input)]));
        case 'list': {
          charge(64 + 8 * input.length);
          const result = [];
          for (let i = 0; i < input.length; i++) result.push(value(type.item.type, input[i]));
          return result;
        }
        case 'date64': case 'time32': case 'time64': case 'duration':
          charge(32);
          return input;
        case 'yearmonthinterval': case 'daytimeinterval': case 'monthdaynanointerval': {
          charge(64 + 40 * input.length);
          const parts = [];
          for (let i = 0; i < input.length; i++) parts.push(input[i]);
          return Object.freeze(parts);
        }
        case 'largeutf8':
        case 'utf8': charge(64 + Buffer.byteLength(input)); return input;
        case 'largebinary':
        case 'binary': {
          const [offset, size, buffer] = bytes(input);
          charge(64 + size);
          return new Uint8Array(buffer, offset, size).slice();
        }
        default: charge(32);
      }
      if (/^(date32|timestamp|decimal)/.test(type.kind)) {
        const token = exactTokens.get(input)?.[2] ?? input;
        charge(64 + Buffer.byteLength(token));
        const [format, digits] = exactValue(type.index, token);
        const result = Object.freeze(type.kind === 'date32' ? { days: BigInt(digits) }
          : type.kind === 'timestamp' ? { ticks: BigInt(digits), unit: type.unit, timezone: type.timezone }
          : { coefficient: BigInt(digits), scale: Number(type.scale.value) });
        exactTokens.set(result, [9, format, token]);
        return result;
      }
      if (type.kind === 'bool') return typeof input === 'string'
        ? /^(1|true)$/i.test(input.trim()) : Boolean(input);
      if (type.kind === 'uint64' || type.kind === 'int64') return BigInt(input);
      const n = Number(input);
      return n === 0 && !type.kind.startsWith('float') ? 0 : n;
    }
    function fieldValue(field, input) {
      if (field.format === 'json') {
        if (types.isUint8Array(input)) {
          const [offset, size, buffer] = bytes(input);
          input = Buffer.from(buffer, offset, size).toString('utf8');
        }
        if (typeof input === 'string') input = decode(input);
      }
      return value(field.type, input);
    }
    // See write_row in the Node adapter. The private buffer stores one
    // row of tagged values, its UTF-8 bytes and one bounded input window.
    function primitiveRows(type, opts) {
      const keys = type.fields.map(outputKey);
      const budget = keys.reduce((n, key) => n - 48 - Buffer.byteLength(key) - 32, remaining - 64);
      const words = 1 + keys.length * 2;
      const scratch = Buffer.alloc(words * 8 + opts.maxRecordBytes + opts.chunkBytes);
      const numbers = new Float64Array(scratch.buffer, 0, words);
      const signed = new BigInt64Array(scratch.buffer, 0, words);
      const unsigned = new BigUint64Array(scratch.buffer, 0, words);
      function read() {
        if (numbers[0] > budget) limit(ceiling);
        const row = Object.create(null);
        let pos = words * 8;
        for (let i = 0, j = 2; i < keys.length; i++, j += 2) {
          let value;
          switch (numbers[j - 1]) {
            case 0: value = null; break;
            case 1: value = numbers[j]; break;
            case 2: value = signed[j]; break;
            case 3: value = unsigned[j]; break;
            case 4: value = Boolean(numbers[j]); break;
            case 5: {
              const end = pos + numbers[j];
              value = scratch.toString('utf8', pos, end);
              pos = end;
              break;
            }
          }
          row[keys[i]] = value;
        }
        return row;
      }
      return { scratch, read };
    }
    return { charge, object, value, fieldValue, primitiveRows, remaining: () => remaining };
  }

  // The native parser has already validated the whole document including
  // duplicate decoded keys. Decode one bounded object at a time for output.
  function decode(text) {
    return JSON.parse(text, (_, v, context) => {
      if (!Number.isInteger(v) || (Number.isSafeInteger(v) && !Object.is(v, -0))) return v;
      if (/[.eE]/.test(context.source)) return v;
      return Object.is(v, -0) ? 0 : BigInt(context.source);
    });
  }
  function* jsonRows(input) {
    const [offset, length, buffer] = bytes(input);
    const data = Buffer.from(buffer, offset, length);
    let depth = 0, quoted = false, start = 0;
    for (let i = 0; i < length; i++) {
      const c = data[i];
      if (quoted && c === 92) { i++; continue; }
      if (c === 34) quoted = !quoted;
      if (quoted) continue;
      if (c === 123 && depth++ === 0) start = i;
      if (c === 125 && --depth === 0) {
        yield decode(data.toString('utf8', start, i + 1));
      }
    }
  }

  function normalizeRows(input, config, route) {
    const json = route === 'json';
    const { validation, names, maxOutputBytes } = optionsFor(config, json ? jsonDefaults : recordDefaults, true);
    const single = route === 'record';
    const report = json ? validateJson(input, validation) : records(input, validation, single);
    if (!report.valid) return normalized(report, null);
    const p = projector(names, maxOutputBytes);
    if (single) return normalized(report, p.value(root, input));
    p.charge(64);
    const output = [];
    const rows = json ? jsonRows(typeof input === 'string' ? Buffer.from(input) : input) : input;
    if (json) {
      for (const row of rows) { p.charge(8); output.push(p.value(root, row)); }
    } else {
      for (let i = 0; i < rows.length; i++) { p.charge(8); output.push(p.value(root, rows[i])); }
    }
    return normalized(report, output);
  }

  function preflight(validation, adapter) {
    const estimate = support('records', validation, true);
    if (!estimate.supported) return immutable({ rowsExamined: 0n, errors: [], unsupported: {
      ...estimate.reason, adapter,
    }, effectiveWorkers: 0, managedBytes: 0, copiedIpcBytes: 0, alignmentCopyUpperBoundBytes: 0,
    decoderPeakUpperBoundBytes: 0 }, 0, adapter);
    if ((estimate.requiredBytes ?? minimum(validation)) > validation.memoryBudgetBytes) fail('memory_budget', 'Insufficient managed workspace');
    return null;
  }

  function bindColumns(keys, columns, validation, duplicates = []) {
    const errors = [], bindings = [], known = new Set(), groups = [];
    let count = 0n;
    function clip(name) {
      if (name === null) return null;
      let end = 0, size = 0;
      for (const c of name) {
        size += Buffer.byteLength(c);
        if (size > 256) break;
        end += c.length;
      }
      return name.slice(0, end);
    }
    function issue(fieldIndex, field, code, sourceName, sourceIndex = null) {
      count++;
      if (errors.length < validation.maxErrors) {
        errors.push({ ...metadataIssue(fieldIndex, code), sourceIndex, sourceName: clip(sourceName) });
      }
      if (validation.summarize) {
        if (field === null && groups.at(-1)?.field === null && groups.at(-1).code === code) groups.at(-1).count++;
        else groups.push({ fieldIndex, field: clip(field), code, count: 1n });
      }
    }
    for (const [name, index] of duplicates) issue(null, null, 'duplicate_field', name, index);
    for (const [index, field] of root.fields.entries()) {
      const aliases = field.alias ? [field.alias, ...field.accept] : [];
      const forbidden = field.alias && !field.allow_name;
      if (!forbidden) aliases.push(field.name);
      for (const key of aliases) known.add(key);
      known.add(field.name);
      const matches = aliases.filter(key => columns.has(key));
      if (forbidden && columns.has(field.name)) issue(index, field.name, 'forbidden_name', field.name);
      else if (!matches.length) issue(index, field.name, 'missing_field', null);
      else if (matches.length > 1) issue(index, field.name, 'duplicate_field', matches[1]);
      else bindings.push([matches[0], columns.get(matches[0])]);
    }
    // Physical duplicates lead the details, but their unbound summary
    // follows declared fields and precedes extra_field in code order.
    if (duplicates.length && validation.summarize) groups.push(groups.shift());
    const excluded = new Map();
    for (const field of root.excluded) {
      for (const key of [field.name, field.alias, ...field.accept]) excluded.set(key, field.if_present);
    }
    const extras = keys.filter(key => !known.has(key) && (excluded.get(key) ?? root.extra) === 'forbid');
    if (errors.length < validation.maxErrors) extras.sort(compareNames);
    for (const key of extras) issue(null, null, 'extra_field', key);
    return { errors, count, groups, bindings };
  }

  function columns(input, config, normalize) {
    const { validation, names, maxOutputBytes } = optionsFor(config, recordDefaults, normalize);
    const bindingBytes = columnWorkspace();
    validation.memoryBudgetBytes = Math.max(0, validation.memoryBudgetBytes - bindingBytes);
    const unsupported = preflight(validation, 'columns');
    if (unsupported) return normalize ? normalized(unsupported, null) : unsupported;
    if (!input || typeof input !== 'object' || types.isProxy(input)
      || ![Object.prototype, null].includes(Object.getPrototypeOf(input))) shape();
    function withBinding(report) {
      return freezeReport({ ...report, managedBytes: report.managedBytes + bindingBytes });
    }
    const keys = Reflect.ownKeys(input);
    if (keys.length > 4096) limit('column count');
    let length;
    const columns = new Map();
    for (const key of keys) {
      const desc = Object.getOwnPropertyDescriptor(input, key);
      const data = desc.value;
      if (!desc.enumerable || typeof key !== 'string' || !key.isWellFormed() || types.isProxy(data)
        || !Array.isArray(data) || Object.getPrototypeOf(data) !== Array.prototype) shape();
      if (Buffer.byteLength(key) > 4096) limit('column name bytes');
      length ??= data.length;
      if (length !== data.length) shape();
      columns.set(key, data);
    }
    length ??= 0;
    if (length > validation.maxRows) limit('maxRows');
    const { errors, count, groups, bindings } = bindColumns(keys, columns, validation);
    if (count) {
      const report = withBinding(immutable({ ...records([], validation, false), errors, stage: 'metadata', errorCount: count,
        failureSummary: validation.summarize ? groups : null }, 0, 'columns'));
      return normalize ? normalized(report, null) : report;
    }
    function row(index) {
      const result = Object.create(null);
      for (const [key, array] of bindings) {
        const desc = Object.getOwnPropertyDescriptor(array, index);
        if (!desc || !Object.hasOwn(desc, 'value')) shape();
        result[key] = desc.value;
      }
      return result;
    }
    const report = withBinding(records({ length }, validation, false, row));
    if (!normalize) return report;
    if (!report.valid) return normalized(report, null);
    const p = projector(names, maxOutputBytes);
    const output = p.object(root, field => {
      p.charge(64 + 8 * length);
      const values = columns.get(resolve(field, input));
      const result = [];
      for (let i = 0; i < length; i++) result.push(p.fieldValue(field, values[i]));
      return result;
    });
    return normalized(report, output);
  }

  function readRecords(source, config) {
    const factory = typeof source === 'function';
    const array = !types.isProxy(source) && Array.isArray(source);
    const { reusable, reopenable, release } = settings(config,
      { reusable: array, reopenable: factory || array, release: undefined });
    if (release !== undefined && (!factory || typeof release !== 'function')) {
      fail('invalid_options', 'Only an acquired source can have a release callback');
    }
    let active = false, acquired = false, spent = false, failed = false, busy = false, data;
    function close() {
      if (busy) fail('reader_state', 'Reader is busy');
      if (!active) return;
      active = false;
      const previous = data;
      data = undefined;
      if (release) release(previous);
    }
    function open() {
      if (busy || active || (acquired && !reopenable)) fail('reader_state', 'Cannot open records session');
      busy = true;
      try {
        data = factory ? source() : source;
        acquired = active = true;
        spent = failed = false;
        return api;
      } finally { busy = false; }
    }
    function run(config, normalize) {
      if (busy || failed && active || active && spent && !reusable) fail('reader_state', 'Records session exhausted');
      const { validation, names, maxOutputBytes } = optionsFor(config, recordDefaults, normalize);
      const unsupported = preflight(validation, 'records');
      if (unsupported) return normalize ? normalized(unsupported, null) : unsupported;
      const p = normalize && projector(names, maxOutputBytes);
      if (p) p.charge(64);
      let output = normalize ? [] : null;
      const automatic = !active;
      if (automatic) open();
      let iterator, exhausted = false;
      busy = spent = true;
      try {
        if (!types.isProxy(data) && Array.isArray(data)) {
          if (data.length > validation.maxRows) limit('maxRows');
          return normalize ? normalizeRows(data, config, 'records') : records(data, validation, false);
        }
        // A borrowed iterator stays under caller control, even on early exit.
        iterator = data[Symbol.iterator]();
        let previous, error, interrupted = false;
        function pull(index, valid) {
          try {
            // Finalize before advancing. A producer can reuse its row object.
            if (!valid) output = null;
            if (index && output) {
              p.charge(8);
              output.push(p.value(root, previous));
            }
            previous = undefined;
            const item = iterator.next();
            if (item == null || typeof item !== 'object') fail('invalid_records', 'Expected iterator result');
            if (item.done) { exhausted = true; return { done: true }; }
            if (index >= Math.min(validation.maxRows, 0xffff_ffff)) limit('maxRows');
            previous = item.value;
            return { done: false, value: previous };
          } catch (cause) {
            // Preserve arbitrary producer exceptions across the N-API call.
            interrupted = true;
            error = cause;
            return { done: true };
          }
        }
        const report = records({ length: null }, validation, false, pull);
        if (interrupted) throw error;
        return normalize ? normalized(report, output) : report;
      } catch (error) {
        failed = true;
        // A supplied release callback owns the source itself. A separate
        // iterator created from it still needs closing on an aborted pass.
        if (factory && !exhausted && (!release || iterator !== data)) {
          try { iterator?.return?.(); } catch { /* preserve the original failure */ }
        }
        throw error;
      } finally {
        busy = false;
        if (automatic && failed) {
          try { close(); } catch { /* preserve the original failure */ }
        } else if (automatic) close();
      }
    }
    const api = Object.freeze({ open, close, validate: config => run(config, false),
      normalize: config => run(config, true),
      checkSupport: config => support('records', config, false),
      estimateWorkspace: config => support('records', config, true) });
    return api;
  }

  return {
    readRecords, normalized, projector, root, bindColumns,
    validateColumns: (input, config) => columns(input, config, false),
    normalizeColumns: (input, config) => columns(input, config, true),
    normalizeRecord: (input, config) => normalizeRows(input, config, 'record'),
    normalizeRecords: (input, config) => normalizeRows(input, config, 'records'),
    normalizeJson: (input, config) => normalizeRows(input, config, 'json'),
  };
}

module.exports = { readers };
