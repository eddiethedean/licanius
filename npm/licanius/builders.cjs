'use strict';

const { types } = require('node:util');

function createBuilders({ bytes, LicaniusError, compile }) {
  // Only schemas created here can enter the tree. No user object or buffer
  // is retained, and private nodes shared between branches are never edited.
  const nodes = new WeakMap();

  function invalid(message) {
    throw new LicaniusError('invalid_contract', message, 'SchemaError');
  }

  function text(value) {
    if (typeof value !== 'string' || !value.isWellFormed()) invalid('Expected well-formed text');
    return value;
  }

  function ruleText(value) {
    if (Buffer.byteLength(text(value)) > 4096) invalid('Rule literal exceeds 4096 UTF-8 bytes');
    return value;
  }

  function exceeded(option) {
    throw new LicaniusError('limit_exceeded', 'Model exceeds ' + option, 'LimitExceededError');
  }

  function read(source, key) {
    const property = Object.getOwnPropertyDescriptor(source, key);
    if (typeof key !== 'string' || !property?.enumerable || !Object.hasOwn(property, 'value')) {
      invalid('Expected enumerable data properties');
    }
    return property.value;
  }

  function integer(value) {
    if (!Number.isSafeInteger(value) || value < 0) invalid('Expected a nonnegative integer length');
    return { kind: 'i64', value: String(value) };
  }

  function literal(kind, value) {
    if (kind === 'bool') {
      if (typeof value !== 'boolean') invalid('Expected a boolean');
      return value;
    }
    if (kind === 'utf8' || kind === 'largeutf8') return ruleText(value);
    if (kind === 'binary' || kind === 'largebinary') {
      if (!types.isUint8Array(value)) invalid('Expected binary data');
      const [offset, length, buffer] = bytes(value);
      if (length > 4096) invalid('Binary literal exceeds 4096 bytes');
      return { kind: 'binary', value: Buffer.from(buffer, offset, length).toString('hex') };
    }
    if (kind === 'float32' || kind === 'float64') {
      const single = kind === 'float32';
      if (!Number.isFinite(value) || (single && Math.fround(value) !== value)) {
        invalid('Expected an exactly representable finite float');
      }
      const bits = Buffer.alloc(single ? 4 : 8);
      if (single) bits.writeFloatBE(value);
      else bits.writeDoubleBE(value);
      return { kind: single ? 'f32' : 'f64', value: bits.toString('hex') };
    }
    const width = Number(kind.replace(/^u?int/, ''));
    const unsigned = kind.startsWith('u');
    if (width !== 64) {
      if (!Number.isSafeInteger(value)) invalid('Expected a safe integer');
      value = BigInt(value);
    }
    if (typeof value !== 'bigint' || (unsigned ? BigInt.asUintN(width, value) : BigInt.asIntN(width, value)) !== value) {
      invalid('Expected an exact integer in the declared domain');
    }
    return { kind: unsigned ? 'u64' : 'i64', value: String(value) };
  }

  function members(kind, source) {
    if (types.isProxy(source) || !Array.isArray(source) || source.length < 1 || source.length > 4096
      || Reflect.ownKeys(source).length !== source.length + 1) invalid('Expected a dense membership array');
    const values = [];
    // Enforce the engine's membership payload ceiling during the snapshot,
    // before repeated strings or byte views can inflate the encoded rule.
    let payload = 0;
    for (let i = 0; i < source.length; i++) {
      const member = literal(kind, read(source, String(i)));
      if (typeof member === 'string') payload += Buffer.byteLength(member);
      else if (member.kind === 'binary') payload += member.value.length / 2;
      if (payload > 256 * 1024) invalid('Membership exceeds its payload limit');
      values.push(member);
    }
    return values;
  }

  function node(schema) {
    const result = nodes.get(schema);
    if (!result) invalid('Expected a Licanius schema');
    return result;
  }

  function object(shape) {
    if (!shape || typeof shape !== 'object' || types.isProxy(shape)
      || ![null, Object.prototype].includes(Object.getPrototypeOf(shape))) {
      invalid('Expected a plain field mapping');
    }
    const keys = Reflect.ownKeys(shape);
    if (!keys.length || keys.length > 4096) invalid('Invalid field count');
    const fields = keys.map(key => [text(key), node(read(shape, key))]);
    return build({ kind: 'struct', fields });
  }

  function list(item) {
    const child = node(item);
    if (child.alias !== null) invalid('A list item cannot have a field alias');
    return build({ kind: 'list', item: child });
  }

  // Expand shared descriptors by value. Charge fields and rule payloads
  // before serializing the complete tree, including every repeated use.
  function encode(root, name, extra, limits) {
    let fields = 0;
    let remaining = limits.maxArtifactBytes;
    function charge(size) {
      remaining -= size;
      if (remaining < 0) exceeded('maxArtifactBytes');
    }
    function structure(source, depth, policy) {
      fields += source.length;
      if (fields > limits.maxFields) exceeded('maxFields');
      if (fields > 4096) invalid('Too many expanded model fields');
      return {
        kind: 'struct', extra: policy, excluded: [],
        fields: source.map(([key, child]) => {
          charge(Buffer.byteLength(key) + Buffer.byteLength(child.alias ?? ''));
          return { name: key, alias: child.alias, accept: [], allow_name: false, ...field(child, depth) };
        }),
      };
    }
    function field(child, depth) {
      if (depth > 16) invalid('Excessive model depth');
      charge(child.ruleBytes);
      const { kind, rules, nullable } = child;
      let type = { kind };
      if (kind === 'struct') type = structure(child.fields, depth + 1, 'forbid');
      if (kind === 'list') type.item = field(child.item, depth + 1);
      return { type, rules, nullable };
    }
    charge(Buffer.byteLength(name));
    const json = JSON.stringify({
      format: 'licanius', version: 1, family: 'arrow', model_name: name,
      root: structure(root.fields, 1, extra), predicates: [], dataset_rules: [],
    });
    if (Buffer.byteLength(json) > limits.maxArtifactBytes) exceeded('maxArtifactBytes');
    return Buffer.from(json);
  }

  function build({ rules = [], nullable = false, alias = null, ruleBytes = 0, ...type }) {
    const { kind } = type;
    const state = { ...type, rules, nullable, alias, ruleBytes };
    function add(rule) {
      return build({ ...state, rules: [...rules, rule], ruleBytes: ruleBytes + Buffer.byteLength(JSON.stringify(rule)) });
    }
    const schema = {
      nullable: () => build({ ...state, nullable: true }),
      alias: name => build({ ...state, alias: text(name) }),
    };
    const string = kind === 'utf8' || kind === 'largeutf8';
    const binary = kind === 'binary' || kind === 'largebinary';
    const scalar = kind !== 'struct' && kind !== 'list';
    if (kind === 'struct' && !nullable && alias === null) {
      let cached;
      const encodeRoot = (name, policy, limits) => encode(state, name, policy, limits);
      schema.compile = options => {
        if (options !== undefined) return compile(encodeRoot, options);
        return cached ??= compile(encodeRoot);
      };
      schema.validateIpc = (input, options) => schema.compile().validateIpc(input, options);
      schema.validateTable = (input, options) => schema.compile().validateTable(input, options);
      schema.validateRecord = (input, options) => schema.compile().validateRecord(input, options);
      schema.validateRecords = (input, options) => schema.compile().validateRecords(input, options);
      schema.validateJson = (input, options) => schema.compile().validateJson(input, options);
    }
    if (scalar) schema.oneOf = values => add({ kind: 'one_of', values: members(kind, values) });
    if (scalar && !string && !binary) {
      const numeric = kind !== 'bool';
      const ops = numeric ? ['eq', 'ne', 'gt', 'ge', 'lt', 'le'] : ['eq', 'ne'];
      for (const op of ops) schema[op] = value => add({ kind: op, value: literal(kind, value) });
      if (numeric) {
        schema.multipleOf = value => add({ kind: 'multiple_of', value: literal(kind, value) });
        schema.between = (lower, upper) => add({
          kind: 'range', lower: literal(kind, lower), upper: literal(kind, upper),
        });
        const zero = kind === 'int64' || kind === 'uint64' ? 0n : 0;
        schema.positive = () => schema.gt(zero);
        schema.nonnegative = () => schema.ge(zero);
      }
    }
    if (string || binary || kind === 'list') {
      for (const op of ['min', 'max', 'exact']) {
        schema[op + 'Length'] = n => add({ kind: op + '_length', value: integer(n) });
        if (string) schema[op + 'ByteLength'] = n => add({ kind: op + '_byte_length', value: integer(n) });
      }
    }
    if (string) {
      schema.startsWith = value => add({ kind: 'starts_with', value: ruleText(value) });
      schema.endsWith = value => add({ kind: 'ends_with', value: ruleText(value) });
      schema.contains = value => add({ kind: 'contains', value: ruleText(value) });
      schema.pattern = expr => add({ kind: 'pattern', expr: ruleText(expr), mode: 'search' });
      schema.notBlank = () => add({ kind: 'not_blank' });
      for (const format of ['email', 'url', 'uuid']) schema[format] = () => add({ kind: format });
    }
    // JavaScript normally discards surplus arguments. Reject them on
    // schema methods so an unsupported constraint cannot vanish silently.
    for (const [key, method] of Object.entries(schema)) {
      if (key !== 'compile' && !key.startsWith('validate')) schema[key] = checked(method);
    }
    nodes.set(schema, state);
    return Object.freeze(schema);
  }

  function checked(method) {
    return (...args) => {
      if (args.length !== method.length) invalid('Unexpected number of builder arguments');
      return method(...args);
    };
  }

  const lc = { object, list };
  for (const kind of ['int8', 'int16', 'int32', 'int64', 'uint8', 'uint16', 'uint32', 'uint64', 'float32', 'float64']) {
    lc[kind] = () => build({ kind });
  }
  lc.boolean = () => build({ kind: 'bool' });
  lc.string = () => build({ kind: 'utf8' });
  lc.largeString = () => build({ kind: 'largeutf8' });
  lc.binary = () => build({ kind: 'binary' });
  lc.largeBinary = () => build({ kind: 'largebinary' });
  for (const [key, factory] of Object.entries(lc)) lc[key] = checked(factory);
  return Object.freeze(lc);
}

module.exports = { createBuilders };
