import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { tableFromIPC } from 'apache-arrow';
import { defineModel, ValidationModel, type ModelFields, type Infer } from 'licanius';

class LineItem extends ValidationModel {
  static readonly fields = { quantity: { type: 'int64', gt: 0n } } as const satisfies ModelFields;
}

class Order extends ValidationModel {
  static readonly fields = {
    order_id: { type: 'uint64', eq: 9007199254740993n },
    note: { type: 'utf8', nullable: true },
    items: { type: 'list', item: { type: 'struct', fields: LineItem.fields } },
  } as const satisfies ModelFields;
}

const order = Order.compile();
const direct = defineModel('Order', Order.fields);
type OrderRow = Infer<typeof Order>;
const row: OrderRow = { order_id: 1n, note: null, items: [{ quantity: 2n }] };
const typed: Infer<typeof order> = row;
const equivalent: Infer<typeof direct> = typed;
const quantity: bigint = equivalent.items[0].quantity;
const note: string | null = equivalent.note;
void [quantity, note];

if (false) {
  // @ts-expect-error A nullable field is still required.
  const missing: OrderRow = { order_id: 2n, items: [] };
  // @ts-expect-error UInt64 uses bigint.
  const rounded: OrderRow = { ...row, order_id: 2 };
  // @ts-expect-error A nested Int64 also uses bigint.
  const nested: OrderRow = { ...row, items: [{ quantity: 2 }] };
  // @ts-expect-error Nullable text does not narrow to string.
  const required: string = row.note;
  // @ts-expect-error Invalid class field type.
  const unknown = { item: { type: 'unknown' } } as const satisfies ModelFields;
  // @ts-expect-error A 64-bit constraint needs an exact bigint.
  defineModel('Number', { id: { type: 'uint64', eq: 1 } });
  // @ts-expect-error Text fields do not support numeric bounds.
  defineModel('Invalid', { name: { type: 'utf8', ge: 3 } });
  // @ts-expect-error Check unknown rules on nested items too.
  defineModel('Invalid', { values: { type: 'list', item: { type: 'int32', gte: 3 } } });
  // @ts-expect-error A model without fields cannot compile.
  ValidationModel.compile();
  void [missing, rounded, nested, required, unknown];
}

const fixture = (name: string) => readFileSync(join(process.argv[2], name));
assert.equal(order.modelName, 'Order');
for (const plan of [order, direct]) {
  assert.equal(plan.validateIpc(fixture('valid.arrow')).valid, true);
  const input = fixture('invalid.arrow');
  for (const report of [plan.validateIpc(input), plan.validateTable(tableFromIPC(input))]) {
    assert.equal(report.errorCount, 3n);
    assert.deepEqual(report.errors.map(issue => [issue.row, issue.path, issue.code]), [
      [1n, ['order_id'], 'not_equal'],
      [2n, ['items', 0, 'quantity'], 'lower_bound'],
      [3n, ['order_id'], 'not_equal'],
    ]);
  }
}
console.log('Verified TypeScript classes and inferred models on IPC and tables');
