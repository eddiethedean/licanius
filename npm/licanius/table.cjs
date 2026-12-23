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

function validateTable(table, options, bytes, ErrorType, validateIpc) {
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
  // These producer types can be described by the IPC schema writer.
  // They cannot supply values to the initial JS table validation route.
  const metadataOnly = new Set([Type.Null, Type.Dictionary, Type.Date, Type.Time, Type.Timestamp,
    Type.Duration, Type.Interval, Type.Decimal, Type.Map, Type.FixedSizeList, Type.FixedSizeBinary,
    Type.LargeList, Type.LargeBinary, Type.LargeUtf8, Type.BinaryView, Type.Utf8View, Type.Union]);
  const sameType = (actual, expected) => {
    if (actual === expected) return true;
    if (actual.typeId !== expected.typeId) return false;
    switch (actual.typeId) {
      case Type.Int: return actual.bitWidth === expected.bitWidth && actual.isSigned === expected.isSigned;
      case Type.Float: return actual.precision === expected.precision;
      case Type.Dictionary: return actual.id === expected.id && actual.isOrdered === expected.isOrdered
        && sameType(actual.indices, expected.indices) && sameType(actual.dictionary, expected.dictionary);
      case Type.Date:
      case Type.Interval:
      case Type.Duration: return actual.unit === expected.unit;
      case Type.Timestamp: return actual.unit === expected.unit && actual.timezone === expected.timezone;
      case Type.Time: return actual.unit === expected.unit && actual.bitWidth === expected.bitWidth;
      case Type.Decimal: return actual.scale === expected.scale && actual.precision === expected.precision
        && actual.bitWidth === expected.bitWidth;
      case Type.FixedSizeBinary: return actual.byteWidth === expected.byteWidth;
      case Type.FixedSizeList:
      case Type.Map:
      case Type.Union:
      case Type.LargeList:
      case Type.Struct:
      case Type.List: return actual.listSize === expected.listSize && actual.keysSorted === expected.keysSorted
        && actual.mode === expected.mode
        && (actual.typeId !== Type.Union || (actual.typeIds.length === expected.typeIds.length
          && actual.typeIds.every((id, index) => id === expected.typeIds[index])))
        && actual.children.length === expected.children.length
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
    if (!known.has(type.typeId) && !metadataOnly.has(type.typeId)) throw unsupported();
    let readable = known.has(type.typeId);
    if (type.typeId === Type.Dictionary) {
      if (type.indices?.typeId !== Type.Int || type.dictionary?.typeId === Type.Dictionary) throw malformed();
      inspectField(new arrow.Field('', type.dictionary, true), depth + 1);
    }
    if (type.typeId === Type.Timestamp && type.timezone != null) {
      if (typeof type.timezone !== 'string' || !type.timezone.isWellFormed()) throw malformed();
      charge(align8(Buffer.byteLength(type.timezone) + 5));
    }
    if (type.typeId === Type.Union) charge(align8(type.typeIds.length * 4));
    if (type.typeId === Type.Int && (![8, 16, 32, 64].includes(type.bitWidth) || typeof type.isSigned !== 'boolean')) {
      throw unsupported();
    }
    if (type.typeId === Type.Float && type.precision !== Precision.SINGLE && type.precision !== Precision.DOUBLE) {
      if (type.precision !== Precision.HALF) throw unsupported();
      readable = false;
    }
    charge(256 + align8(Buffer.byteLength(field.name) + 5));
    metadata(field.metadata);
    if (type.typeId === Type.List && type.children.length !== 1) throw malformed();
    if (type.typeId !== Type.Dictionary) {
      for (const child of type.children ?? []) {
        if (!inspectField(child, depth + 1)) readable = false;
      }
    }
    return readable;
  };
  if (!(table.schema instanceof arrow.Schema) || !Array.isArray(table.batches)) throw malformed();
  if (table.batches.length > options.maxBatches) throw exceeds('maxBatches');
  metadata(table.schema.metadata);
  const supported = table.schema.fields.map(field => inspectField(field, 1));
  const projection = supported.includes(false)
    ? supported.flatMap((keep, index) => keep ? [index] : []) : null;
  const schemaBudget = budget;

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

  // Omitted data never reaches the producer writer. Still check the source
  // descriptors and backing stores, including dictionary chunks.
  function inspectSkipped(data, type, length, depth = 1) {
    if (depth > 32 || !(data instanceof arrow.Data) || !sameType(data.type, type)
      || !boundedInteger(length) || data.length !== length || !boundedInteger(data.offset)
      || !boundedInteger(data.offset + length)) throw malformed();
    for (const view of data.buffers) if (view != null) checkView(view);
    for (const view of data.variadicBuffers) checkView(view);
    if (!Number.isSafeInteger(data._nullCount) || data._nullCount < -1 || data._nullCount > length) throw malformed();
    if (type.typeId !== Type.Null && type.typeId !== Type.Union && data._nullCount > 0
      && (data.nullBitmap?.byteLength ?? 0) < Math.ceil((data.offset + length) / 8)) throw malformed();
    if (type.typeId === Type.Dictionary) {
      if (!(data.dictionary instanceof arrow.Vector) || data.children.length
        || !(data.values instanceof type.indices.ArrayType) || data.values.length < length) throw malformed();
      for (const chunk of data.dictionary.data) inspectSkipped(chunk, type.dictionary, chunk.length, depth + 1);
    } else {
      if (data.children.length !== (type.children?.length ?? 0)) throw malformed();
      for (const [i, child] of data.children.entries()) {
        const expected = type.typeId === Type.Struct ? length
          : type.typeId === Type.FixedSizeList ? length * type.listSize : child.length;
        inspectSkipped(child, type.children[i].type, expected, depth + 1);
      }
    }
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
      if (!(offsets instanceof Int32Array) || (length > 0 && offsets.length < length + 1)) throw malformed();
      checkView(offsets);
      charge(align8((length + 1) * 4));
      const start = offsets[0] ?? 0;
      let previous = start;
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
        charge(align8(previous - start));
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
      const child = batch.data.children[index];
      // Arrow JS can retain a zero-length Vector in place of its Data.
      const chunks = batch.numRows === 0 && child instanceof arrow.Vector ? child.data : [child];
      for (const data of chunks) {
        if (supported[index]) inspectData(data, field, batch.numRows);
        else inspectSkipped(data, field.type, batch.numRows);
      }
    }
  }

  function copyData(data) {
    return new arrow.Data(data.type, data.offset, data.length, data._nullCount, data,
      data.children.map(copyData));
  }
  function write(schema, includeData, ceiling) {
    let output;
    try {
      const writer = new arrow.RecordBatchStreamWriter();
      writer.reset(undefined, schema);
      if (includeData) {
        for (const batch of table.batches) {
          if (batch.numRows === 0) continue;
          const selected = projection ? batch.selectAt(projection) : batch;
          writer.write(new arrow.RecordBatch(schema, copyData(selected.data), selected.metadata));
        }
      }
      output = writer.finish().toUint8Array(true);
    } catch {
      throw malformed();
    }
    if (output.byteLength > options.maxIpcBytes) throw exceeds('maxIpcBytes');
    if (output.byteLength > ceiling) throw malformed();
    return output;
  }

  if (!projection) return validateIpc(write(table.schema, true, budget));

  // Bind the original schema first, preserving column indices, aliases,
  // duplicate checks and extra-field policy. A successful match proves the
  // metadata-only columns are ignored. Serialize only the remaining data.
  const check = validateIpc(write(table.schema, false, schemaBudget));
  if (check.stage !== 'data') return check;
  const dataBudget = budget;
  charge(check.copiedIpcBytes);
  const report = validateIpc(write(table.schema.selectAt(projection), true, dataBudget));
  report.copiedIpcBytes += check.copiedIpcBytes;
  report.managedBytes = Math.max(check.managedBytes, report.managedBytes);
  return report;
}

module.exports = { validateTable };
