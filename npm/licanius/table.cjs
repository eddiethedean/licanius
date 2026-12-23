'use strict';

const { readFileSync } = require('node:fs');
const { dirname, join } = require('node:path');
const { types } = require('node:util');

let producer;
function arrowFor(table, ErrorType) {
  if (!producer) {
    try {
      const root = dirname(require.resolve('apache-arrow'));
      const { version } = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8'));
      if (version !== '21.2.0') throw new Error('unsupported Arrow JS version');
      producer = [require('apache-arrow'), require(join(root, 'Arrow.node.mjs'))];
    } catch {
      throw new ErrorType('arrow_js_dependency', 'The table route requires apache-arrow@21.2.0', 'InstallationError');
    }
  }
  if (table && typeof table === 'object' && !types.isProxy(table)) {
    const instance = producer.find(arrow => Object.getPrototypeOf(table) === arrow.Table.prototype);
    if (instance) return instance;
  }
  throw new ErrorType('unsupported_table', 'Expected a Table from the installed Apache Arrow JS peer', 'UnsupportedInputError');
}

const bufferOf = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(Uint8Array.prototype), 'buffer').get;
const viewOffset = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(Uint8Array.prototype), 'byteOffset').get;
const viewLength = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(Uint8Array.prototype), 'byteLength').get;
const align8 = (size) => Math.ceil(size / 8) * 8;

