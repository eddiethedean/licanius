'use strict';

const scanners = new WeakMap();
const domains = {
  i8: [-128, 127], u8: [0, 255], i16: [-32768, 32767], u16: [0, 65535],
  i32: [-2147483648, 2147483647], u32: [0, 4294967295],
  i64: [-(1n << 63n), (1n << 63n) - 1n], u64: [0n, (1n << 64n) - 1n],
};

// Match the shared scalar engine's White_Space set (which differs from trim).
const nonBlank = /[^\u0009-\u000d\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]/u;
function points(text) {
  let length = 0;
  for (let i = 0; i < text.length; i++, length++) {
    if (text.codePointAt(i) > 0xffff) i++;
  }
  return length;
}

// A short string without UTF-16 surrogates is always well formed. Let the
// builtin handle pairs, isolated surrogates and longer strings.
function wellFormed(text) {
  if (text.length > 32) return text.isWellFormed();
  for (let i = 0; i < text.length; i++) {
    if ((text.charCodeAt(i) & 0xf800) === 0xd800) return text.isWellFormed();
  }
  return true;
}

function fixedTextWellFormed(text) {
  if (text.length > 32) return text.isWellFormed();
  // Every surrogate has all the bits in 0xd800 set. Unrelated code units
  // can also set them in combination, so verify every possible match.
  let bits = 0;
  for (let i = 0; i < text.length; i++) bits |= text.charCodeAt(i);
  return (bits & 0xd800) !== 0xd800 || text.isWellFormed();
}

// For flat schemas, check up to eight UTF-16 units inline and leave
// longer values to Node's built-in scanner.
function flatTextWellFormed(text) {
  if (text.length > 8) return text.isWellFormed();
  let bits = 0;
  // Intentional fallthrough. Read exactly the code units present.
  switch (text.length) {
    case 8: bits |= text.charCodeAt(7);
    case 7: bits |= text.charCodeAt(6);
    case 6: bits |= text.charCodeAt(5);
    case 5: bits |= text.charCodeAt(4);
    case 4: bits |= text.charCodeAt(3);
    case 3: bits |= text.charCodeAt(2);
    case 2: bits |= text.charCodeAt(1);
    case 1: bits |= text.charCodeAt(0);
  }
  if ((bits & 0xd800) !== 0xd800) return true;
  // Several ordinary characters can set the mask together. Require
  // each actual high surrogate to be followed by exactly one low one.
  for (let j = 0; j < text.length; j++) {
    const unit = text.charCodeAt(j);
    if ((unit & 0xf800) !== 0xd800) continue;
    if (unit >= 0xdc00 || ++j >= text.length || (text.charCodeAt(j) & 0xfc00) !== 0xdc00) return false;
  }
  return true;
}

// With no lists, counting the full tree (including nullable subtrees)
// bounds both members and key bytes. Divide the remaining payload among
// text fields at three UTF-8 bytes per UTF-16 unit. Crossing this estimate
// only delegates a row to the exact reader, never rejects it.
function fixedTextLimit(root, maxMembers, maxPayload) {
  let members = 0;
  let keyBytes = 0;
  let strings = 0;
  function visit(field) {
    if (++members > maxMembers || field.kind === 'array') return false;
    if (field.kind === 'text') strings++;
    if (field.kind !== 'object') return true;
    for (const child of field.fields) {
      keyBytes += Buffer.byteLength(child.key);
      if (keyBytes > maxPayload || !visit(child)) return false;
    }
    return true;
  }
  if (!visit(root) || !strings) return null;
  return Math.floor((maxPayload - keyBytes) / (3 * strings));
}

function nonemptyTextOnly(field) {
  return field.kind === 'text' && !field.nullable && field.min === 1 &&
    field.max == null && field.minBytes == null && field.maxBytes == null &&
    !field.notBlank && field.prefix == null && field.suffix == null &&
    field.contains == null && !field.members;
}

