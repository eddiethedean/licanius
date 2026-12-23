'use strict';

// Native compilation resolves physical widths and constraints first. Only
// generate fixed syntax, loop-local indices and finite numeric literals.
// All property names, including aliases from loaded contracts, stay data.
const scanners = new WeakMap();

function compile(keys, fields) {
  const names = [];
  const shape = [];
  const missing = [];
  const checks = [];
  for (let i = 0; i < fields.length; i++) {
    const { kind, nullable, lower, openLower, upper, openUpper } = fields[i];
    names.push(`const k${i} = keys[${i}];`);
    shape.push(`own[${i}] !== k${i}`);
    missing.push(`!own.includes(k${i})`);
    const v = `v${i}`;
    let valid;
    switch (kind) {
      case 'bool': valid = `typeof ${v} === 'boolean'`; break;
      case 'int': valid = `Number.isInteger(${v})`; break;
      case 'f32': valid = `Number.isFinite(${v}) && Math.fround(${v}) === ${v}`; break;
      case 'f64': valid = `Number.isFinite(${v})`; break;
      default: return null;
    }
    if (lower !== undefined) {
      if (!Number.isFinite(lower)) return null;
      valid += ` && ${v} ${openLower ? '>' : '>='} ${lower}`;
    }
    if (upper !== undefined) {
      if (!Number.isFinite(upper)) return null;
      valid += ` && ${v} ${openUpper ? '<' : '<='} ${upper}`;
    }
    if (nullable) valid = `${v} === null || (${valid})`;
    // Strings, lists and other unexpected representations still require
    // the general snapshot's payload, depth and member checks.
    checks.push(`
      const ${v} = row[k${i}];
      if (!(${valid})) {
        if (!countOnly || (${v} !== null && typeof ${v} !== 'boolean' && typeof ${v} !== 'number')) break;
        failed++;
      }`);
  }

  // Stop before a row requiring diagnostics or fallback. Only commit its
  // count after every field has been checked. Rust owns the report and cap.
  try {
    return new Function('keys', `
      "use strict";
      ${names.join('\n')}
      return function scan(rows, start, end, countOnly) {
        let count = 0, i = start;
        for (; i < end; i++) {
          const row = rows[i];
          if (row === null || typeof row !== 'object' || Array.isArray(row)) break;
          const own = Object.keys(row);
          if (own.length !== ${fields.length}) break;
          if ((${shape.join(' || ')}) && (${missing.join(' || ')})) break;
          let failed = 0;
          ${checks.join('\n')}
          count += failed;
        }
        return i === start ? null : [6, i - start, count];
      };
    `)(keys);
  } catch (error) {
    // Node can disable dynamic compilation. Keep the checked route available.
    if (error instanceof EvalError) return null;
    throw error;
  }
}

function scanner(plan, keys) {
  if (!scanners.has(plan)) {
    const fields = plan.trustedFields();
    scanners.set(plan, fields ? compile(keys, fields) : null);
  }
  return scanners.get(plan);
}

module.exports = { scanner };
