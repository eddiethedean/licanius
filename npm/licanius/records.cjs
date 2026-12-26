'use strict';

const { types } = require('node:util');

const exactTokens = new WeakMap();
const maxMembers = 4096;
const maxPayload = 1_048_576;
const maxDepth = 32;
const minInt64 = -(1n << 63n);
const maxUInt64 = (1n << 64n) - 1n;

const array = value => !types.isProxy(value) && Array.isArray(value)
  && Object.getPrototypeOf(value) === Array.prototype;

function validateRecords(plan, options, input, single, bytes, ErrorType, invoke, rowAt) {
  const fail = message => new ErrorType('invalid_records', message, 'RecordInputError');
  const exceeds = message => new ErrorType('limit_exceeded', message, 'LimitExceededError');
  const rows = single ? [input] : input;
  if (!rowAt && !array(rows)) throw fail('Expected a plain JavaScript array of records');

  function slot(source, index) {
    const property = Object.getOwnPropertyDescriptor(source, index);
    if (!property || !Object.hasOwn(property, 'value')) {
      throw fail('Expected a dense array of own data elements');
    }
    return property.value;
  }

  // General descriptors are private to the call and carry only inert values.
  function snapshot(row) {
    let remaining = maxMembers;
    let payload = maxPayload;
    function charge(size) {
      payload -= size;
      if (payload < 0) throw exceeds('Record payload exceeds 1048576 bytes');
    }
    function copy(value, depth) {
      if (--remaining < 0 || depth > maxDepth) throw exceeds('Record exceeds its member or depth limit');
      if (typeof value === 'string') {
        charge(Buffer.byteLength(value));
        return value.isWellFormed() ? value : [2];
      }
      if (typeof value === 'bigint') {
        return value < minInt64 || value > maxUInt64 ? [3] : value;
      }
      if (value === null || typeof value === 'number' || typeof value === 'boolean') return value;
      if (types.isProxy(value)) throw fail('Proxy values are unsupported');
      if (types.isUint8Array(value)) {
        const [, length] = bytes(value);
        charge(length);
        return [4, value];
      }
      const exact = exactTokens.get(value);
      if (exact) {
        charge(Buffer.byteLength(exact[2]));
        return exact;
      }
      if (array(value)) {
        if (value.length > remaining) throw exceeds('Record exceeds its member limit');
        const items = [0];
        for (let i = 0; i < value.length; i++) items.push(copy(slot(value, i), depth + 1));
        return items;
      }
      if (typeof value !== 'object' || ![Object.prototype, null].includes(Object.getPrototypeOf(value))) {
        return undefined;
      }
      const keys = Object.getOwnPropertyNames(value);
      const symbols = Object.getOwnPropertySymbols(value).length;
      if (keys.length + symbols > remaining) throw exceeds('Record exceeds its member limit');
      const entries = [1];
      for (const key of keys) {
        const property = Object.getOwnPropertyDescriptor(value, key);
        if (!key.isWellFormed() || !property.enumerable
          || !Object.hasOwn(property, 'value')) {
          throw fail('Expected enumerable string keys and own data properties');
        }
        charge(Buffer.byteLength(key));
        entries.push(key, copy(property.value, depth + 1));
      }
      if (symbols) throw fail('Expected enumerable string keys and own data properties');
      return entries;
    }
    return copy(row, 1);
  }

  // Fixed-width records can cross the native boundary in one reusable
  // 64 KiB buffer. Each cell carries its original JS type and value.
  // The native plan only supplies distinct, bounded primary keys. Count
  // every own key and require an enumerable data descriptor for each.
  let keys;
  let cells;
  function pack(row, start) {
    if (row === null || typeof row !== 'object' || types.isProxy(row)
      || Array.isArray(row) || types.isUint8Array(row)) return false;
    const proto = Object.getPrototypeOf(row);
    if ((proto !== Object.prototype && proto !== null)
      || Object.getOwnPropertyNames(row).length !== keys.length
      || Object.getOwnPropertySymbols(row).length !== 0) return false;
    for (let i = 0; i < keys.length; i++) {
      const property = Object.getOwnPropertyDescriptor(row, keys[i]);
      if (!property?.enumerable || !Object.hasOwn(property, 'value')) return false;
      const value = property.value;
      if (typeof value === 'number') {
        cells[start++] = 0;
        cells[start++] = value;
      } else if (typeof value === 'boolean') {
        cells[start++] = 1;
        cells[start++] = value ? 1 : 0;
      } else if (value === null) {
        cells[start++] = 2;
        cells[start++] = 0;
      } else {
        return false;
      }
    }
    return true;
  }

  const length = rows.length;
  let scan;
  function next(index, countOnly, valid) {
    if (length === null) {
      const item = rowAt(index, valid);
      return item.done ? [10] : snapshot(item.value);
    }
    if (rowAt) return snapshot(rowAt(index));
    // The first callback runs after the native count and workspace checks.
    if (!options.coerce && index === 0 && (length > 1 || options.trusted)) {
      if (options.trusted && !options.summarize) {
        scan = require('./trusted.cjs').scanner(plan, { maxMembers, maxDepth, maxPayload });
      }
      if (!scan) keys = plan.recordKeys();
      if (keys) cells = new Float64Array(Math.min(8192, length * keys.length * 2));
    }
    if (scan) {
      const run = scan(rows, index, length, countOnly);
      // Resume the generated loop immediately after this exceptional row.
      return run ?? snapshot(slot(rows, index));
    }
    const first = slot(rows, index);
    if (!keys || !pack(first, 0)) return snapshot(first);
    const width = keys.length * 2;
    let used = width;
    while (++index < length && used + width <= cells.length) {
      if (!pack(slot(rows, index), used)) break;
      used += width;
    }
    return [5, cells.subarray(0, used)];
  }

  return invoke(() => plan.validateRecords(options, length, options.trusted, next));
}

module.exports = { exactTokens, validateRecords };