// The hot loop verifies a prefix of short strings. A surrogate always sets
// every bit in 0xd800. Other code units can set those bits collectively,
// so classify the exceptional row exactly before reporting any failure.
function shortTextScanner(keys, scan, textLimit) {
  const vars = keys.map((_, i) => 'v' + i);
  const bindings = vars.map((v, i) => `const k${i} = keys[${i}];`);
  const reads = vars.map((v, i) => `const ${v} = row[k${i}];`);
  const wrongType = vars.map(v => `typeof ${v} !== 'string'`).join(' || ');
  // Lengths 1..4 become 0..3. Empty or longer strings set higher bits.
  const lengths = vars.map(v => `(${v}.length - 1)`).join(' | ');
  const checks = vars.map(v => `
    mask |= ${v}.charCodeAt(0);
    if (${v}.length > 1) mask |= ${v}.charCodeAt(1);
    if (${v}.length > 2) mask |= ${v}.charCodeAt(2) | ${v}.charCodeAt(${v}.length - 1);`);
  // Share a mask across four rows. Do not advance i until every shape
  // and the combined mask pass. The scalar loop replays an interrupted
  // group from its first row and handles the final one to three rows.
  function checkRow(offset, exit) {
    return `{
      const row = rows[i + ${offset}];
      if (row === null || typeof row !== 'object' || Array.isArray(row) || ArrayBuffer.isView(row)) ${exit}
      ${reads.join('\n')}
      if (${wrongType} || (${lengths}) >>> 2) ${exit}
      ${checks.join('\n')}
      let size = 0;
      for (const key in row) size++;
      if (size !== ${keys.length}) ${exit}
    }`;
  }
  const group = [0, 1, 2, 3].map(offset => checkRow(offset, 'break groups;'));
  const prefix = new Function('keys', `
    "use strict";
    ${bindings.join('\n')}
    return function prefix(rows, i, end) {
      groups: for (; i + 3 < end; i += 4) {
        let mask = 0;
        ${group.join('\n')}
        if ((mask & 0xd800) === 0xd800) break;
      }
      for (; i < end; i++) {
        let mask = 0;
        ${checkRow(0, 'break;')}
        if ((mask & 0xd800) === 0xd800) break;
      }
      return i;
    };
  `)(keys);

  // Only encode complete, exact-shape rows. Zero delegates ambiguous
  // successes, long values and irregular rows to the existing scanner.
  const tooLong = vars.map(v => `${v}.length > 4`).join(' || ');
  const failureBits = vars.map((v, i) =>
    `(!${v}.length ? ${1 << i} : ${v}.isWellFormed() ? 0 : ${1 << (8 + i)})`);
  const failures = new Function('keys', `
    "use strict";
    ${bindings.join('\n')}
    return function failures(row) {
      if (row === null || typeof row !== 'object' || Array.isArray(row) || ArrayBuffer.isView(row)) return 0;
      ${reads.join('\n')}
      if (${wrongType} || ${tooLong}) return 0;
      let size = 0;
      for (const key in row) size++;
      if (size !== ${keys.length}) return 0;
      return ${failureBits.join(' | ')};
    }
  `)(keys);

  // After consecutive failures the remaining rows can still mix empty,
  // malformed and valid values. Count only complete rows, checking length
  // first so empty strings never enter the Unicode scanner.
  const overLimit = vars.map(v => `${v}.length > limit`).join(' || ');
  const countFields = vars.map(v => `if (!${v}.length || !wellFormed(${v})) count++;`);
  const countDense = new Function('keys', 'limit', 'wellFormed', `
    "use strict";
    ${bindings.join('\n')}
    return function countDense(rows, i, end) {
      let count = 0;
      for (; i < end; i++) {
        const row = rows[i];
        if (row === null || typeof row !== 'object' || Array.isArray(row) || ArrayBuffer.isView(row)) break;
        ${reads.join('\n')}
        if (${wrongType} || ${overLimit}) break;
        let size = 0;
        for (const key in row) size++;
        if (size !== ${keys.length}) break;
        ${countFields.join('\n')}
      }
      return [i, count];
    }
  `)(keys, textLimit, flatTextWellFormed);

  return function scanShort(rows, start, end, countOnly) {
    let i = start, count = 0, used = 0;
    let issues, lastFailure;
    while (i < end) {
      // Chunk the generated loop without crossing the native boundary.
      const stop = Math.min(i + 1024, end);
      i = prefix(rows, i, stop);
      if (i === stop) continue;
      let bits = failures(rows[i]);
      if (!bits) break;
      if (countOnly) {
        // Include the second failure exactly once in the dense tail.
        if (lastFailure === i - 1) {
          const [next, tailCount] = countDense(rows, i, end);
          i = next;
          count += tailCount;
          break;
        }
        lastFailure = i;
        while (bits) {
          count++;
          bits &= bits - 1;
        }
      } else {
        // Up to 64 (absolute row, field masks) pairs per native callback.
        issues ??= new Uint32Array(128);
        issues[used++] = i;
        issues[used++] = bits;
      }
      i++;
      if (used === 128) break;
    }
    if (i === start) return scan(rows, start, end, countOnly);
    if (issues) return [7, i - start, issues.subarray(0, used)];
    return [6, i - start, count];
  };
}

function hasList(field) {
  return field.kind === 'array' || (field.kind === 'object' && field.fields.some(hasList));
}

// Only keep small, inert scalar descriptors. Use the same markers as
// snapshot() for unpaired surrogates and BigInts outside one word.
function stage(details, row, leaf, value) {
  if (typeof value === 'string') {
    if (value.length > 32) return false;
    if (!value.isWellFormed()) value = [2];
  } else if (typeof value === 'bigint' && (value < domains.i64[0] || value > domains.u64[1])) {
    value = [3];
  } else if (value === null) {
    return false; // nullability belongs to the enclosing native node
  }
  details.push(row, leaf, value);
  return true;
}

