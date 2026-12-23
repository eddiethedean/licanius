'use strict';

const { types } = require('node:util');

const maxMembers = 4096;
const maxPayload = 1_048_576;
const maxDepth = 32;
const minInt64 = -(1n << 63n);
const maxUInt64 = (1n << 64n) - 1n;

const array = value => !types.isProxy(value) && Array.isArray(value)
  && Object.getPrototypeOf(value) === Array.prototype;

function validateRecords(plan, options, input, single, bytes, ErrorType, invoke) {
  const fail = message => new ErrorType('invalid_records', message, 'RecordInputError');
  const exceeds = message => new ErrorType('limit_exceeded', message, 'LimitExceededError');
  const rows = single ? [input] : input;
  if (!array(rows)) throw fail('Expected a plain JavaScript array of records');

  function slot(source, index) {
    const property = Object.getOwnPropertyDescriptor(source, index);
    if (!property || !Object.hasOwn(property, 'value')) {
      throw fail('Expected a dense array of own data elements');
    }
    return property.value;
  }

  // The native call requests one record at a time. Temporary array
  // descriptors are private to the call and carry only inert JS values.
  function snapshot(index) {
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
      if (array(value)) {
        if (value.length > remaining) throw exceeds('Record exceeds its member limit');
        const items = [0];
        for (let i = 0; i < value.length; i++) items.push(copy(slot(value, i), depth + 1));
        return items;
      }
      if (typeof value !== 'object' || ![Object.prototype, null].includes(Object.getPrototypeOf(value))) {
        return undefined;
      }
      const keys = Reflect.ownKeys(value);
      if (keys.length > remaining) throw exceeds('Record exceeds its member limit');
      const entries = [1];
      for (const key of keys) {
        const property = Object.getOwnPropertyDescriptor(value, key);
        if (typeof key !== 'string' || !key.isWellFormed() || !property.enumerable
          || !Object.hasOwn(property, 'value')) {
          throw fail('Expected enumerable string keys and own data properties');
        }
        charge(Buffer.byteLength(key));
        entries.push(key, copy(property.value, depth + 1));
      }
      return entries;
    }
    return copy(slot(rows, index), 1);
  }

  return invoke(() => plan.validateRecords(options, rows.length, snapshot));
}

module.exports = { validateRecords };
