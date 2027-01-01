'use strict';

const { types } = require('node:util');
const { configure, lexical, progress } = require('./csv-options.cjs');
const { chunks, typedRows } = require('./csv.cjs');

module.exports = function helpers({ native, invoke, bytes, settings, ErrorType }) {
  const invalid = () => { throw new ErrorType('invalid_options', 'Invalid CSV settings', 'InvalidOptionError'); };
  function sniff(sample) {
    const args = bytes(sample);
    const guesses = invoke(() => native().sniffCsv(...args));
    const candidates = Object.freeze([...new Set(guesses.map(g => g.delimiter))]);
    const agreed = key => guesses.every(g => g[key] === guesses[0][key]) ? guesses[0]?.[key] ?? null : null;
    return Object.freeze({ candidates, inconclusive: candidates.length !== 1, records: guesses[0]?.records ?? 0,
      delimiter: agreed('delimiter'), quoteChar: agreed('quoteChar'), escapeChar: agreed('escapeChar') });
  }

  function options(config, preview) {
    const opts = settings(config, { ...lexical, header: false, memoryBudgetBytes: 64 * 1024 ** 2,
      ...(preview ? { rows: undefined, maxOutputBytes: 256 * 1024 ** 2 } : {}) });
    if (typeof opts.header !== 'boolean') invalid();
    opts.maxRows ??= Number.MAX_SAFE_INTEGER;
    if (preview && (opts.rows === undefined || opts.rows > opts.maxRows)) invalid();
    Object.assign(opts, { maxErrors: 0, coerce: false, summarize: false, filter: false, typed: false,
      normalize: false, nullTokens: [], localCap: 0, events: false, reject: false });
    configure(opts, null, invalid);
    return opts;
  }

  function strings(source, opts) {
    const { signal } = opts;
    signal?.throwIfAborted();
    // Snapshot the route without reading path or iterator getters. A byte
    // view or async iterable takes precedence over incidental path metadata.
    const view = types.isUint8Array(source);
    const file = !view && source != null && Object.hasOwn(source, 'path') && !(Symbol.asyncIterator in Object(source));
    let cursor = invoke(() => new (native().CsvStrings)(opts, opts.header, file));
    const state = {
      snapshot: () => progress(cursor),
      cancelled: false,
      release() {
        // Keep the final location available without retaining the scanner
        // or the producer through the public getters after close.
        lastLocation();
        cursor = source = null;
      },
    };
    let header = null, location = null;
    function lastLocation() {
      if (location === undefined) {
        const [rowIndex, start, end] = cursor.location();
        location = Object.freeze({ rowIndex, start, end });
      }
      return location;
    }
    function* feed(block, scratch, words) {
      const [offset, length, buffer] = bytes(block);
      let used = 0;
      do {
        const size = Math.min(length - used, opts.chunkBytes);
        // One bounded input window at the end. The prefix holds a single
        // row's width, byte lengths and decoded UTF-8, including empty cells.
        scratch.set(new Uint8Array(buffer, offset + used, size), scratch.length - size);
        let remaining = size;
        do {
          const consumed = invoke(() => cursor.feed(scratch, remaining));
          if (consumed < 0) break;
          remaining -= consumed;
          const width = words[0];
          const fields = new Array(width);
          let start = (width + 1) * 8;
          for (let i = 0; i < width; i++) {
            const end = start + words[i + 1];
            fields[i] = end === start ? '' : scratch.toString('utf8', start, end);
            start = end;
          }
          if (opts.header && !header) header = fields;
          else {
            location = undefined;
            yield fields;
          }
        } while (remaining);
        used += size;
      } while (used < length);
    }
    const active = () => !state.cancelled && !signal?.aborted;
    async function* windows() {
      const scratch = Buffer.alloc((opts.maxFields + 1) * 8 + opts.maxRecordBytes + opts.chunkBytes);
      const words = new Float64Array(scratch.buffer, 0, opts.maxFields + 1);
      if (view) {
        if (bytes(source)[1]) yield feed(source, scratch, words);
      } else {
        for await (const block of chunks(source, opts.chunkBytes, () => cursor.atLimit(), active, ErrorType, signal, file)) {
          if (!active()) return;
          if (bytes(block)[1]) yield feed(block, scratch, words);
        }
      }
      if (active()) yield feed(Buffer.alloc(0), scratch, words);
    }
    return Object.defineProperties(typedRows(windows(), signal, state), {
      header: { get: () => header }, location: { get: lastLocation },
    });
  }

  async function preview(source, config) {
    const opts = options(config, true);
    const rows = [], locations = [];
    let remaining = opts.maxOutputBytes, eof = false;
    function charge(n) {
      if (n > remaining) {
        const error = new ErrorType('limit_exceeded', 'maxOutputBytes exceeded', 'LimitExceededError');
        error.limitName = 'maxOutputBytes';
        throw error;
      }
      remaining -= n;
    }
    function cost(fields) { return fields.reduce((n, f) => n + 72 + Buffer.byteLength(f), 64); }
    charge(64);
    const stream = strings(source, opts);
    try {
      while (rows.length < opts.rows) {
        const item = await stream.next();
        if (!rows.length && stream.header) charge(cost(stream.header));
        if (item.done) { eof = true; break; }
        charge(104 + cost(item.value));
        rows.push(item.value);
        locations.push(stream.location);
      }
      return { header: stream.header, rows, locations, eof };
    } finally {
      await stream.return();
    }
  }
  return Object.freeze({ sniff, preview, openRows: (source, config) => strings(source, options(config, false)),
    CSV: Object.freeze({ delimiter: ',' }), TSV: Object.freeze({ delimiter: '\t' }) });
};
