'use strict';

const { types } = require('node:util');
const proto = Object.getPrototypeOf(Uint8Array.prototype);
const accessor = key => Object.getOwnPropertyDescriptor(proto, key).get;
const backing = accessor('buffer'), start = accessor('byteOffset'), span = accessor('byteLength');

// Convert descriptors only. Never read logical values through the producer.
function snapshot(input, options, bytes, ErrorType, table) {
  const invalid = () => { throw new ErrorType('invalid_buffers', 'Invalid Arrow buffer descriptor', 'ArrowInputError'); };
  const limit = name => { throw new ErrorType('limit_exceeded', name + ' exceeded', 'LimitExceededError'); };
  const views = [];
  let total = 0, fields = 0, reserved = 0;
  function charge(n) {
    reserved += n;
    if (!Number.isSafeInteger(reserved) || reserved > options.memoryBudgetBytes) {
      throw new ErrorType('memory_budget', 'Insufficient descriptor workspace', 'MemoryBudgetError');
    }
  }
  function read(o, k) {
    const d = Object.getOwnPropertyDescriptor(o, k);
    if (!d?.enumerable || !Object.hasOwn(d, 'value')) invalid();
    return d.value;
  }
  function record(o, keys) {
    if (!o || typeof o !== 'object' || types.isProxy(o)
      || ![Object.prototype, null].includes(Object.getPrototypeOf(o))) invalid();
    charge(256);
    const result = Object.create(null);
    for (const k of Reflect.ownKeys(o)) {
      if (!keys.includes(k)) invalid();
      result[k] = read(o, k);
    }
    return result;
  }
  function sequence(values, fn) {
    if (types.isProxy(values) || !Array.isArray(values)) invalid();
    charge(values.length * 16);
    if (Reflect.ownKeys(values).length !== values.length + 1) invalid();
    return Array.from({ length: values.length }, (_, i) => fn(read(values, String(i))));
  }
  function text(value) {
    if (typeof value !== 'string' || !value.isWellFormed()) invalid();
    charge(Buffer.byteLength(value));
    return value;
  }
  function size(n) {
    if (!Number.isSafeInteger(n) || n < 0 || n > 0x7fffffff) invalid();
    return n;
  }
  function view(raw) {
    if (!types.isTypedArray(raw)) invalid();
    const buffer = backing.call(raw);
    if (!types.isArrayBuffer(buffer)) invalid();
    charge(256);
    let data;
    try { data = new Uint8Array(buffer, start.call(raw), span.call(raw)); }
    catch { invalid(); }
    bytes(data);
    total += data.byteLength;
    if (!Number.isSafeInteger(total) || total > options.maxIpcBytes) limit('maxIpcBytes');
    return views.push(data) - 1;
  }
  const utf8 = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
  function metadata(raw) {
    const found = [];
    sequence(raw, pair => {
      const items = sequence(pair, v => {
        const [offset, length, buffer] = bytes(v);
        return Buffer.from(buffer, offset, length);
      });
      if (items.length !== 2) invalid();
      const [key, value] = items;
      if (key.equals(Buffer.from('ARROW:extension:name')) || key.equals(Buffer.from('ARROW:extension:metadata'))) {
        charge(value.byteLength * 2);
        // Preserve an unreadable reserved value until native projection.
        // It matters only where the selected extension needs that text.
        let decoded;
        try { decoded = utf8.decode(value); } catch { decoded = null; }
        found.push([key.toString(), decoded]);
      }
    });
    return found;
  }
  const adapter = table && tableAdapter(table, charge);
  function field(raw, depth) {
    if (depth > 32 || ++fields > 4096) invalid();
    const { name = '', format, nullable = true, children = [], dictionary, metadata: pairs = [], keysSorted = false } =
      adapter ? adapter.field(raw) : record(raw, ['name', 'format', 'nullable', 'children', 'dictionary', 'metadata', 'keysSorted']);
    if (typeof nullable !== 'boolean' || typeof keysSorted !== 'boolean') invalid();
    return { name: text(name), format: text(format), nullable, keysSorted, metadata: adapter ? pairs : metadata(pairs),
      children: sequence(children, x => field(x, depth + 1)),
      dictionary: dictionary === undefined ? null : field(dictionary, depth + 1) };
  }
  function array(raw, depth) {
    if (depth > 32) invalid();
    const { length, offset = 0, validity, validityOffset = offset, buffers = [], children = [], dictionary } =
      adapter ? adapter.array(raw) : record(raw, ['length', 'offset', 'validity', 'validityOffset', 'buffers', 'children', 'dictionary']);
    if (validity !== undefined && !types.isUint8Array(validity)) invalid();
    return { length: size(length), offset: size(offset), validityOffset: size(validityOffset),
      validity: validity === undefined ? null : view(validity), buffers: sequence(buffers, view),
      children: sequence(children, child => array(child, depth + 1)),
      dictionary: dictionary === undefined ? null : array(dictionary, depth + 1) };
  }
  if (adapter) {
    charge(256);
    const fields = sequence(input.schema.fields, f => field(f, 1));
    const batches = [];
    for (const b of input.batches) {
      if (!b.numRows && b.data.children.some(d => d.typeId === table.arrow.Type.Null)) continue;
      charge(256);
      batches.push({ length: size(b.numRows), columns: sequence(b.data.children, a => array(a, 1)) });
    }
    return [JSON.stringify({ fields, batches }), views];
  }
  const source = options.metadataOnly ? { schema: input, batches: [] } : record(input, ['schema', 'batches']);
  const schema = record(source.schema, ['fields', 'metadata']);
  if (metadata(schema.metadata ?? []).length) invalid();
  const descriptors = sequence(schema.fields, f => field(f, 1));
  if (types.isProxy(source.batches) || !Array.isArray(source.batches)) invalid();
  if (source.batches.length > options.maxBatches) limit('maxBatches');
  const batches = sequence(source.batches, raw => {
    const { length, columns } = record(raw, ['length', 'columns']);
    return { length: size(length), columns: sequence(columns, a => array(a, 1)) };
  });
  return [JSON.stringify({ fields: descriptors, batches }), views];
}

