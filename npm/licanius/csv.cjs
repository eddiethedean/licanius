'use strict';

const { types } = require('node:util');
const { lexical, configure, progress } = require('./csv-options.cjs');
const { Readable } = require('node:stream');
const fs = require('node:fs/promises');
const { setImmediate: nextTurn, setTimeout: timerTurn } = require('node:timers/promises');

function csv({ reader, plan, invoke, nativeFailure, immutable, immutableIssue, bytes, settings, ErrorType, inspect, records, recordDefaults }) {
  const { root, bindColumns, projector, normalized } = reader();
  const embedded = plan.embedded();
  const dataset = inspect().dataset_rules?.length;
  const invalid = () => { throw new ErrorType('invalid_options', 'Invalid CSV settings', 'InvalidOptionError'); };
  function prepare(config, action) {
    const inspecting = action === undefined;
    const opts = settings(config, {
      ...recordDefaults, ...lexical, header: true, nullTokens: [], headerTrim: false,
      headerMap: undefined, columnNullTokens: undefined, columnFormats: undefined,
      ...(inspecting || ['filter_rows','events','batches'].includes(action) ? { names: undefined, maxRowOutputBytes: undefined } : {}),
      ...(inspecting || action === 'filter_rows' ? { includeSourcePosition: false } : {}),
      ...(inspecting || ['events','invalid_rows'].includes(action) ? { includeRaw: false, maxRowErrors: undefined } : {}),
      ...(inspecting || action === 'batches' ? { batchRows: undefined, maxBatchOutputBytes: undefined } : {}),
      ...(inspecting ? { operation: 'validate' } : {}),
      ...(inspecting || action === 'normalize' ? { names: undefined, maxOutputBytes: undefined } : {}),
    });
    const operation = action ?? opts.operation;
    opts.typed = ['filter_rows', 'invalid_rows', 'events', 'batches'].includes(operation);
    opts.filter = operation === 'filter' || operation === 'invalid_csv';
    opts.reject = operation === 'invalid_rows' || operation === 'invalid_csv';
    opts.events = ['invalid_rows', 'events'].includes(operation);
    opts.localCap = opts.events ? opts.maxRowErrors ?? 1 : 0;
    opts.normalize = operation === 'normalize';
    opts.maxRows ??= opts.normalize ? 1_000_000 : Number.MAX_SAFE_INTEGER;
    if (!opts.normalize && opts.maxOutputBytes !== undefined) invalid();
    if ((!opts.typed || opts.reject) && opts.maxRowOutputBytes !== undefined) invalid();
    if (!opts.normalize && (!opts.typed || opts.reject) && opts.names !== undefined) invalid();
    if (operation === 'batches') {
      if (inspecting) opts.batchRows ??= 1;
      opts.maxBatchOutputBytes ??= 256 * 1024 ** 2;
      if (!opts.batchRows || !opts.maxBatchOutputBytes) invalid();
    } else if (opts.batchRows !== undefined || opts.maxBatchOutputBytes !== undefined) invalid();
    if (!opts.events && (opts.maxRowErrors !== undefined || opts.includeRaw)) invalid();
    if (opts.includeSourcePosition && operation !== 'filter_rows') invalid();
    configure(opts, root, invalid);
    const unbound = root.fields.find(f => ['struct', 'list'].includes(f.type.kind) && f.format !== 'json');
    const reason = invoke(() => plan.preflightRows(opts, false));
    const blocked = invoke(() => plan.csvBlocked(unbound?.name));
    let feature;
    if (operation === 'check_schema') feature = 'schema_check_route';
    else if (dataset) feature = opts.filter || opts.typed ? 'filter_dataset_rules' : 'ordered_dataset';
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
      ...unsupported.unsupported, operation: opts.filter || opts.typed ? 'validate' : opts.operation,
    }) });
    if (!estimate) return Object.freeze({ supported: true, reason: null });
    if (embedded) return Object.freeze({ supported: true, estimate: 'unknown',
      requiredBytes: null, categories: Object.freeze([]) });
    const requiredBytes = invoke(() => plan.estimateCsv(opts));
    return Object.freeze({ supported: true, estimate: 'exact', requiredBytes,
      categories: Object.freeze([Object.freeze({ name: 'csv', bytes: requiredBytes })]) });
  }

  function run(source, config, operation) {
    const sync = types.isUint8Array(source);
    // Snapshot settings immediately, including on the Promise routes.
    if (!sync && (operation === 'validate' || operation === 'normalize')) {
      return (async () => execute(source, config, operation, false))();
    }
    return execute(source, config, operation, sync);
  }

  function execute(source, config, operation, sync) {
    const { opts, unsupported } = prepare(config, operation);
    const { filter, typed, normalize, signal } = opts;
    const streaming = filter || typed;
    if (typed) signal?.throwIfAborted();
    if (unsupported) {
      if (streaming) unsupported.raiseForErrors();
      return normalize ? normalized(unsupported, null) : unsupported;
    }
    const cursor = invoke(() => plan.startCsv(opts));
    const primitiveRow = typed && !opts.events && !opts.includeSourcePosition && !opts.batchRows && !embedded && root.fields.every(
      f => /^(?:u?int(?:8|16|32|64)|float(?:32|64)|bool|utf8)$/.test(f.type.kind)
    ) && projector(opts.names, opts.maxRowOutputBytes ?? 256 * 1024 ** 2, 'maxRowOutputBytes').primitiveRows(root, opts);
    let output = normalize ? [] : null;
    const p = normalize && projector(opts.names, opts.maxOutputBytes ?? 256 * 1024 ** 2);
    if (p) p.charge(64);
    let bindings, metadata, atLimit = false;
    const nested = { errors: [], errorCount: 0n, skipped: 0n, peak: 0 };
    const validation = embedded && {
      maxErrors: Math.max(opts.maxErrors, opts.localCap), coerce: opts.coerce, maxRows: 1, summarize: false,
      memoryBudgetBytes: opts.memoryBudgetBytes - invoke(() => plan.estimateCsv(opts)),
    };

    if (embedded && invoke(() => plan.estimateRows(validation, false)) > validation.memoryBudgetBytes) {
      throw new ErrorType('memory_budget', 'Insufficient embedded row workspace', 'MemoryBudgetError');
    }

    function bind(names) {
      if (opts.headerTrim) names = names.map(name => {
        let start = 0, end = name.length;
        while (start < end && (name[start] === ' ' || name[start] === '\t')) start++;
        while (end > start && (name[end - 1] === ' ' || name[end - 1] === '\t')) end--;
        return name.slice(start, end);
      });
      if (opts.headerMap.size) {
        const seen = new Set(names);
        for (const key of opts.headerMap.keys()) if (!seen.has(key)) invalid();
        names = names.map(n => opts.headerMap.get(n) ?? n);
      }
      const columns = new Map(), duplicates = [];
      for (const [i, name] of names.entries()) {
        if (columns.has(name)) duplicates.push([name, i]);
        else columns.set(name, i);
      }
      const result = bindColumns([...columns.keys()], columns, opts, duplicates);
      if (result.count) {
        metadata = immutable({ ...cursor.report(), stage: 'metadata', errors: result.errors,
          errorCount: result.count, failureSummary: opts.summarize ? result.groups : null }, 0, 'csv');
        if (streaming) metadata.raiseForErrors();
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
      nested.local = { errorCount: 0n, errors: [] };
      if (report.valid && !extra) return true;
      const index = cursor.report().rowsExamined - 1n;
      nested.skipped++;
      nested.local.errorCount = report.errorCount + BigInt(extra);
      nested.errorCount += nested.local.errorCount;
      const issues = report.errors.map(issue => Object.freeze({ ...issue, row: index }));
      if (extra && BigInt(issues.length) === report.errorCount) issues.push(immutableIssue({
        row: index, code: 'extra_field', scope: 'row', path: [], pathTruncated: false,
      }));
      for (const issue of issues) {
        if (nested.errors.length < opts.maxErrors) nested.errors.push(issue);
        if (nested.local.errors.length < opts.localCap) nested.local.errors.push(issue);
      }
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
        if (primitiveRow && bindings) {
          // Put this window at the end so native code can locate the
          // unread suffix by length. Only the final flush passes zero.
          const { scratch, read } = primitiveRow;
          scratch.set(new Uint8Array(buffer, offset + used, size), scratch.length - size);
          let remaining = size;
          do {
            const consumed = invoke(() => cursor.typedRow(scratch, remaining));
            if (consumed < 0) break;
            remaining -= consumed;
            yield read();
          } while (remaining);
          used += size;
          if (eof) break;
          continue;
        }
        const step = invoke(() => cursor.feed(offset + used, size, buffer, eof));
        used += step.consumed;
        atLimit = step.atLimit;
        let valid = true;
        if (step.header) bind(step.header);
        for (const values of step.records) {
          if (embedded) valid = checkEmbedded(values, step.extra);
          if (typed) {
            const local = opts.events ? (embedded ? nested.local : immutable(cursor.local(), 0, 'csv')) : null;
            if (local) valid = local.errorCount === 0n;
            if ((valid && opts.reject) || (!valid && !opts.events)) continue;
            let value, cost;
            if (valid) {
              const limit = opts.maxRowOutputBytes ?? 256 * 1024 ** 2;
              const row = projector(opts.names, limit, 'maxRowOutputBytes');
              let i = 0;
              value = row.object(root, field => row.fieldValue(field, values[embedded ? bindings[i++][1] : i++]));
              cost = limit - row.remaining();
            }
            if (opts.events || opts.includeSourcePosition) {
              const [rowIndex, start, end] = cursor.location();
              const event = { kind: valid ? 'accepted' : 'rejected', rowIndex, start, end };
              if (valid) event.row = value;
              else Object.assign(event, { errorCount: local.errorCount, errors: Object.freeze(local.errors),
                truncated: local.errorCount > BigInt(local.errors.length) });
              if (opts.includeRaw) event.rawBytes = cursor.raw();
              yield Object.freeze(event);
            } else yield opts.batchRows ? [value, cost] : value;
          } else if (output && valid) {
            p.charge(8);
            let i = 0;
            output.push(p.object(root, field => p.fieldValue(field, values[embedded ? bindings[i++][1] : i++])));
          }
        }
        if (step.invalid || !valid) output = null;
        if (step.accepted && (step.header || !embedded || valid !== opts.reject)) yield step.accepted;
        if (step.failure) throw nativeFailure(step.failure);
        // A header completed by EOF pauses for binding. Resume the flush
        // so the scanner can enforce any required post-header rows.
        if (eof && !step.header) break;
      }
      if (primitiveRow && bindings) atLimit = cursor.atLimit();
    }
    function finish() {
      const raw = invoke(() => cursor.report());
      if (embedded) {
        raw.managedBytes += nested.peak;
        raw.errors = nested.errors;
        raw.errorCount = nested.errorCount;
      }
      const report = metadata ?? immutable(raw, 0, 'csv');
      return normalize ? normalized(report, output) : report;
    }
    const empty = Buffer.alloc(0);
    if (sync && !streaming) {
      for (const _ of feed(source, false)) { /* no forwarding */ }
      for (const _ of feed(empty, true)) { /* flush */ }
      return finish();
    }
    let stream, result;
    const totals = { report: null, rowsSkipped: null, blankRowsSkipped: null, cancelled: false };
    totals.snapshot = () => progress(cursor, embedded ? nested.skipped : undefined);
    function active() {
      signal?.throwIfAborted();
      return !totals.cancelled && !stream?.destroyed;
    }
    // Typed consumers advance the synchronous window directly. Byte
    // consumers still receive individual chunks with stream backpressure.
    function pieces(block, eof) {
      const window = feed(block, eof);
      return typed ? [window] : window;
    }
    async function* scan() {
      if (!active()) return;
      if (!metadata) {
        for await (const block of chunks(source, opts, () => atLimit, active, ErrorType, bytes)) {
          if (!active()) return;
          for (const piece of pieces(block ?? empty, block === null)) yield piece;
          if (metadata || !active()) break;
        }
      }
      if (!active()) return;
      result = finish();
      if (streaming) {
        totals.blankRowsSkipped = cursor.blanks();
        totals.report = result;
        totals.rowsSkipped = embedded ? nested.skipped : cursor.skipped();
      }
    }
    if (typed) {
      const rows = typedRows(scan(), signal, totals);
      return opts.batchRows ? batches(rows, opts, ErrorType) : rows;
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

// A paused iterator must release its producer on abort even if the consumer
// never requests another row. A pending pull can still delay return().
function typedRows(iterator, signal, totals) {
  // Only source pulls need an async generator. Drain the current window
  // one row per request and share a pending pull across concurrent nexts.
  let rows, pendingPull, pendingClose, delivered = 0;
  async function pull() {
    try {
      const step = await iterator.next();
      if (step.done) detach();
      else if (!totals.cancelled) rows = step.value;
    } finally {
      pendingPull = null;
    }
  }
  function detach() {
    rows = null;
    signal?.removeEventListener('abort', abort);
    iterator = null;
    freezeProgress(totals);
    totals.release?.();
  }
  function close() {
    if (!iterator) return Promise.resolve({ done: true });
    totals.cancelled = true;
    return pendingClose ??= iterator.return().finally(detach);
  }
  function abort() { close().catch(() => {}); }
  signal?.addEventListener('abort', abort, { once: true });
  return {
    [Symbol.asyncIterator]() { return this; },
    get report() { return totals.report; },
    get progress() { return totals.snapshot(); },
    get rowsAccepted() { return totals.report ? this.progress.rowsAccepted : null; },
    get rowsRejected() { return totals.rowsSkipped; },
    get commentsSkipped() { return totals.report ? this.progress.commentsSkipped : null; },
    get rowsSkippedAfterHeader() { return totals.report ? this.progress.rowsSkippedAfterHeader : null; },
    get rowsSkipped() { return totals.rowsSkipped; },
    get blankRowsSkipped() { return totals.blankRowsSkipped; },
    return: close,
    async next() {
      if (totals.report) return { done: true };
      if (delivered && delivered % 256 === 0) await nextTurn();
      try {
        for (;;) {
          signal?.throwIfAborted();
          if (!iterator || totals.cancelled) return { done: true };
          if (rows) {
            const step = rows.next();
            if (!step.done) {
              delivered++;
              return step;
            }
            rows = null;
          }
          await (pendingPull ??= pull());
        }
      } catch (error) {
        // Preserve the scan error if producer cleanup also fails.
        await close().catch(() => {});
        throw error;
      }
    },
  };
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
  stream.once('close', () => { iterator = null; freezeProgress(totals); });
  let complete = false;
  stream.once('end', () => { complete = !stream.destroyed; });
  Object.defineProperties(stream, {
    report: { get: () => complete ? totals.report : null },
    progress: { get: () => totals.snapshot() },
    rowsAccepted: { get: () => complete ? totals.snapshot().rowsAccepted : null },
    rowsRejected: { get: () => complete ? totals.rowsSkipped : null },
    commentsSkipped: { get: () => complete ? totals.snapshot().commentsSkipped : null },
    rowsSkippedAfterHeader: { get: () => complete ? totals.snapshot().rowsSkippedAfterHeader : null },
    blankRowsSkipped: { get: () => complete ? totals.blankRowsSkipped : null },
    rowsSkipped: { get: () => complete ? totals.rowsSkipped : null },
  });
  return stream;
}

// An arbitrarily large producer chunk may yield no rows or bytes. Bound the
// work between event-loop turns even when the consumer has nothing to drain.
async function* chunks(source, { chunkBytes, signal }, atLimit, active, ErrorType, bytes, pathSource) {
  // Yield after at most 256 scanner windows or 256 KiB, whichever comes first.
  const turnBytes = Math.min(256 * chunkBytes, 256 * 1024);
  let remaining = turnBytes;
  async function* windows([offset, length, buffer]) {
    for (let used = 0; used < length;) {
      if (!remaining) {
        await nextTurn();
        if (!active()) return;
        remaining = turnBytes;
      }
      const size = Math.min(length - used, remaining);
      remaining -= size;
      yield new Uint8Array(buffer, offset + used, size);
      used += size;
    }
  }
  if (types.isUint8Array(source)) {
    yield* windows(bytes(source));
    yield null;
    return;
  }
  let file, iterator, done = false, failed = false, producerFailure;
  function producerError(cause) {
    const error = new ErrorType('producer', 'CSV source failed', 'ProducerError');
    Object.defineProperty(error, 'cause', { value: cause, writable: true, configurable: true });
    return error;
  }
  try {
    const iterate = pathSource ? undefined : source?.[Symbol.asyncIterator];
    const usePath = pathSource ?? (!iterate && source != null && Object.hasOwn(source, 'path'));
    const path = usePath ? source.path : undefined;
    if (typeof path === 'string') {
      file = await fs.open(path, 'r');
      const block = Buffer.alloc(chunkBytes);
      while (active()) {
        const { bytesRead } = await file.read(block, 0, atLimit() ? 1 : chunkBytes, null);
        if (!bytesRead || !active()) break;
        // The file read already yielded to the event loop.
        remaining = turnBytes;
        if (bytesRead <= remaining) yield block.subarray(0, bytesRead);
        else yield* windows([block.byteOffset, bytesRead, block.buffer]);
      }
    } else {
      if (!iterate) throw new ErrorType('unsupported_input', 'Expected CSV bytes, path object or async iterable', 'UnsupportedInputError');
      iterator = Reflect.apply(iterate, source, []);
      let pulls = 0, timer;
      while (active()) {
        // Resolved producer promises can keep the scan in the microtask queue.
        // Let timer-driven aborts run before requesting another bounded group.
        if (!remaining || (pulls && pulls % 256 === 0)) {
          if (timer && pulls % 512 === 0) await timer;
          else await nextTurn();
          if (!active()) break;
          remaining = turnBytes;
        }
        const next = await iterator.next();
        pulls++;
        if (!active()) break;
        if (next.done) { done = true; break; }
        // setImmediate can run several times before a zero-delay timer is
        // due. Overlap the timer with processing this group of chunks.
        if (signal && pulls % 512 === 1) timer = timerTurn(0);
        const block = next.value;
        const view = bytes(block);
        if (view[1] > remaining) yield* windows(view);
        else if (view[1]) {
          remaining -= view[1];
          yield block;
        }
      }
    }
    // Flush the scanner before closing the file so a failed close cannot
    // mask a document error that only becomes decisive at EOF.
    if (active()) yield null;
  } catch (error) {
    failed = true;
    if (!active() || error instanceof ErrorType) throw error;
    producerFailure = producerError(error);
    throw producerFailure;
  } finally {
    try {
      if (file) await file.close();
      if (iterator && !done) await iterator.return?.();
    } catch (cleanup) {
      if (!failed) throw producerError(cleanup);
      // Preserve cancellation and existing library errors, and keep both
      // causes when a failed pull is followed by a failed release.
      if (producerFailure) {
        producerFailure.cause = new AggregateError([producerFailure.cause, cleanup], 'CSV read and cleanup failed');
      }
    }
  }
}

function freezeProgress(totals) {
  const last = totals.snapshot();
  totals.snapshot = () => last;
}

function batches(rows, opts, ErrorType) {
  let complete = false, cancelled = false;
  async function* groups() {
    let batch = [], used = 64;
    for await (const [row, cost] of rows) {
      if (cancelled) return;
      if (72 + cost > opts.maxBatchOutputBytes) {
        const error = new ErrorType('limit_exceeded', 'maxBatchOutputBytes exceeded', 'LimitExceededError');
        error.limitName = 'maxBatchOutputBytes';
        throw error;
      }
      if (used + 8 + cost > opts.maxBatchOutputBytes) {
        yield batch;
        opts.signal?.throwIfAborted();
        batch = [];
        used = 64;
      }
      batch.push(row);
      used += cost + 8;
      if (batch.length === opts.batchRows) {
        yield batch;
        batch = [];
        used = 64;
      }
    }
    if (cancelled) return;
    opts.signal?.throwIfAborted();
    if (batch.length) yield batch;
    opts.signal?.throwIfAborted();
    complete = !cancelled;
  }
  const iterator = groups();
  const close = iterator.return.bind(iterator);
  iterator.return = async () => {
    cancelled = true;
    try { await rows.return(); } finally { await close(); }
    return { done: true };
  };
  Object.defineProperty(iterator, 'progress', { get: () => rows.progress });
  for (const key of ['report','rowsAccepted','rowsRejected','rowsSkipped','blankRowsSkipped','commentsSkipped','rowsSkippedAfterHeader']) {
    Object.defineProperty(iterator, key, { get: () => complete ? rows[key] : null });
  }
  return iterator;
}

module.exports = { csv, chunks, typedRows };