function encodeTable(table, options, bytes, ErrorType) {
  const arrow = arrowFor(table, ErrorType);
  const { Type, Precision } = arrow;
  const malformed = () => new ErrorType('invalid_table', 'Malformed Apache Arrow JS table', 'ArrowInputError');
  const unsupported = () => new ErrorType('unsupported_table_layout', 'Unsupported Arrow JS table layout or metadata', 'UnsupportedInputError');
  const exceeds = name => new ErrorType('limit_exceeded', `${name} exceeds its configured ceiling`, 'LimitExceededError');

  // Charge the V5 schema message plus the final continuation and EOS words.
  // For the pinned writer, a schema field uses fewer than 256 FlatBuffer
  // bytes excluding its name and custom metadata. Each string and map entry
  // is charged for its UTF-8 bytes, offset, length, padding and terminator.
  let budget = 264;
  const charge = value => {
    budget += value;
    if (!Number.isSafeInteger(budget) || budget > options.maxIpcBytes) throw exceeds('maxIpcBytes');
  };
  const boundedInteger = value => Number.isSafeInteger(value) && value >= 0 && value <= 0x7fff_ffff;
  const known = new Set([Type.Int, Type.Float, Type.Bool, Type.Binary, Type.Utf8, Type.Struct, Type.List]);
  const sameType = (actual, expected) => {
    if (actual === expected) return true;
    if (actual.typeId !== expected.typeId) return false;
    switch (actual.typeId) {
      case Type.Int: return actual.bitWidth === expected.bitWidth && actual.isSigned === expected.isSigned;
      case Type.Float: return actual.precision === expected.precision;
      case Type.Struct:
      case Type.List: return actual.children.length === expected.children.length
        && actual.children.every((field, index) => sameField(field, expected.children[index]));
      default: return true;
    }
  };
  const sameMetadata = (a, b) => a === b || (a.size === b.size && [...a].every(([key, value]) => b.get(key) === value));
  const sameField = (a, b) => a === b || (a.name === b.name && a.nullable === b.nullable
    && sameMetadata(a.metadata, b.metadata) && sameType(a.type, b.type));

  const metadata = entries => {
    if (!(entries instanceof Map)) throw malformed();
    for (const [key, value] of entries) {
      if (typeof key !== 'string' || typeof value !== 'string'
        || !key.isWellFormed() || !value.isWellFormed()) throw malformed();
      if (key === 'ARROW:extension:name' || key === 'ARROW:extension:metadata') throw unsupported();
      charge(96 + align8(Buffer.byteLength(key) + 5) + align8(Buffer.byteLength(value) + 5));
    }
  };
  let fieldCount = 0;
  const inspectField = (field, depth) => {
    if (depth > 32 || ++fieldCount > 4096) throw exceeds('Arrow schema field or depth limit');
    if (!(field instanceof arrow.Field) || typeof field.name !== 'string'
      || !field.name.isWellFormed() || field.name.includes('\0') || typeof field.nullable !== 'boolean') throw malformed();
    const type = field.type;
    if (!known.has(type.typeId)) throw unsupported();
    if (type.typeId === Type.Int && (![8, 16, 32, 64].includes(type.bitWidth) || typeof type.isSigned !== 'boolean')) {
      throw unsupported();
    }
    if (type.typeId === Type.Float && type.precision !== Precision.SINGLE && type.precision !== Precision.DOUBLE) {
      throw unsupported();
    }
    charge(256 + align8(Buffer.byteLength(field.name) + 5));
    metadata(field.metadata);
    if (type.typeId === Type.List && type.children.length !== 1) throw malformed();
    if (type.typeId === Type.Struct || type.typeId === Type.List) {
      for (const child of type.children) inspectField(child, depth + 1);
    }
  };
  if (!(table.schema instanceof arrow.Schema) || !Array.isArray(table.batches)) throw malformed();
  if (table.batches.length > options.maxBatches) throw exceeds('maxBatches');
  metadata(table.schema.metadata);
  for (const field of table.schema.fields) inspectField(field, 1);

  function checkView(view) {
    if (!types.isTypedArray(view)) throw malformed();
    const buffer = bufferOf.call(view);
    // Reuse the exact backing check without changing the producer view.
    let byteView;
    try {
      byteView = new Uint8Array(buffer, viewOffset.call(view), viewLength.call(view));
    } catch {
      throw malformed();
    }
    bytes(byteView);
  }

  function inspectData(data, field, length) {
    if (!(data instanceof arrow.Data) || !sameType(data.type, field.type)
      || !boundedInteger(data.length) || data.length !== length
      || !boundedInteger(data.offset) || !boundedInteger(data.offset + length)
      || data.dictionary || data.typeIds?.length || data.variadicBuffers.length) throw malformed();
    const { type } = field;
    // Each field can contribute one node and at most three buffer
    // descriptors. This charge includes the framing for these descriptors.
    charge(128);
    if (data.nullBitmap) checkView(data.nullBitmap);
    if (!Number.isSafeInteger(data._nullCount) || data._nullCount < -1
      || data._nullCount > length) throw malformed();
    if (data._nullCount !== 0 && data.nullBitmap?.length
      && data.nullBitmap.byteLength < Math.ceil((data.offset + length) / 8)) throw malformed();
    // Reading nullCount can cache it on Data. Ask a private view so the
    // caller's sliced Data and its property cache stay intact.
    const nulls = data._nullCount === -1
      ? new arrow.Data(data.type, data.offset, length, -1, data).nullCount
      : data._nullCount;
    if (!boundedInteger(nulls) || nulls > length
      || (nulls > 0 && (data.nullBitmap?.byteLength ?? 0) < Math.ceil((data.offset + length) / 8))) throw malformed();
    charge(nulls ? align8(Math.ceil(length / 8)) : 0);

    if (type.typeId === Type.Struct) {
      if (data.children.length !== type.children.length) throw malformed();
      for (let i = 0; i < type.children.length; i++) inspectData(data.children[i], type.children[i], length);
      return;
    }
    if (type.typeId === Type.List || type.typeId === Type.Binary || type.typeId === Type.Utf8) {
      const offsets = data.valueOffsets;
      if (!(offsets instanceof Int32Array) || offsets.length < length + 1) throw malformed();
      checkView(offsets);
      charge(align8((length + 1) * 4));
      let previous = offsets[0];
      if (previous < 0) throw malformed();
      for (let index = 1; index <= length; index++) {
        if (offsets[index] < previous) throw malformed();
        previous = offsets[index];
      }
      if (type.typeId === Type.List) {
        if (data.children.length !== 1 || previous > data.children[0].length) throw malformed();
        // The writer slices this range. Charge the entire source child,
        // including grandchildren, before invoking it.
        inspectData(data.children[0], type.children[0], data.children[0].length);
      } else {
        if (!types.isUint8Array(data.values) || previous > data.values.length || data.children.length !== 0) throw malformed();
        checkView(data.values);
        charge(align8(previous - offsets[0]));
      }
      return;
    }
    if (data.children.length !== 0 || !(data.values instanceof type.ArrayType)) throw malformed();
    checkView(data.values);
    if (type.typeId === Type.Bool) {
      if (data.values.byteLength < Math.ceil((data.offset + length) / 8)) throw malformed();
      charge(align8(Math.ceil(length / 8)));
    } else {
      const width = type.typeId === Type.Int ? type.bitWidth / 8 : type.precision === Precision.SINGLE ? 4 : 8;
      if (data.stride !== 1 || data.values.byteLength < length * width) throw malformed();
      charge(align8(length * width));
    }
  }

  for (const batch of table.batches) {
    charge(256);
    if (!(batch instanceof arrow.RecordBatch) || !boundedInteger(batch.numRows)
      || batch.schema.fields.length !== table.schema.fields.length
      || !sameMetadata(batch.schema.metadata, table.schema.metadata)
      || batch.data.children.length !== table.schema.fields.length) throw malformed();
    for (let index = 0; index < table.schema.fields.length; index++) {
      const field = table.schema.fields[index];
      if (!sameField(batch.schema.fields[index], field)) throw malformed();
      if (batch.numRows === 0 && batch.data.children[index].typeId === Type.Null) {
        // Arrow JS represents its own schema-only placeholder with Null children.
        continue;
      }
      inspectData(batch.data.children[index], field, batch.numRows);
    }
  }

  function copyData(data) {
    return new arrow.Data(data.type, data.offset, data.length, data._nullCount, data,
      data.children.map(copyData));
  }
  let output;
  try {
    // The pinned writer caches dictionaries on RecordBatch and null counts
    // on Data. Use per-batch descriptors over the same read-only buffers.
    const writer = new arrow.RecordBatchStreamWriter();
    writer.reset(undefined, table.schema);
    for (const batch of table.batches) {
      if (batch.numRows === 0 && batch.data.children.length > 0
        && batch.data.children.every(child => child.typeId === Type.Null)) continue;
      writer.write(new arrow.RecordBatch(batch.schema, copyData(batch.data), batch.metadata));
    }
    output = writer.finish().toUint8Array(true);
  } catch {
    throw malformed();
  }
  if (output.byteLength > options.maxIpcBytes) throw exceeds('maxIpcBytes');
  if (output.byteLength > budget) throw malformed();
  return output;
}

module.exports = { encodeTable };
