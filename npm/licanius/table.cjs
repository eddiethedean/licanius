'use strict';

const { isUtf8 } = require('node:buffer');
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

function validateTable(table, options, bytes, ErrorType, validateIpc, direct) {
  const arrow = arrowFor(table, ErrorType);
  const { Type, Precision, IntervalUnit, UnionMode } = arrow;
  const malformed = () => new ErrorType('invalid_table', 'Malformed Apache Arrow JS table', 'ArrowInputError');
  const unsupported = () => new ErrorType('unsupported_table_layout', 'Unsupported Arrow JS table layout or metadata', 'UnsupportedInputError');
  const exceeds = name => new ErrorType('limit_exceeded', `${name} exceeds its configured ceiling`, 'LimitExceededError');

  // Charge the V5 schema message plus the final continuation and EOS words.
  // For the pinned writer, a schema field uses fewer than 256 FlatBuffer
  // bytes excluding its name and custom metadata. Each string and map entry
  // is charged for its UTF-8 bytes, offset, length, padding and terminator.
  let budget = 264;
  const charge = value => {
    if (direct) return;
    budget += value;
    if (!Number.isSafeInteger(budget) || budget > options.maxIpcBytes) throw exceeds('maxIpcBytes');
  };
  const boundedInteger = value => Number.isSafeInteger(value) && value >= 0 && value <= 0x7fff_ffff;
  const known = new Set([Type.Null, Type.FixedSizeBinary, Type.Int, Type.Float, Type.Bool, Type.Binary, Type.Utf8, Type.LargeUtf8, Type.Struct, Type.List,
    Type.Map, Type.FixedSizeList, Type.LargeList, Type.Union]);
  // These producer types can be described by the IPC schema writer.
  // They cannot supply values to the initial JS table validation route.
  const metadataOnly = new Set([Type.Dictionary, Type.Date, Type.Time, Type.Timestamp,
    Type.Duration, Type.Interval, Type.Decimal, Type.LargeBinary, Type.BinaryView, Type.Utf8View]);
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
  const sameMetadata = (a, b) => {
    if (a === b) return true;
    if (a.size !== b.size) return false;
    for (const [key, value] of a) if (b.get(key) !== value) return false;
    return true;
  };
  const sameField = (a, b) => a === b || (a.name === b.name && a.nullable === b.nullable
    && sameMetadata(a.metadata, b.metadata) && sameType(a.type, b.type));

  const metadata = (entries, schema = true) => {
    if (!(entries instanceof Map)) throw malformed();
    for (const [key, value] of entries) {
      if (typeof key !== 'string' || typeof value !== 'string'
        || !key.isWellFormed() || !value.isWellFormed()) throw malformed();
      if (schema && (key === 'ARROW:extension:name' || key === 'ARROW:extension:metadata')) throw unsupported();
      if (!direct) charge(96 + align8(Buffer.byteLength(key) + 5) + align8(Buffer.byteLength(value) + 5));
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
      if (type.indices?.typeId !== Type.Int || (!direct && type.dictionary?.typeId === Type.Dictionary)) throw malformed();
      readable = inspectField(new arrow.Field('', type.dictionary, true), depth + 1);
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
    }
    charge(256 + align8(Buffer.byteLength(field.name) + 5));
    metadata(field.metadata, false);
    if ([Type.List, Type.LargeList, Type.FixedSizeList, Type.Map].includes(type.typeId)
      && type.children.length !== 1) throw malformed();
    if (type.typeId === Type.FixedSizeList && !boundedInteger(type.listSize)) throw malformed();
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
  const projection = !direct && supported.includes(false)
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

  function inspectOffsets(data, OffsetArray, end, write) {
    const offsets = data.valueOffsets;
    const { length } = data;
    if (!(offsets instanceof OffsetArray) || (length > 0 && offsets.length < length + 1)) throw malformed();
    const start = offsets[0] ?? 0;
    let previous = start;
    if (previous < 0) throw malformed();
    for (let index = 1; index <= length; index++) {
      if (offsets[index] < previous) throw malformed();
      previous = offsets[index];
    }
    if (previous > end) throw malformed();
    if (write) charge(align8((length + 1) * OffsetArray.BYTES_PER_ELEMENT));
    return previous - start;
  }

  function inspectData(data, type, length, write, depth = 1, dictionaryValue = false) {
    if (depth > 32 || !(data instanceof arrow.Data) || !sameType(data.type, type)
      || !boundedInteger(length) || data.length !== length || !boundedInteger(data.offset)
      || !boundedInteger(data.offset + length)) throw malformed();

    for (const view of data.buffers) if (view != null) checkView(view);
    const kind = type.typeId;
    const viewType = kind === Type.BinaryView || kind === Type.Utf8View;
    if (viewType) {
      for (const view of data.variadicBuffers) {
        if (!types.isUint8Array(view)) throw malformed();
        checkView(view);
      }
    } else if (data.variadicBuffers.length) throw malformed();
    if (kind !== Type.Union && data.typeIds?.length) throw malformed();
    if (kind !== Type.Dictionary && data.dictionary) throw malformed();

    if (!Number.isSafeInteger(data._nullCount) || data._nullCount < -1
      || data._nullCount > length) throw malformed();
    const bitmapBytes = Math.ceil((data.offset + length) / 8);
    const checkedNulls = (dictionaryValue && kind !== Type.Null && kind !== Type.Union && kind !== Type.Dictionary)
      || kind === Type.FixedSizeBinary || (kind === Type.Float && type.precision === Precision.HALF);
    if (kind !== Type.Null && kind !== Type.Union
      && (data._nullCount > 0 || ((checkedNulls || data._nullCount === -1) && data.nullBitmap?.length))
      && (!types.isUint8Array(data.nullBitmap) || data.nullBitmap.byteLength < bitmapBytes)) throw malformed();

    // The writer trusts a cached zero and can omit a bitmap with real nulls.
    let nulls = kind === Type.Null ? length : data._nullCount;
    if (checkedNulls || (write && nulls === -1)) {
      nulls = new arrow.Data(data.type, data.offset, length, -1, data).nullCount;
      if (data._nullCount !== -1 && data._nullCount !== nulls) throw malformed();
    }
    if (kind === Type.Null && data._nullCount !== -1 && data._nullCount !== length) throw malformed();
    if (write) {
      // Each field can contribute one node and at most three buffer descriptors.
      charge(128);
      if (!boundedInteger(nulls) || nulls > length) throw malformed();
      // The writer pads the entire bitmap view, even for a one-row slice.
      if (nulls && kind !== Type.Null) charge(align8(data.nullBitmap.byteLength));
    }

    const children = type.children ?? [];
    if (kind === Type.Dictionary) {
      if (!(data.dictionary instanceof arrow.Vector) || data.children.length
        || !(data.values instanceof type.indices.ArrayType) || data.values.length < length) throw malformed();
      if (write) charge(align8(length * type.indices.ArrayType.BYTES_PER_ELEMENT));
      for (const chunk of data.dictionary.data) {
        // The writer may emit a replacement or a delta for each chunk.
        if (write) charge(256);
        inspectData(chunk, type.dictionary, chunk.length, write, depth + 1, true);
      }
      if (write) checkKeys(data);
      return;
    }
    if (data.children.length !== children.length) throw malformed();
    if (kind === Type.Null) return;

    if (kind === Type.List || kind === Type.LargeList || kind === Type.Map) {
      const child = data.children[0];
      inspectOffsets(data, kind === Type.LargeList ? BigInt64Array : Int32Array, child.length, write);
      // The writer can slice the child again. Charge its whole original view.
      inspectData(child, children[0].type, child.length, write, depth + 1, dictionaryValue);
      if (kind === Type.Map) checkEntries(child);
      return;
    }
    if (kind === Type.Struct || kind === Type.FixedSizeList || kind === Type.Union) {
      const sparse = kind === Type.Union && type.mode === UnionMode.Sparse;
      if (kind === Type.Union && (!(data.typeIds instanceof Int8Array) || data.typeIds.length < length
        || (!sparse && (!(data.valueOffsets instanceof Int32Array) || data.valueOffsets.length < length)))) throw malformed();
      if (kind === Type.Union) {
        checkUnion(data);
        // The pinned writer emits both complete typed-array views.
        if (write) charge(align8(viewLength.call(data.typeIds))
          + (sparse ? 0 : align8(viewLength.call(data.valueOffsets))));
      }
      for (const [i, child] of data.children.entries()) {
        let expected = length;
        if (kind === Type.FixedSizeList) expected *= type.listSize;
        else if (kind === Type.Union && !sparse) expected = child.length;
        inspectData(child, children[i].type, expected, write, depth + 1, dictionaryValue);
      }
      return;
    }
    const values = data.values;
    if (!(values instanceof type.ArrayType)) throw malformed();
    if (kind === Type.Binary || kind === Type.Utf8 || kind === Type.LargeBinary || kind === Type.LargeUtf8) {
      const large = kind === Type.LargeBinary || kind === Type.LargeUtf8;
      const size = inspectOffsets(data, large ? BigInt64Array : Int32Array, values.length, write);
      // The checked span fits in the backing byte array, even for 64-bit offsets.
      if (write) charge(align8(Number(size)));
      return;
    }
    if (kind === Type.Bool) {
      if (values.byteLength < bitmapBytes) throw malformed();
      if (write) charge(align8(nulls >= length ? Math.ceil(length / 8) : values.byteLength));
      return;
    }

    // Widths for metadata-only fixed layouts follow the pinned producer.
    let stride = 1;
    if (kind === Type.Decimal) stride = type.bitWidth / 32;
    else if (kind === Type.Interval) stride = type.unit === IntervalUnit.MONTH_DAY_NANO ? 4 : 1 + type.unit;
    else if (kind === Type.FixedSizeBinary) stride = type.byteWidth;
    else if (viewType) stride = 16;
    if (!boundedInteger(stride) || data.stride !== stride || values.length < length * stride) throw malformed();
    if (write) charge(align8(length * stride * values.BYTES_PER_ELEMENT));
  }

  for (const batch of table.batches) {
    charge(256);
    if (!(batch instanceof arrow.RecordBatch) || !boundedInteger(batch.numRows)
      || batch.schema.fields.length !== table.schema.fields.length
      || !sameMetadata(batch.schema.metadata, table.schema.metadata)
      || batch.data.children.length !== table.schema.fields.length) throw malformed();
    if (batch.numRows !== 0) metadata(batch.metadata, false);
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
        inspectData(data, field.type, batch.numRows, !direct && supported[index]);
        // Empty batches never reach the writer but can carry live dictionary values.
        if (batch.numRows === 0 && supported[index]) checkDiscarded(data);
      }
    }
  }

  // The IPC writer never sees these fields. Walk their already checked
  // physical trees only after the original schema has matched.
  function checkDiscarded(data) {
    const { type, children, dictionary } = data;
    const kind = type.typeId;
    if (kind === Type.Dictionary) checkKeys(data);
    else if (kind === Type.Utf8 || kind === Type.LargeUtf8) {
      checkPresent(data, row => {
        const start = Number(data.valueOffsets[row]);
        const end = Number(data.valueOffsets[row + 1]);
        if (!isUtf8(new Uint8Array(bufferOf.call(data.values), viewOffset.call(data.values) + start, end - start))) {
          throw malformed();
        }
      });
    } else if (kind === Type.Union) checkUnion(data);
    else if (kind === Type.BinaryView || kind === Type.Utf8View) checkViews(data);
    for (const child of children) checkDiscarded(child);
    if (dictionary) for (const chunk of dictionary.data) checkDiscarded(chunk);
  }

  // Arrow JS slices value views but retains the original bitmap.
  function checkPresent(data, check) {
    const { nullBitmap, length, offset } = data;
    if (nullBitmap?.length && (!types.isUint8Array(nullBitmap)
      || nullBitmap.byteLength < Math.ceil((offset + length) / 8))) throw malformed();
    let nulls = 0;
    for (let row = 0; row < length; row++) {
      const bit = offset + row;
      if (nullBitmap?.length && !(nullBitmap[bit >> 3] & (1 << (bit & 7)))) nulls++;
      else check(row);
    }
    if (data._nullCount !== -1 && data._nullCount !== nulls) throw malformed();
  }

  // Read the bitmap directly. A cached zero can hide nulls from the writer,
  // and a projected map may never reach IPC. Ignore inactive union arms.
  function checkEntries(entries) {
    if (entries.type.typeId !== Type.Struct || entries.children.length !== 2) throw malformed();
    const keys = entries.children[0];
    for (let row = 0; row < entries.length; row++) {
      requirePresent(entries, row);
      requirePresent(keys, row);
    }
  }

  function requirePresent(data, row) {
    while (data.type.typeId === Type.Union) {
      const index = data.type.typeIds.indexOf(data.typeIds[row]);
      if (data.type.mode === UnionMode.Dense) row = data.valueOffsets[row];
      data = data.children[index];
    }
    if (!boundedInteger(row) || row >= data.length) throw malformed();
    const bit = data.offset + row;
    if (data.type.typeId === Type.Null || (data.nullBitmap?.length
      && (!types.isUint8Array(data.nullBitmap) || !(data.nullBitmap[bit >> 3] & (1 << (bit & 7)))))) {
      throw malformed();
    }
    if (data.type.typeId === Type.Dictionary) {
      let index = Number(data.values[row]);
      for (const chunk of data.dictionary.data) {
        if (index < chunk.length) return requirePresent(chunk, index);
        index -= chunk.length;
      }
      throw malformed();
    }
  }

  function checkKeys(data) {
    const { values, dictionary } = data;
    // The vector caches its length. Its chunks hold the actual values.
    const size = dictionary.data.reduce((sum, chunk) => sum + chunk.length, 0);
    checkPresent(data, row => {
      if (values[row] < 0 || values[row] >= size) throw malformed();
    });
  }

  function checkUnion({ type, typeIds, valueOffsets, children, length }) {
    const dense = type.mode !== UnionMode.Sparse;
    const sizes = new Map(children.map((child, index) => [type.typeIds[index], child.length]));
    for (let row = 0; row < length; row++) {
      const slot = dense ? valueOffsets[row] : row;
      // An undeclared type id has no size, so the comparison fails.
      if (slot < 0 || !(slot < sizes.get(typeIds[row]))) throw malformed();
    }
  }

  function checkViews(data) {
    const { type: { typeId: kind }, values, variadicBuffers } = data;
    const slots = new DataView(bufferOf.call(values), viewOffset.call(values), viewLength.call(values));
    checkPresent(data, row => {
      const slot = row * 16;
      const size = slots.getInt32(slot, true);
      if (size < 0) throw malformed();
      let buffer = values;
      let start = slot + 4;
      if (size <= 12) {
        for (let i = size; i < 12; i++) if (values[start + i] !== 0) throw malformed();
      } else {
        const index = slots.getInt32(slot + 8, true);
        start = slots.getInt32(slot + 12, true);
        if (index < 0 || index >= variadicBuffers.length || start < 0) throw malformed();
        buffer = variadicBuffers[index];
        if (start + size > viewLength.call(buffer)) throw malformed();
        for (let i = 0; i < 4; i++) if (values[slot + 4 + i] !== buffer[start + i]) throw malformed();
      }
      if (kind === Type.Utf8View) {
        const span = new Uint8Array(bufferOf.call(buffer), viewOffset.call(buffer) + start, size);
        if (!isUtf8(span)) throw malformed();
      }
    });
  }

  // List and Map assembly slices children again, even for full ranges.
  // Apply the same fixes on those slices as on the initial private copy.
  class WriterData extends arrow.Data {
    slice(offset, length) {
      return prepare(super.slice(offset, length));
    }
  }

  function prepare(data) {
    // A Null slice has no bitmap from which to recover an unknown count.
    if (data.type.typeId === Type.Null) data._nullCount = data.length;
    // Dense tags and offsets are already sliced. Keep their original child
    // coordinates so the writer cannot compact away gaps between selections.
    if (data.type.typeId === Type.Union && data.type.mode === UnionMode.Dense) data.offset = 0;
    return data;
  }

  function copyBatch(root) {
    // The writer recognizes deltas by first-chunk identity alone. Give each
    // batch private descriptors so a shared prefix cannot hide a replacement.
    // Keep vectors shared within the batch for fields using the same ID.
    const dictionaries = new Map();
    function copyData(data) {
      const source = data.dictionary;
      let dictionary;
      if (source) {
        dictionary = dictionaries.get(source);
        if (!dictionary) {
          dictionary = new arrow.Vector(source.data.map(copyData));
          dictionaries.set(source, dictionary);
        }
      }
      return prepare(new WriterData(data.type, data.offset, data.length, data._nullCount, data,
        data.children.map(copyData), dictionary));
    }
    return copyData(root);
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
          writer.write(new arrow.RecordBatch(schema, copyBatch(selected.data), selected.metadata));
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

  if (direct) return direct({ arrow, unsupported });
  if (!projection) return validateIpc(write(table.schema, true, budget));

  // Bind the original schema first, preserving column indices, aliases,
  // duplicate checks and extra-field policy. A successful match proves the
  // metadata-only columns are ignored. Serialize only the remaining data.
  const check = validateIpc(write(table.schema, false, schemaBudget));
  if (check.stage !== 'data') return check;
  for (const batch of table.batches) {
    for (const [index, child] of batch.data.children.entries()) {
      if (supported[index]) continue;
      if (child instanceof arrow.Vector) {
        for (const chunk of child.data) checkDiscarded(chunk);
      } else checkDiscarded(child);
    }
  }
  const dataBudget = budget;
  charge(check.copiedIpcBytes);
  const report = validateIpc(write(table.schema.selectAt(projection), true, dataBudget));
  report.copiedIpcBytes += check.copiedIpcBytes;
  report.managedBytes = Math.max(check.managedBytes, report.managedBytes);
  return report;
}

function decode(input, ErrorType, bytes) {
  return arrowFor(input, ErrorType).tableFromIPC(bytes);
}

module.exports = { validateTable, decode };