// Arrow JS slices fixed-width and offset views, but keeps bitmap and boolean
// bit offsets relative to the backing view. Variable data bytes stay unsliced.
function tableAdapter({ arrow, unsupported }, charge) {
  const { Type, UnionMode } = arrow;
  // table.cjs checked the entire Map. Borrow only reserved strings and
  // allow for JSON escaping (six UTF-16 units per input unit) before copying.
  function pairs(entries) {
    const found = [];
    for (const [key, value] of entries) {
      if (key !== 'ARROW:extension:name' && key !== 'ARROW:extension:metadata') continue;
      charge(128 + 12 * (key.length + value.length));
      found.push([key, value]);
    }
    return found;
  }
  const formats = new Map([[Type.Null, 'n'], [Type.Bool, 'b'], [Type.Utf8, 'u'], [Type.LargeUtf8, 'U'],
    [Type.Binary, 'z'], [Type.LargeBinary, 'Z'], [Type.Struct, '+s'], [Type.List, '+l'],
    [Type.LargeList, '+L'], [Type.Map, '+m'], [Type.Utf8View, 'vu'], [Type.BinaryView, 'vz']]);
  function format(t) {
    switch (t.typeId) {
      case Type.Int: {
        const code = {8: 'c', 16: 's', 32: 'i', 64: 'l'}[t.bitWidth];
        return t.isSigned ? code : code.toUpperCase();
      }
      case Type.Float: return ['e', 'f', 'g'][t.precision];
      case Type.Dictionary: return format(t.indices);
      case Type.FixedSizeList: return '+w:' + t.listSize;
      case Type.FixedSizeBinary: return 'w:' + t.byteWidth;
      case Type.Union:
        charge(16 * t.typeIds.length);
        return (t.mode === UnionMode.Dense ? '+ud:' : '+us:') + t.typeIds.join(',');
      case Type.Timestamp:
        charge(12 * (t.timezone?.length ?? 0));
        return 'ts' + 'smun'[t.unit] + ':' + (t.timezone ?? '');
      case Type.Date: return t.unit === 0 ? 'tdD' : 'tdm';
      case Type.Time: return 'tt' + 'smun'[t.unit];
      case Type.Duration: return 'tD' + 'smun'[t.unit];
      case Type.Interval: return ['tiM', 'tiD', 'tin'][t.unit];
      case Type.Decimal: return 'd:' + [t.precision, t.scale, t.bitWidth].join(',');
      default: if (!formats.has(t.typeId)) throw unsupported();
        return formats.get(t.typeId);
    }
  }
  function field({ name, type, nullable, metadata }) {
    charge(256 + 12 * name.length);
    const f = { name, nullable, format: format(type), metadata: pairs(metadata) };
    if (type.typeId === Type.Dictionary) f.dictionary = new arrow.Field('', type.dictionary, true);
    else f.children = type.children ?? [];
    if (type.typeId === Type.Map) f.keysSorted = type.keysSorted;
    return f;
  }
  function array(data) {
    if (data instanceof arrow.Vector) {
      if (data.data.length !== 1) throw unsupported();
      data = data.data[0];
    }
    const { type, length, offset, values, valueOffsets, nullBitmap } = data;
    charge(256);
    const result = { length, validityOffset: offset, children: data.children, buffers: [] };
    if (nullBitmap?.byteLength) result.validity = nullBitmap;
    switch (type.typeId) {
      case Type.Null: case Type.Struct: case Type.FixedSizeList: break;
      case Type.Union:
        result.buffers = type.mode === UnionMode.Dense ? [data.typeIds, valueOffsets] : [data.typeIds];
        break;
      case Type.List: case Type.LargeList: case Type.Map: result.buffers = [valueOffsets]; break;
      case Type.Utf8: case Type.Binary: case Type.LargeUtf8: case Type.LargeBinary:
        result.buffers = [valueOffsets, values]; break;
      case Type.Utf8View: case Type.BinaryView:
        charge(16 * data.variadicBuffers.length);
        result.buffers = [values, ...data.variadicBuffers]; break;
      case Type.Dictionary:
        result.dictionary = data.dictionary;
        result.buffers = [values]; break;
      case Type.Bool: result.offset = offset; result.buffers = [values]; break;
      default: result.buffers = [values];
    }
    return result;
  }
  return { field, array };
}
module.exports = { snapshot };
