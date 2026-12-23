'use strict';

const { types } = require('node:util');

const smallIntegers = ['int8', 'int16', 'int32', 'uint8', 'uint16', 'uint32'];
const integers = [...smallIntegers, 'int64', 'uint64'];
const floats = ['float32', 'float64'];
const textTypes = ['utf8', 'largeutf8'];
const binaryTypes = ['binary', 'largebinary'];
const lengths = ['minLength', 'maxLength', 'exactLength'];
const comparisons = ['eq', 'ne', 'gt', 'ge', 'lt', 'le', 'multipleOf'];
const byteLengths = ['minByteLength', 'maxByteLength', 'exactByteLength'];
const scalarTypes = [...integers, ...floats, ...textTypes, ...binaryTypes, 'bool'];

function encodeModel(name, fields, extra, limits, bytes, LicaniusError, modelFields) {
  function invalid(message) {
    throw new LicaniusError('invalid_contract', message, 'SchemaError');
  }

  function exceeded(option) {
    throw new LicaniusError('limit_exceeded', 'Model exceeds ' + option, 'LimitExceededError');
  }

  // Charge a lower bound on the generated JSON while expanding shared
  // descriptors. The native loader checks the exact encoded size and depth.
  let remaining = limits.maxArtifactBytes;
  let fieldCount = 0;
  const active = new Set();
  function charge(size) {
    remaining -= size;
    if (remaining < 0) exceeded('maxArtifactBytes');
  }

  function text(value) {
    if (typeof value !== 'string' || !value.isWellFormed()) invalid('Expected well-formed model text');
    charge(Buffer.byteLength(value));
    return value;
  }

  function keys(value) {
    if (!value || typeof value !== 'object' || types.isProxy(value)
      || ![null, Object.prototype].includes(Object.getPrototypeOf(value))) {
      invalid('Expected a plain model declaration');
    }
    return Reflect.ownKeys(value);
  }

  function read(object, key) {
    const descriptor = Object.getOwnPropertyDescriptor(object, key);
    if (typeof key !== 'string' || !descriptor?.enumerable || !Object.hasOwn(descriptor, 'value')) {
      invalid('Expected enumerable model data properties');
    }
    return descriptor.value;
  }

  function integer(value, unsigned = false) {
    if (typeof value !== 'bigint' || (unsigned ? BigInt.asUintN(64, value) : BigInt.asIntN(64, value)) !== value) {
      invalid('Expected an exact integer in the declared domain');
    }
    charge(24);
    return { kind: unsigned ? 'u64' : 'i64', value: String(value) };
  }

  function literal(kind, value) {
    if (smallIntegers.includes(kind)) {
      if (!Number.isSafeInteger(value)) invalid('Expected a safe integer');
      value = BigInt(value);
    }
    if (integers.includes(kind)) return integer(value, kind.startsWith('u'));
    if (floats.includes(kind)) {
      const single = kind === 'float32';
      if (!Number.isFinite(value) || (single && Math.fround(value) !== value)) {
        invalid('Expected an exactly representable finite float');
      }
      charge(32);
      const bits = Buffer.alloc(single ? 4 : 8);
      if (single) bits.writeFloatBE(value);
      else bits.writeDoubleBE(value);
      return { kind: single ? 'f32' : 'f64', value: bits.toString('hex') };
    }
    if (kind === 'bool' && typeof value === 'boolean') return value;
    if (textTypes.includes(kind)) return text(value);
    if (binaryTypes.includes(kind) && types.isUint8Array(value)) {
      const [offset, length, buffer] = bytes(value);
      charge(24 + length * 2);
      return { kind: 'binary', value: Buffer.from(buffer, offset, length).toString('hex') };
    }
    invalid('Invalid scalar literal');
  }

  function rule(type, key, value) {
    if (key.length > 16) invalid('Unknown field rule');
    const kind = key.replace(/[A-Z]/g, letter => '_' + letter.toLowerCase());
    if (key === 'oneOf' && scalarTypes.includes(type)) {
      if (types.isProxy(value) || !Array.isArray(value) || value.length < 1 || value.length > 4096
        || Reflect.ownKeys(value).length !== value.length + 1) invalid('Expected a dense membership array');
      const values = [];
      for (let index = 0; index < value.length; index++) {
        charge(1);
        values.push(literal(type, read(value, String(index))));
      }
      return { kind, values };
    }
    if ((integers.includes(type) || floats.includes(type)) && comparisons.includes(key)
      || (type === 'bool' && (key === 'eq' || key === 'ne'))) {
      return { kind, value: literal(type, value) };
    }
    if (textTypes.includes(type)) {
      if (key === 'pattern') return { kind, expr: text(value), mode: 'search' };
      if (key === 'notBlank' && value === true) return { kind };
      if (['startsWith', 'endsWith', 'contains'].includes(key)) return { kind, value: text(value) };
    }
    const sized = textTypes.includes(type) || binaryTypes.includes(type) || type === 'list';
    if ((sized && lengths.includes(key)) || (textTypes.includes(type) && byteLengths.includes(key))) {
      if (!Number.isSafeInteger(value) || value < 0) invalid('Expected a nonnegative integer length');
      return { kind, value: integer(BigInt(value)) };
    }
    invalid('Unknown or incompatible field rule');
  }

  function structure(source, depth, policy) {
    if (typeof source === 'function') source = modelFields(source);
    const names = keys(source);
    fieldCount += names.length;
    if (fieldCount > limits.maxFields) exceeded('maxFields');
    if (fieldCount > 4096) invalid('Too many expanded model fields');
    const fields = [];
    for (const key of names) {
      charge(80);
      fields.push({ name: text(key), alias: null, accept: [], allow_name: false,
        ...field(read(source, key), depth, true) });
    }
    return { kind: 'struct', extra: policy, fields, excluded: [] };
  }

  function field(source, depth, named) {
    if (depth > 16 || active.has(source)) invalid('Cyclic or excessively deep model');
    if (typeof source === 'function') source = { type: 'struct', fields: source };
    if (typeof source === 'string') source = { type: source };
    const properties = keys(source);
    const kind = read(source, 'type');
    const result = { type: { kind }, nullable: false, rules: [] };
    active.add(source);
    if (kind === 'struct') {
      result.type = structure(read(source, 'fields'), depth + 1, 'forbid');
    } else if (kind === 'list') {
      result.type.item = field(read(source, 'item'), depth + 1, false);
    } else if (!scalarTypes.includes(kind)) {
      invalid('Unknown model field type');
    }
    for (const key of properties) {
      if (key === 'type' || (kind === 'struct' && key === 'fields') || (kind === 'list' && key === 'item')) continue;
      const value = read(source, key);
      if (key === 'nullable' && typeof value === 'boolean') result.nullable = value;
      else if (named && key === 'alias') result.alias = text(value);
      else result.rules.push(rule(kind, key, value));
    }
    active.delete(source);
    return result;
  }

  const artifact = {
    format: 'licanius', version: 1, family: 'arrow', model_name: text(name),
    root: structure(fields, 1, extra), predicates: [], dataset_rules: [],
  };
  const json = JSON.stringify(artifact);
  if (Buffer.byteLength(json) > limits.maxArtifactBytes) exceeded('maxArtifactBytes');
  return Buffer.from(json);
}

module.exports = { encodeModel };
