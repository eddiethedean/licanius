'use strict';

const { types } = require('node:util');
const { Readable } = require('node:stream');
const { open } = require('node:fs/promises');

function csv({ reader, plan, invoke, nativeFailure, immutable, bytes, settings, ErrorType, inspect, records, recordDefaults }) {
  const { root, bindColumns, projector, normalized } = reader();
  const embedded = plan.embedded();
  const dataset = inspect().dataset_rules?.length;
  const invalid = () => { throw new ErrorType('invalid_options', 'Invalid CSV settings', 'InvalidOptionError'); };
  function snapshot(array) {
    if (!Array.isArray(array) || types.isProxy(array)) invalid();
    const result = [];
    for (let i = 0; i < array.length; i++) {
      const value = Object.getOwnPropertyDescriptor(array, i)?.value;
      if (typeof value !== 'string' || !value.isWellFormed()) invalid();
      result.push(value);
    }
    return result;
  }

  function prepare(config, action) {
    const inspecting = action === undefined;
    const opts = settings(config, {
      ...recordDefaults, maxRows: undefined, chunkBytes: 65536, maxRecordBytes: 65536, maxFields: 4096,
      header: true, nullTokens: [], delimiter: ',', signal: undefined,
      ...(inspecting ? { operation: 'validate' } : {}),
      ...(inspecting || action === 'normalize' ? { names: undefined, maxOutputBytes: undefined } : {}),
    });
    const operation = action ?? opts.operation;
    opts.filter = operation === 'filter';
    opts.normalize = operation === 'normalize';
    opts.maxRows ??= opts.normalize ? 1_000_000 : Number.MAX_SAFE_INTEGER;
    if (!opts.normalize && (opts.names !== undefined || opts.maxOutputBytes !== undefined)) invalid();
    if (opts.signal !== undefined && !(opts.signal instanceof AbortSignal)) invalid();
    if (typeof opts.delimiter !== 'string' || opts.delimiter.length !== 1
        || opts.delimiter.charCodeAt(0) > 127 || /["\r\n]/.test(opts.delimiter)
        || !opts.chunkBytes || !opts.maxRecordBytes || !opts.maxFields) invalid();
    if (opts.header !== true) {
      opts.header = snapshot(opts.header);
      if (!opts.header.length || opts.header.length > opts.maxFields) invalid();
    }
    opts.nullTokens = snapshot(opts.nullTokens);
    const unbound = root.fields.find(f => ['struct', 'list'].includes(f.type.kind) && f.format !== 'json');
    const reason = invoke(() => plan.preflightRows(opts, false));
    const blocked = invoke(() => plan.csvBlocked(unbound?.name));
    let feature;
    if (operation === 'check_schema') feature = 'schema_check_route';
    else if (dataset) feature = opts.filter ? 'filter_dataset_rules' : 'ordered_dataset';
    else if (opts.filter && opts.header !== true) feature = 'filter_header';
    if (feature || blocked || reason) {
      const raw = feature ? { rowsExamined: 0n, managedBytes: 0, effectiveWorkers: 0, errors: [],
        unsupported: { feature, path: [], pathTruncated: false } } : blocked ?? reason;
      return { opts, unsupported: immutable(raw, 0, 'csv') };
    }
    return { opts };
  }

  function support(config, estimate) {
    const { opts, unsupported } = prepare(config);
    if (unsupported) return Object.freeze({ supported: false, reason: Object.freeze({
      ...unsupported.unsupported, operation: opts.filter ? 'validate' : opts.operation,
    }) });
    if (!estimate) return Object.freeze({ supported: true, reason: null });
    if (embedded) return Object.freeze({ supported: true, estimate: 'unknown',
      requiredBytes: null, categories: Object.freeze([]) });
    const requiredBytes = invoke(() => plan.estimateCsv(opts));
    return Object.freeze({ supported: true, estimate: 'exact', requiredBytes,
      categories: Object.freeze([Object.freeze({ name: 'csv', bytes: requiredBytes })]) });
  }

  function run(source, config, operation) {
    const { opts, unsupported } = prepare(config, operation);
    const sync = types.isUint8Array(source);
    const { filter, normalize, signal } = opts;
    if (unsupported) {
      if (filter) unsupported.raiseForErrors();
      const result = normalize ? normalized(unsupported, null) : unsupported;
      return sync ? result : Promise.resolve(result);
    }
    const cursor = invoke(() => plan.startCsv(opts));
    let output = normalize ? [] : null;
    const p = normalize && projector(opts.names, opts.maxOutputBytes ?? 256 * 1024 ** 2);
    if (p) p.charge(64);
    let bindings, metadata, atLimit = false;
    const nested = { errors: [], errorCount: 0n, skipped: 0n, peak: 0 };
    const validation = embedded && {
      maxErrors: opts.maxErrors, coerce: opts.coerce, maxRows: 1, summarize: false,
      memoryBudgetBytes: opts.memoryBudgetBytes - invoke(() => plan.estimateCsv(opts)),
    };

    if (embedded && invoke(() => plan.estimateRows(validation, false)) > validation.memoryBudgetBytes) {
      throw new ErrorType('memory_budget', 'Insufficient embedded row workspace', 'MemoryBudgetError');
    }

    function bind(names) {
      const columns = new Map(), duplicates = [];
      for (const [i, name] of names.entries()) {
        if (columns.has(name)) duplicates.push([name, i]);
        else columns.set(name, i);
      }
      const result = bindColumns([...columns.keys()], columns, opts, duplicates);
      if (result.count) {
        metadata = immutable({ ...cursor.report(plan), stage: 'metadata', errors: result.errors,
          errorCount: result.count, failureSummary: opts.summarize ? result.groups : null }, 0, 'csv');
        if (filter) metadata.raiseForErrors();
        output = null;
        return;
      }
      bindings = result.bindings;
      atLimit = invoke(() => cursor.bind(bindings.map(pair => pair[1]), names.length));
    }
    if (opts.header !== true) bind(opts.header);

    function checkEmbedded(values, extra) {
      const row = Object.create(null);
      for (const [key, i] of bindings) if (i < values.length) row[key] = values[i];
      const report = records(row, validation, true);
      nested.peak = Math.max(nested.peak, report.managedBytes);
      if (report.valid && !extra) return true;
      const index = cursor.report(plan).rowsExamined - 1n;
      nested.skipped++;
      nested.errorCount += report.errorCount + BigInt(extra);
      for (const issue of report.errors) {
        if (nested.errors.length === opts.maxErrors) break;
        nested.errors.push({ ...issue, row: index });
      }
      if (extra && nested.errors.length < opts.maxErrors) nested.errors.push({
        row: index, code: 'extra_field', scope: 'row', path: [], pathTruncated: false,
      });
      return false;
    }

    // Each step stops on header, bounded projection batch, or forwarding window.
    // Never schedule a new pull until the generator has yielded all pending bytes.
    function* feed(block, eof) {
      const [offset, length, buffer] = bytes(block);
      let used = 0;
      while (!metadata && (used < length || eof)) {
        signal?.throwIfAborted();
        const size = Math.min(length - used, opts.chunkBytes);
        const step = invoke(() => cursor.feed(plan, offset + used, size, buffer, eof));
        used += step.consumed;
        atLimit = step.atLimit;
        let valid = true;
        if (step.header) bind(step.header);
        for (const values of step.records) {
          if (embedded) valid = checkEmbedded(values, step.extra);
          if (output && valid) {
            p.charge(8);
            let i = 0;
            output.push(p.object(root, field => p.fieldValue(field, values[embedded ? bindings[i++][1] : i++])));
          }
        }
        if (step.invalid || !valid) output = null;
        if (valid && step.accepted) yield step.accepted;
        if (step.failure) throw nativeFailure(step.failure);
        if (eof) break;
      }
    }
    function finish() {
      const raw = invoke(() => cursor.report(plan));
      if (embedded) {
        raw.managedBytes += nested.peak;
        raw.errors = nested.errors;
        raw.errorCount = nested.errorCount;
      }
      const report = metadata ?? immutable(raw, 0, 'csv');
      return normalize ? normalized(report, output) : report;
    }
    const empty = Buffer.alloc(0);
    if (sync && !filter) {
      for (const _ of feed(source, false)) { /* no forwarding */ }
      for (const _ of feed(empty, true)) { /* flush */ }
      return finish();
    }
    let stream, result;
    const totals = { report: null, rowsSkipped: null };
    function active() {
      signal?.throwIfAborted();
      return !stream?.destroyed;
    }
    async function* scan() {
      if (!active()) return;
      if (!metadata) {
        if (sync) yield* feed(source, false);
        else {
          for await (const block of chunks(source, opts.chunkBytes, () => atLimit, active, ErrorType)) {
            if (!active()) return;
            yield* feed(block, false);
            if (metadata || !active()) break;
          }
        }
        if (!active()) return;
        yield* feed(empty, true);
      }
      result = finish();
      if (filter) {
        totals.report = result;
        totals.rowsSkipped = embedded ? nested.skipped : cursor.skipped();
      }
    }
    if (!filter) return (async () => {
      for await (const _ of scan()) { /* drain validation */ }
      return result;
    })();
    stream = filteredStream(scan(), signal, totals);
    return stream;
  }
  return { support, run };
}

// Readable.from retains its iterator after close. Detach the entire scan,
// including an unstarted generator whose finally block would never run.
function filteredStream(iterator, signal, totals) {
  const stream = Readable.from({
    [Symbol.asyncIterator]() { return this; },
    next() { return iterator.next(); },
    return() { return iterator.return(); },
    throw(error) { return iterator.throw(error); },
  }, { objectMode: false, highWaterMark: 1, signal });
  stream.once('close', () => { iterator = null; });
  let complete = false;
  stream.once('end', () => { complete = !stream.destroyed; });
  Object.defineProperties(stream, {
    report: { get: () => complete ? totals.report : null },
    rowsSkipped: { get: () => complete ? totals.rowsSkipped : null },
  });
  return stream;
}

async function* chunks(source, size, atLimit, active, ErrorType) {
  let file, iterator, done = false;
  try {
    if (source && !source[Symbol.asyncIterator] && Object.hasOwn(source, 'path') && typeof source.path === 'string') {
      file = await open(source.path, 'r');
      const block = Buffer.alloc(size);
      while (active()) {
        const { bytesRead } = await file.read(block, 0, atLimit() ? 1 : size, null);
        if (!bytesRead || !active()) break;
        yield block.subarray(0, bytesRead);
      }
    } else {
      if (!source?.[Symbol.asyncIterator]) throw new ErrorType('unsupported_input', 'Expected CSV bytes, path object or async iterable', 'UnsupportedInputError');
      iterator = source[Symbol.asyncIterator]();
      while (active()) {
        const next = await iterator.next();
        if (!active()) break;
        if (next.done) { done = true; break; }
        yield next.value;
      }
    }
  } catch (error) {
    if (!active() || error instanceof ErrorType) throw error;
    throw new ErrorType('producer', 'CSV source failed', 'ProducerError');
  } finally {
    if (file) await file.close();
    if (iterator && !done) await iterator.return?.();
  }
}

module.exports = { csv };
