import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { tableFromIPC } from 'apache-arrow';
import { lc, type CompiledContract } from 'licanius';

const Id = lc.uint64().positive();
const LineItem = lc.object({ quantity: lc.int64().positive() });
export const Order = lc.object({
  order_id: Id.eq(9007199254740993n),
  note: lc.string().nullable(),
  items: lc.list(LineItem),
});

type Order = lc.Infer<typeof Order>;
const order = Order.compile({ name: 'Order' });
const row: Order = { order_id: 1n, note: null, items: [{ quantity: 2n }] };
const typed: lc.Infer<typeof order> = row;
const quantity: bigint = typed.items[0].quantity;
const note: string | null = typed.note;
const validator: CompiledContract = order;
void [quantity, note, validator];

export const Money = lc.float64().nonnegative();
export const Product = lc.object({
  id: Id.alias('product_id'),
  price: Money,
  sale: Money.nullable().lt(100),
  discount: lc.float64().between(0, 100),
  contact: lc.string().email(),
  history: lc.list(LineItem.nullable()).minLength(1).nullable(),
  extra: LineItem.nullable(),
});
const product: lc.Infer<typeof Product> = {
  id: 1n, price: 5, sale: null, discount: 0, contact: 'a@example.com',
  history: [null, { quantity: 1n }], extra: null,
};
assert.equal(Product.compile().modelName, 'Model');

if (false) {
  // @ts-expect-error A nullable field is still required.
  const missing: Order = { order_id: 2n, items: [] };
  // @ts-expect-error UInt64 uses bigint.
  const rounded: Order = { ...row, order_id: 2 };
  // @ts-expect-error A nested Int64 also uses bigint.
  const nested: Order = { ...row, items: [{ quantity: 2 }] };
  // @ts-expect-error Nullable text does not narrow to string.
  const required: string = row.note;
  // @ts-expect-error Deriving a nullable price leaves the original required.
  const invalid: lc.Infer<typeof Product> = { ...product, price: null };
  // @ts-expect-error A 64-bit constraint needs an exact bigint.
  Id.gt(0);
  // @ts-expect-error Text fields do not support numeric bounds.
  lc.string().ge(3);
  // @ts-expect-error Lists have unnamed items.
  lc.list(Id.alias('id'));
  // @ts-expect-error Only builders belong in a shape.
  lc.object({ id: 'uint64' });
  // @ts-expect-error Nullable objects are nested fields.
  LineItem.nullable().compile();
  // @ts-expect-error Validation still accepts Arrow data only.
  Order.validateIpc(row);
  void [missing, rounded, nested, required, invalid];
}

const fixture = (name: string) => readFileSync(join(process.argv[2], name));
assert.equal(order.modelName, 'Order');
for (const plan of [order, Order]) {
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
console.log('Verified inferred fluent schemas on IPC and tables');
