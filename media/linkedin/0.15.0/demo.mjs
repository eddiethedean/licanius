// Run with licanius@0.15.0 installed. Rebuild the benchmark input in memory.
import {createHash} from 'node:crypto'
import assert from 'node:assert/strict'
import {Buffer} from 'node:buffer'
const parts = []
for (let i = 0; i < 1_000_000; i++) {
  const bad = i % 997 === 17
  const active = i % 2 === 0
  const id = bad ? 0 : i + 1
  const score = bad ? (active ? -1.5 : 100.5) : i % 100 + 0.5
  parts.push(JSON.stringify({id, score, active}))
}
const bytes = Buffer.from('[' + parts.join(',') + ']')
assert.equal(createHash('sha256').update(bytes).digest('hex'), '75a9f01b780e75963602f8e0310141ae2d08dcb32c4c9f19c3d01d389be90dfc')

// Graphic excerpt
import { lc } from 'licanius'

const Row = lc.object({
  id: lc.uint32().ge(1),
  score: lc.float64().between(0, 100),
  active: lc.boolean()
}).compile()

// bytes is a UTF-8 JSON buffer
const report = Row.validateJson(bytes)
// End excerpt

assert.equal(report.status, 'invalid')
assert.equal(report.rowsExamined, 1_000_000n)
assert.equal(report.errorCount, 2006n)
assert.equal(report.errors.length, 100)
assert.equal(report.truncated, true)
for (const [i, e] of report.errors.entries()) {
  const row = 17 + 997 * Math.floor(i / 2)
  assert.equal(e.row, BigInt(row))
  assert.equal(e.fieldIndex, i % 2)
  assert.equal(e.code, i % 2 && row % 2 ? 'upper_bound' : 'lower_bound')
}
console.log({rows:report.rowsExamined, errorCount:report.errorCount, retained:report.errors.length, truncated:report.truncated})