// Only template syntax and compiler-owned indices enter the generated source.
// Names, bounds, BigInts, membership sets and string literals are closure data.
function compile(root, { maxDepth, maxMembers, maxPayload }) {
  const textLimit = fixedTextLimit(root, maxMembers, maxPayload);
  const fixed = textLimit !== null;
  const nested = root.fields.some(field => field.kind === 'object');
  const batch = nested && !hasList(root);
  const checkText = !fixed ? wellFormed : nested ? fixedTextWellFormed : flatTextWellFormed;
  let leaves = 0;
  const names = [];
  const values = [];
  const constants = [];
  const lines = [];
  let serial = 0;
  function constant(value) {
    const name = 'c' + values.length;
    constants.push(`const ${name} = data[${values.length}];`);
    values.push(value);
    return name;
  }

  // No partial row is ever committed. The descriptor reader rechecks the
  // entire row on a limit, irregular shape or need for detailed diagnostics.
  function fallback(condition) {
    lines.push(`if (${condition}) break scanRows;`);
  }
  function finding(condition, value, guard) {
    const detail = batch
      ? `if (!stage(details ??= [8, 0], i, ${leaves++}, ${value})) break scanRows;`
      : 'break scanRows;';
    lines.push(`if (${condition}) {
      ${guard ? `if (${guard}) break scanRows;` : ''}
      if (!countOnly) { ${detail} }
      failed++;
    }`);
  }
  function lengthChecks(expr, min, max) {
    const checks = [];
    if (min != null) checks.push(`${expr} >= ${constant(min)}`);
    if (max != null) checks.push(`${expr} <= ${constant(max)}`);
    return checks;
  }

  function scalar(field, v) {
    const { kind } = field;
    const checks = [];
    let convert = value => value;
    if (kind === 'text') {
      fallback(`typeof ${v} !== 'string'`);
      // Three bytes per UTF-16 unit is an upper bound. Near the limit
      // delegate to the snapshot for exact UTF-8 payload accounting.
      if (fixed) fallback(`${v}.length > ${textLimit}`);
      else fallback(`(payload -= 3 * ${v}.length) < 0`);
      checks.push(`wellFormed(${v})`);
      if (field.min === 1 && field.max == null) {
        checks.push(`${v}.length !== 0`);
      } else if (field.min != null || field.max != null) {
        lines.push(`const n${v} = points(${v});`);
        checks.push(...lengthChecks('n' + v, field.min, field.max));
      }
      if (field.minBytes != null || field.maxBytes != null) {
        lines.push(`const b${v} = bytes(${v});`);
        checks.push(...lengthChecks('b' + v, field.minBytes, field.maxBytes));
      }
      if (field.notBlank) checks.push(`nonBlank.test(${v})`);
      if (field.prefix != null) checks.push(`${v}.startsWith(${constant(field.prefix)})`);
      if (field.suffix != null) checks.push(`${v}.endsWith(${constant(field.suffix)})`);
      if (field.contains != null) checks.push(`${v}.includes(${constant(field.contains)})`);
    } else {
      const big = kind === 'i64' || kind === 'u64';
      if (kind === 'bool') {
        checks.push(`typeof ${v} === 'boolean'`);
      } else {
        convert = big ? BigInt : Number;
        if (kind === 'f32' || kind === 'f64') {
          checks.push(`Number.isFinite(${v})`);
          if (kind === 'f32') checks.push(`Math.fround(${v}) === ${v}`);
        } else if (fixed && kind === 'u32') {
          // Only an in-range integer is unchanged by the unsigned shift.
          // Apply all declared constraints to the original Number.
          checks.push(`typeof ${v} === 'number' && (${v} >>> 0) === ${v}`);
        } else {
          checks.push(big ? `typeof ${v} === 'bigint'` : `Number.isInteger(${v})`);
          const [low, high] = domains[kind];
          field.lower ??= low;
          field.upper ??= high;
        }
        if (field.lower != null) checks.push(`${v} ${field.openLower ? '>' : '>='} ${constant(convert(field.lower))}`);
        if (field.upper != null) checks.push(`${v} ${field.openUpper ? '<' : '<='} ${constant(convert(field.upper))}`);
        if (field.multiple != null) checks.push(`${v} % ${constant(convert(field.multiple))} === ${big ? '0n' : '0'}`);
      }
      if (field.eq != null) checks.push(`${v} === ${constant(convert(field.eq))}`);
      if (field.ne != null) checks.push(`${v} !== ${constant(convert(field.ne))}`);
    }
    if (field.members) checks.push(`${constant(new Set(field.members.map(convert)))}.has(${v})`);
    // Wrong types that can carry payload, children or holes must go through
    // the checked reader even after the report's detail prefix is full.
    const invalid = `!(${checks.join(' && ')})`;
    if (kind === 'text') {
      finding(invalid, v);
    } else {
      finding(invalid, v, `${v} !== null && typeof ${v} !== 'number' &&
        typeof ${v} !== 'boolean' && typeof ${v} !== 'bigint'`);
    }
  }

  function emit(field, expression, depth) {
    const id = serial++;
    const v = 'v' + id;
    if (depth > maxDepth) return false;
    lines.push(`const ${v} = ${expression};`);
    if (field.nullable) lines.push(`if (${v} !== null) {`);
    if (field.kind === 'object') {
      fallback(`${v} === null || typeof ${v} !== 'object' || Array.isArray(${v}) || ArrayBuffer.isView(${v})`);
      const keys = field.fields.map(child => constant(child.key));
      // All fields are required, even nullable ones. After the prototype
      // guard, a missing key reads as undefined and forces a full row
      // recheck, even in count-only mode. Equal width then rules out extras.
      for (const child of field.fields) names.push(child.key);
      if (fixed && keys.length === 1) {
        // The required read below handles an empty object.
        lines.push(`let seen${id} = false;
          for (const key in ${v}) {
            if (seen${id}) break scanRows;
            seen${id} = true;
          }`);
      } else {
        const size = 'size' + id;
        lines.push(`let ${size} = 0; for (const key in ${v}) ++${size};`);
        fallback(`${size} !== ${keys.length}`);
      }
      if (!fixed) {
        const keyBytes = field.fields.reduce((n, child) => n + Buffer.byteLength(child.key), 0);
        fallback(`(remaining -= ${keys.length}) < 0 || (payload -= ${keyBytes}) < 0`);
      }
      for (const [i, child] of field.fields.entries()) {
        if (!emit(child, `${v}[${keys[i]}]`, depth + 1)) return false;
      }
    } else if (field.kind === 'array') {
      fallback(`!Array.isArray(${v}) || (remaining -= ${v}.length) < 0`);
      const length = lengthChecks(v + '.length', field.min, field.max);
      if (length.length) finding(`!(${length.join(' && ')})`);
      const j = 'j' + id;
      lines.push(`for (let ${j} = 0; ${j} < ${v}.length; ${j}++) {`);
      if (!emit(field.item, `${v}[${j}]`, depth + 1)) return false;
      lines.push('}');
    } else {
      scalar(field, v);
    }
    if (field.nullable) lines.push('}');
    return true;
  }

  if (!emit(root, 'rows[i]', 1)) return null;
  // Ordinals follow declaration order, even across skipped nullable objects.
  // Commit only whole rows. Stop when another complete row of failures
  // might exceed the 128-triple native staging limit.
  const commit = batch ? `
    if (failed && !countOnly) {
      committed = details.length;
      if (committed > ${2 + (128 - leaves) * 3}) { i++; break; }
    }` : '';
  const finish = batch ? `
    if (committed) {
      details.length = committed;
      details[1] = i - start;
      return details;
    }` : '';
  try {
    const scan = new Function('data', 'points', 'bytes', 'nonBlank', 'wellFormed', 'stage', `
      "use strict";
      ${constants.join('\n')}
      return function scan(rows, start, end, countOnly) {
        let count = 0, i = start;
        ${batch ? 'let details, committed = 0;' : ''}
        scanRows: for (; i < end; i++) {
          let failed = 0, remaining = ${maxMembers - 1}, payload = ${maxPayload};
          ${lines.join('\n')}
          count += failed;
          ${commit}
        }
        ${finish}
        return i === start ? null : [6, i - start, count];
      };
    `)(values, points, Buffer.byteLength, nonBlank, checkText, stage);
    if (fixed && textLimit >= 4 && names.length <= 8 && root.fields.every(nonemptyTextOnly)) {
      return { scan: shortTextScanner(names, scan, textLimit), names };
    }
    return { scan, names };
  } catch (error) {
    if (error instanceof EvalError) return null;
    throw error;
  }
}

function scanner(plan, limits) {
  if (!scanners.has(plan)) {
    const data = plan.trustedPlan();
    scanners.set(plan, data ? compile(JSON.parse(data), limits) : null);
  }
  const compiled = scanners.get(plan);
  if (!compiled) return null;
  // Trusted records have an ordinary or null prototype. Recheck once per
  // call because Object.prototype can change between uses of a cached plan.
  if (Object.keys(Object.prototype).length) return null;
  for (const name of compiled.names) {
    if (name in Object.prototype) return null;
  }
  return compiled.scan;
}

module.exports = { scanner };
