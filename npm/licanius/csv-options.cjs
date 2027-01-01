'use strict';

const { types } = require('node:util');

const lexical = {
  chunkBytes: 65536, maxRecordBytes: 65536, maxFields: 4096, maxRows: undefined,
  delimiter: ',', signal: undefined, quoteChar: '"', escapeChar: null, doubleQuote: true,
  skipInitialSpace: false, allowBareCR: false, allowUtf8Bom: false, skipBlankLines: false,
  maxFieldBytes: undefined, comment: undefined, trim: 'none', skipRows: 0, skipRowsAfterHeader: 0,
  maxPreambleBytes: 1048576,
};

function configure(opts, root, invalid) {
  function text(value) {
    if (typeof value !== 'string' || !value.isWellFormed()) invalid();
    return value;
  }
  function tokens(array, unique = true) {
    if (!Array.isArray(array) || types.isProxy(array)) invalid();
    const out = [];
    for (let i = 0; i < array.length; i++) out.push(text(Object.getOwnPropertyDescriptor(array, i)?.value));
    if (unique && new Set(out).size !== out.length) invalid();
    return out;
  }
  function map(obj, convert) {
    const out = new Map();
    if (obj === undefined) return out;
    if (!obj || typeof obj !== 'object' || types.isProxy(obj)
        || ![null, Object.prototype].includes(Object.getPrototypeOf(obj))) invalid();
    for (const key of Reflect.ownKeys(obj)) {
      const property = Object.getOwnPropertyDescriptor(obj, key);
      if (!Object.hasOwn(property, 'value')) invalid();
      out.set(text(key), convert(property.value));
    }
    return out;
  }
  const controls = [opts.delimiter, ...[opts.quoteChar, opts.escapeChar].filter(c => c !== null)];
  if (opts.comment !== undefined) controls.push(opts.comment);
  if (controls.some(c => typeof c !== 'string' || c.length !== 1 || c.charCodeAt(0) > 127 || /[\r\n]/.test(c))
      || new Set(controls).size !== controls.length || (opts.skipInitialSpace && controls.includes(' '))
      || !opts.chunkBytes || !opts.maxRecordBytes || !opts.maxFields || opts.maxFieldBytes === 0
      || !['none', 'left', 'right', 'both'].includes(opts.trim)
      || (opts.signal !== undefined && !(opts.signal instanceof AbortSignal))) invalid();
  opts.bareCr = opts.allowBareCR;
  if (opts.trim === 'none') opts.trim = '';
  opts.quoteChar ??= undefined;
  opts.escapeChar ??= undefined;
  opts.columns = [];
  opts.importBytes = opts.localCap * 1024;
  if (!root) {
    if (!opts.header && opts.skipRowsAfterHeader) invalid();
    return;
  }
  opts.headerMap = map(opts.headerMap, text);
  if (new Set(opts.headerMap.values()).size !== opts.headerMap.size) invalid();
  for (const [k, v] of opts.headerMap) opts.importBytes += 256 + Buffer.byteLength(k) + Buffer.byteLength(v);
  if (opts.header !== true) {
    opts.header = tokens(opts.header, false);
    if (!opts.header.length || opts.header.length > opts.maxFields || opts.headerTrim
        || opts.headerMap.size || opts.skipRowsAfterHeader) invalid();
  }
  opts.nullTokens = tokens(opts.nullTokens, false);
  const nulls = map(opts.columnNullTokens, tokens);
  const formats = map(opts.columnFormats, o => map(o, v => v));
  for (const key of new Set([...nulls.keys(), ...formats.keys()])) {
    const field = root.fields.findIndex(f => f.name === key);
    if (field < 0) invalid();
    const col = { field, nulls: nulls.get(key), yes: [], no: [] };
    const format = formats.get(key);
    if (format) {
      const { kind, timezone } = root.fields[field].type;
      const only = (...keys) => [...format.keys()].every(k => keys.includes(k));
      if (!opts.coerce || !format.size) invalid();
      if (kind === 'bool' && only('trueValues', 'falseValues')) {
        col.yes = tokens(format.get('trueValues'));
        col.no = tokens(format.get('falseValues'));
        const falses = new Set(col.no);
        if (!col.yes.length || !col.no.length || col.yes.some(t => falses.has(t))
            || [...col.yes, ...col.no].some(t => [...t].length > 128)) invalid();
      } else if (/^(?:u?int|float|decimal)/.test(kind) && only('decimalPoint', 'thousands')) {
        const point = format.has('decimalPoint') ? format.get('decimalPoint') : '.';
        const group = format.get('thousands');
        if (!['.', ','].includes(point) || group === point ||
            ![undefined, '.', ',', "'", ' ', '_'].includes(group)) invalid();
        col.point = point.charCodeAt(0);
        col.group = group?.charCodeAt(0);
      } else if (['date32', 'timestamp'].includes(kind) && only('pattern')) {
        col.pattern = text(format.get('pattern'));
        if (!['DD/MM/YYYY', 'MM/DD/YYYY', 'YYYY-MM-DD'].includes(col.pattern.slice(0, 10))) invalid();
        const time = col.pattern.slice(10);
        if (kind === 'date32' ? time : !/^[T ]HH:mm:ss(?:\.S{1,9})?Z?$/.test(time)
            || time.endsWith('Z') !== (timezone === 'UTC')) invalid();
      } else invalid();
    }
    opts.columns.push(col);
    opts.importBytes += 1024;
    for (const s of [...(col.nulls ?? []), ...col.yes, ...col.no]) opts.importBytes += 64 + Buffer.byteLength(s);
  }
  if (!Number.isSafeInteger(opts.importBytes)) invalid();
}

function progress(cursor, rejected) {
  const [bytesProcessed, rowsExamined, skipped, commentsSkipped, rowsSkippedAfterHeader, blankRowsSkipped] = cursor.progress();
  const rowsRejected = rejected ?? skipped;
  return Object.freeze({ bytesProcessed, rowsExamined, rowsRejected, commentsSkipped, rowsSkippedAfterHeader,
    blankRowsSkipped, rowsAccepted: rowsExamined - rowsRejected - commentsSkipped - rowsSkippedAfterHeader - blankRowsSkipped });
}

module.exports = { lexical, configure, progress };
