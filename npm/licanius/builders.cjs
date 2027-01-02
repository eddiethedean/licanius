'use strict';

const { types } = require('node:util');

function createBuilders({ bytes, LicaniusError, compile, csv }) {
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
    if (kind.endsWith('interval')) {
      const [tag, keys] = {
        yearmonthinterval: ['year_month_interval', ['months']],
        daytimeinterval: ['day_time_interval', ['days', 'milliseconds']],
        monthdaynanointerval: ['month_day_nano_interval', ['months', 'days', 'nanoseconds']],
      }[kind];
      const parts = sequence(value, keys.length, item => literal('int64', item));
      if (parts.length !== keys.length) invalid('Invalid interval components');
      return { kind: tag, ...Object.fromEntries(keys.map((key, i) => [key, parts[i]])) };
    }
    if (/^(date|time|duration|decimal)/.test(kind)) {
      if (typeof value !== 'bigint' || BigInt.asIntN(320, value) !== value) invalid('Expected exact BigInt');
      const tag = BigInt.asIntN(64, value) === value ? 'i64' : 'integer';
      return { kind: kind.startsWith('decimal') ? 'coefficient' : 'ticks', value: { kind: tag, value: String(value) } };
    }
    if (kind === 'bool') {
      if (typeof value !== 'boolean') invalid('Expected a boolean');
      return value;
    }
    if (kind === 'utf8' || kind === 'largeutf8' || kind === 'utf8view') return ruleText(value);
    if (['binary', 'largebinary', 'binaryview', 'fixedsizebinary'].includes(kind)) {
      if (!types.isUint8Array(value)) invalid('Expected binary data');
      const [offset, length, buffer] = bytes(value);
      if (length > 4096) invalid('Binary literal exceeds 4096 bytes');
      return { kind: 'binary', value: Buffer.from(buffer, offset, length).toString('hex') };
    }
    if (kind === 'float16') {
      if (!Number.isFinite(value) || Math.abs(value) > 65504) invalid('Expected finite Float16');
      // Normal and subnormal values are integer multiples of a power of two.
      const magnitude = Math.abs(value);
      const exponent = Math.max(-14, Math.floor(Math.log2(magnitude)));
      const units = magnitude * 2 ** (10 - exponent);
      if (!Number.isInteger(units)) invalid('Expected an exactly representable Float16');
      const sign = value < 0 || Object.is(value, -0) ? 0x8000 : 0;
      const bits = sign + (exponent + 14) * 1024 + units;
      return { kind: 'f16', value: bits.toString(16).padStart(4, '0') };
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

  function sequence(input, limit, transform) {
    if (types.isProxy(input) || !Array.isArray(input) || input.length > limit
      || Reflect.ownKeys(input).length !== input.length + 1) invalid('Expected a bounded dense array');
    return Array.from({ length: input.length }, (_, i) => transform(read(input, String(i))));
  }

  function objectEntries(entries) {
    const names = new Set();
    const fields = sequence(entries, 4096, pair => {
      const values = sequence(pair, 2, value => value);
      if (values.length !== 2) invalid('Expected a field name and schema');
      const name = text(values[0]);
      if (!name || names.has(name)) invalid('Empty or duplicate field name');
      names.add(name);
      return [name, node(values[1])];
    });
    if (!fields.length) invalid('Expected at least one field');
    return build({ kind: 'struct', fields });
  }

  function itemNode(item) {
    const child = node(item);
    if (child.alias !== null || child.excluded || child.format) invalid('Collection items cannot have field options');
    return child;
  }

  function list(item) {
    const child = itemNode(item);
    return build({ kind: 'list', item: child, arrow: child.arrow });
  }

  function map(key, value, options = {}) {
    if (arguments.length > 3 || !options || typeof options !== 'object' || types.isProxy(options)
      || ![Object.prototype, null].includes(Object.getPrototypeOf(options))) invalid('Invalid map options');
    const parameters = { keys_sorted: false, unique_keys: false };
    for (const name of Reflect.ownKeys(options)) {
      const flag = read(options, name);
      if (typeof flag !== 'boolean' || !['keysSorted', 'uniqueKeys'].includes(name)) invalid('Invalid map option');
      parameters[name === 'keysSorted' ? 'keys_sorted' : 'unique_keys'] = flag;
    }
    const k = itemNode(key);
    if (k.nullable || k.kind === 'null') invalid('Map keys must be non-null');
    if (parameters.unique_keys && !/^(?:u?int(?:8|16|32|64)|(?:large)?(?:utf8|binary))$/.test(k.kind))
      invalid('Unsupported map uniqueness domain');
    return build({ kind: 'map', arrow: true, key: k, value: itemNode(value), parameters });
  }

  function union(kind, input) {
    const ids = new Set(), names = new Set();
    const variants = sequence(input, 128, entry => {
      const [id, name, item] = sequence(entry, 3, x => x);
      if (!Number.isInteger(id) || id < 0 || id > 127 || ids.has(id) || !text(name) || names.has(name))
        invalid('Invalid or duplicate union ID or name');
      ids.add(id);
      names.add(name);
      const child = itemNode(item);
      if (child.nullable) invalid('Specify nullability on the union');
      return [id, name, child];
    });
    if (!variants.length) invalid('A union requires at least one variant');
    return build({ kind, variants, arrow: true });
  }

  // Expand shared descriptors by value. Charge fields and rule payloads
  // before serializing the complete tree, including every repeated use.
  function encode(root, name, extra, limits, family, predicates, datasetRules) {
    if (root.rules.length) invalid('Root structs cannot carry storage rules');
    let fields = 0, positions = 0;
    let remaining = limits.maxArtifactBytes;
    function charge(size) {
      remaining -= size;
      if (remaining < 0) exceeded('maxArtifactBytes');
    }
    function structure(source, depth, policy) {
      fields += source.length;
      if (fields > limits.maxFields) exceeded('maxFields');
      if (fields > 4096) invalid('Too many expanded model fields');
      const result = { kind: 'struct', extra: policy, excluded: [], fields: [] };
      for (const [position, [key, child]] of source.entries()) {
        charge(Buffer.byteLength(key) + Buffer.byteLength(child.alias ?? ''));
        for (const alt of child.accept ?? []) charge(Buffer.byteLength(alt));
        const entry = { name: key, alias: child.alias, accept: child.accept ?? [],
          allow_name: child.allowName ?? false, ...field(child, depth) };
        if (child.format) entry.format = child.format;
        if (child.arrow) entry.family = 'arrow';
        if (child.excluded) result.excluded.push({ ...entry, position: integer(position), if_present: child.ifPresent });
        else result.fields.push(entry);
      }
      return result;
    }
    function field(child, depth) {
      if (depth > 16) invalid('Excessive model depth');
      if (++positions > 4096) invalid('Too many expanded value positions');
      charge(child.ruleBytes);
      const { kind, rules, nullable } = child;
      let type = { kind, ...child.parameters };
      if (child.arrow) arrow = true;
      if (kind === 'extension') {
        const storage = field(child.storage, depth);
        type.storage = { type: storage.type, rules: storage.rules };
      }
      if (kind === 'struct') type = structure(child.fields, depth + 1, 'forbid');
      if (child.item) type.item = field(child.item, depth + 1);
      if (kind === 'map') {
        type.key = field(child.key, depth + 2);
        type.value = field(child.value, depth + 2);
      }
      if (child.variants) type.variants = child.variants.map(([id, name, item]) => {
        charge(Buffer.byteLength(name) + 1);
        return { type_id: integer(id), name, item: field(item, depth + 1) };
      });
      return { type, rules, nullable };
    }
    charge(Buffer.byteLength(name));
    let arrow = false;
    const declaration = structure(root.fields, 1, extra);
    const json = JSON.stringify({
      format: 'licanius', version: 1, family: family ?? (arrow ? 'arrow' : 'base'), model_name: name,
      root: declaration, predicates, dataset_rules: datasetRules,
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
      alias(...args) {
        if (args.length < 1 || args.length > 2) invalid('Expected name and optional alias settings');
        const [name, options = {}] = args;
        if (!options || typeof options !== 'object' || types.isProxy(options)
          || ![Object.prototype, null].includes(Object.getPrototypeOf(options))) invalid('Invalid alias options');
        let accept = [], allowName = false;
        for (const key of Reflect.ownKeys(options)) {
          if (key === 'accept') accept = sequence(read(options, key), 4096, text);
          else if (key === 'allowName') allowName = read(options, key);
          else invalid('Unknown alias option');
        }
        if (typeof allowName !== 'boolean' || !text(name)) invalid('Invalid alias');
        return build({ ...state, alias: name, accept, allowName });
      },
      exclude(...args) {
        const [ifPresent = null] = args;
        if (args.length > 1 || ![null, 'ignore', 'forbid'].includes(ifPresent)) invalid('Invalid exclusion');
        return build({ ...state, excluded: true, ifPresent });
      },
    };
    if (kind === 'struct' || kind === 'list') {
      schema.jsonFormat = () => build({ ...state, format: 'json' });
    }
    const string = kind === 'utf8' || kind === 'largeutf8' || kind === 'utf8view';
    const binary = ['binary', 'largebinary', 'binaryview', 'fixedsizebinary'].includes(kind);
    const collection = !!state.item || kind === 'map';
    if (kind === 'extension' && state.parameters.name === 'arrow.bool8') {
      schema.eq = value => add({ kind: 'eq', value: literal('bool', value) });
    }
    const scalar = kind !== 'extension' && !collection && !state.variants && kind !== 'struct' && kind !== 'null';
    if (kind === 'struct' && !nullable && alias === null && !state.excluded && !state.format) {
      let cached;
      const encodeRoot = (...args) => encode(state, ...args);
      schema.compile = options => {
        if (options !== undefined) return compile(encodeRoot, options);
        return cached ??= compile(encodeRoot);
      };
      for (const key of ['validateBuffers', 'checkSchemaBuffers', 'normalizeIpc', 'normalizeTable', 'checkSchemaIpc', 'readRecords', 'openValidCsv', 'openValidCsvRows', 'openInvalidCsv', 'openInvalidCsvRows', 'openCsvEvents', 'openValidCsvBatches', 'normalizeCsv', 'validateCsv', 'validateColumns', 'normalizeColumns', 'normalizeRecord', 'normalizeRecords', 'normalizeJson', 'exportContract', 'inspect', 'outputKeys', 'checkSupport', 'estimateWorkspace']) {
        schema[key] = (...args) => schema.compile()[key](...args);
      }
      schema.validateIpc = (input, options) => schema.compile().validateIpc(input, options);
      schema.validateTable = (input, options) => schema.compile().validateTable(input, options);
      schema.validateRecord = (input, options) => schema.compile().validateRecord(input, options);
      schema.validateRecords = (input, options) => schema.compile().validateRecords(input, options);
      schema.validateJson = (input, options) => schema.compile().validateJson(input, options);
    }
    {
      schema.encodingChain = input => {
        const layers = sequence(input, 32, pair => {
          const [kind, name] = sequence(pair, 2, text);
          if (!name || !['run_end', 'dictionary'].includes(kind)) invalid('Invalid encoding layer');
          return { kind, [kind === 'dictionary' ? 'index_type' : 'run_end_type']: {kind: 'physical_type', name} };
        });
        if (layers.length < 2) invalid('Expected at least two storage layers');
        const marker = {kind: 'encoding_chain', layers};
        return build({...state, arrow: true, rules: [marker, ...rules],
          ruleBytes: ruleBytes + Buffer.byteLength(JSON.stringify(marker))});
      };
      for (const [method, encoding, property] of [
        ['dictionary', 'dictionary', 'index_type'], ['runEnd', 'run_end', 'run_end_type'],
      ]) {
        schema[method] = width => {
          const marker = { kind: encoding, [property]: { kind: 'physical_type', name: text(width) } };
          return build({ ...state, arrow: true, rules: [marker, ...rules],
            ruleBytes: ruleBytes + Buffer.byteLength(JSON.stringify(marker)) });
        };
      }
    }
    if (kind.endsWith('interval')) {
      schema.component = (name, constraint) => {
        const check = node(constraint);
        if (!['int32', 'int64'].includes(check.kind) || check.rules.length !== 1
          || check.nullable || check.alias || check.excluded || check.format || check.arrow) {
          invalid('Expected one integer component rule');
        }
        return add({ kind: 'component', name: text(name), rule: check.rules[0] });
      };
    }
    if (scalar) schema.oneOf = values => add({ kind: 'one_of', values: members(kind, values) });
    if (scalar && !string && !binary) {
      const numeric = kind !== 'bool' && !kind.endsWith('interval');
      const ops = numeric ? ['eq', 'ne', 'gt', 'ge', 'lt', 'le'] : ['eq', 'ne'];
      for (const op of ops) schema[op] = value => add({ kind: op, value: literal(kind, value) });
      if (numeric) {
        schema.multipleOf = value => add({ kind: 'multiple_of', value: literal(kind, value) });
        schema.between = (lower, upper) => add({
          kind: 'range', lower: literal(kind, lower), upper: literal(kind, upper),
        });
        const zero = state.exact || kind === 'int64' || kind === 'uint64' ? 0n : 0;
        schema.positive = () => schema.gt(zero);
        schema.nonnegative = () => schema.ge(zero);
      }
    }
    if (string || binary || collection) {
      for (const op of ['min', 'max', 'exact']) {
        schema[op + 'Length'] = n => add({ kind: op + '_length', value: integer(n) });
        if (string) schema[op + 'ByteLength'] = n => add({ kind: op + '_byte_length', value: integer(n) });
      }
    }
    if (string) {
      schema.startsWith = value => add({ kind: 'starts_with', value: ruleText(value) });
      schema.endsWith = value => add({ kind: 'ends_with', value: ruleText(value) });
      schema.contains = value => add({ kind: 'contains', value: ruleText(value) });
      schema.fullMatch = expr => add({ kind: 'pattern', expr: ruleText(expr), mode: 'full' });
      schema.pattern = expr => add({ kind: 'pattern', expr: ruleText(expr), mode: 'search' });
      schema.notBlank = () => add({ kind: 'not_blank' });
      for (const format of ['email', 'url', 'uuid']) schema[format] = () => add({ kind: format });
    }
    // JavaScript normally discards surplus arguments. Reject them on
    // schema methods so an unsupported constraint cannot vanish silently.
    for (const [key, method] of Object.entries(schema)) {
      if (!['checkSchemaBuffers', 'checkSchemaIpc', 'readRecords', 'openValidCsv', 'openValidCsvRows', 'openInvalidCsv', 'openInvalidCsvRows', 'openCsvEvents', 'openValidCsvBatches', 'compile', 'alias', 'exclude', 'outputKeys', 'checkSupport', 'estimateWorkspace'].includes(key) && !key.startsWith('validate') && !key.startsWith('normalize')) schema[key] = checked(method);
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

  const lc = { object, objectEntries, list };
  for (const key of ['largeList', 'listView', 'largeListView']) {
    lc[key] = item => build({ kind: key.toLowerCase(), item: itemNode(item), arrow: true });
  }
  lc.fixedSizeList = (item, width) => {
    if (!Number.isInteger(width) || width < 0 || width > 0x7fffffff) invalid('Invalid list width');
    return build({ kind: 'fixedsizelist', item: itemNode(item), arrow: true, parameters: { list_size: integer(width) } });
  };
  lc.denseUnion = variants => union('denseunion', variants);
  lc.sparseUnion = variants => union('sparseunion', variants);
  for (const kind of ['date32', 'date64', 'yearMonthInterval', 'dayTimeInterval', 'monthDayNanoInterval']) {
    lc[kind] = () => build({ kind: kind.toLowerCase(), exact: true });
  }
  for (const kind of ['time32', 'time64', 'duration']) {
    lc[kind] = unit => build({ kind, exact: true, parameters: { unit: text(unit) } });
  }
  lc.timestamp = (unit, timezone) => build({ kind: 'timestamp', exact: true,
    parameters: { unit: text(unit), timezone: timezone === null ? null : text(timezone) } });
  for (const width of ['', 32, 64, 128, 256]) {
    lc['decimal' + width] = (precision, scale) => {
      if (!Number.isSafeInteger(scale)) invalid('Invalid decimal scale');
      return build({ kind: 'decimal' + (width || (precision <= 38 ? 128 : 256)),
        exact: true, arrow: !!width, parameters: { precision: integer(precision),
          scale: { kind: 'i64', value: String(scale) } } });
    };
  }
  for (const kind of ['int8', 'int16', 'int32', 'int64', 'uint8', 'uint16', 'uint32', 'uint64', 'float32', 'float64']) {
    lc[kind] = () => build({ kind });
  }
  lc.nullType = () => build({ kind: 'null', arrow: true });
  lc.float16 = () => build({ kind: 'float16', arrow: true });
  lc.binaryView = () => build({ kind: 'binaryview', arrow: true });
  lc.stringView = () => build({ kind: 'utf8view', arrow: true });
  lc.fixedSizeBinary = width => {
    if (!Number.isInteger(width) || width < 0 || width > 0x7fffffff) invalid('Invalid byte width');
    return build({ kind: 'fixedsizebinary', arrow: true, parameters: { byte_width: integer(width) } });
  };
  lc.boolean = () => build({ kind: 'bool' });
  lc.string = () => build({ kind: 'utf8' });
  lc.largeString = () => build({ kind: 'largeutf8', arrow: true });
  lc.binary = () => build({ kind: 'binary' });
  lc.largeBinary = () => build({ kind: 'largebinary', arrow: true });
  function options(source, keys) {
    if (!source || typeof source !== 'object' || types.isProxy(source)
      || ![null, Object.prototype].includes(Object.getPrototypeOf(source))) invalid('Invalid extension options');
    const out = Object.create(null);
    for (const key of Reflect.ownKeys(source)) {
      if (!keys.includes(key)) invalid('Unknown extension option');
      out[key] = read(source, key);
    }
    return out;
  }

  function extension(name, storage, parameters = {}) {
    const child = itemNode(storage);
    if (child.nullable || child.kind === 'extension' || child.rules.length > 1
      || child.rules.some(rule => name !== 'arrow.opaque' ||
        !['dictionary', 'run_end', 'encoding_chain'].includes(rule.kind))) invalid('Invalid extension storage');
    return build({ kind: 'extension', storage: child, arrow: true, parameters: { name, parameters },
      ruleBytes: Buffer.byteLength(JSON.stringify(parameters)) });
  }

  lc.arrowJson = storage => {
    if (!['utf8', 'largeutf8', 'utf8view'].includes(node(storage).kind)) invalid('Expected UTF-8 storage');
    return extension('arrow.json', storage);
  };
  lc.bool8 = () => extension('arrow.bool8', lc.int8());
  lc.arrowUuid = () => extension('arrow.uuid', lc.fixedSizeBinary(16));
  lc.opaque = (storage, config) => {
    const o = options(config, ['vendorName', 'typeName']);
    return extension('arrow.opaque', storage, { vendor_name: text(o.vendorName), type_name: text(o.typeName) });
  };

  function dimension(n) {
    if (n > 0x7fffffff) invalid('Tensor dimension out of range');
    return integer(n);
  }

  function tensor(item, config, fixed) {
    const o = options(config, ['dimNames', 'permutation', ...(fixed ? ['shape'] : ['rank', 'uniformShape'])]);
    const p = {};
    if (fixed) p.shape = sequence(o.shape, 4096, dimension);
    const rank = fixed ? p.shape.length : o.rank;
    dimension(rank);
    if (!rank) invalid('Expected a positive tensor rank');
    if ('dimNames' in o) p.dim_names = sequence(o.dimNames, rank, text);
    if ('permutation' in o) p.permutation = sequence(o.permutation, rank, dimension);
    if ('uniformShape' in o) p.uniform_shape = sequence(o.uniformShape, rank, n => n === null ? null : dimension(n));
    for (const values of Object.values(p)) if (values.length !== rank) invalid('Invalid tensor rank');
    if (fixed) {
      const width = p.shape.some(n => n.value === '0') ? 0 : p.shape.reduce((a, n) => a * Number(n.value), 1);
      return extension('arrow.fixed_shape_tensor', lc.fixedSizeList(item, width), p);
    }
    return extension('arrow.variable_shape_tensor', object({ data: list(item), shape: lc.fixedSizeList(lc.int32(), rank) }), p);
  }
  lc.fixedShapeTensor = (item, config) => tensor(item, config, true);
  lc.variableShapeTensor = (item, config) => tensor(item, config, false);
  for (const [key, factory] of Object.entries(lc)) lc[key] = checked(factory);
  lc.timestampWithOffset = (...args) => {
    if (!args.length || args.length > 2 || !['s', 'ms', 'us', 'ns'].includes(args[0])) invalid('Invalid timestamp unit');
    const o = options(args.length === 2 ? args[1] : {}, ['offsetStorage']);
    let offset = lc.int16();
    if ('offsetStorage' in o) {
      const [kind, width] = sequence(o.offsetStorage, 2, text);
      if (!['dictionary', 'run_end'].includes(kind)) invalid('Invalid offset storage');
      offset = kind === 'dictionary' ? offset.dictionary(width) : offset.runEnd(width);
    }
    return extension('arrow.timestamp_with_offset', object({ timestamp: lc.timestamp(args[0], 'UTC'), offset_minutes: offset }));
  };
  lc.map = map;
  lc.csv = csv;
  return Object.freeze(lc);
}

module.exports = { createBuilders };
