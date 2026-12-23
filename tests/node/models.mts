import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { tableFromIPC } from 'apache-arrow';
import { field, defineModel, ValidationModel, type ModelFields, type Infer } from 'licanius';

class LineItem extends ValidationModel {
  @field('int64', { gt: 0n })
  quantity!: bigint;
}

class Order extends ValidationModel {
  @field('uint64', { eq: 9007199254740993n })
  order_id!: bigint;

  @field('utf8', { nullable: true })
  note!: string | null;

  @field('list', { item: LineItem })
  items!: readonly LineItem[];

  constructor() { super(); assert.fail('Model constructor called'); }
}

class StaticItem extends ValidationModel {
  static readonly fields = { quantity: { type: 'int64', gt: 0n } } as const satisfies ModelFields;
}

class StaticOrder extends ValidationModel {
  static readonly fields = {
    order_id: { type: 'uint64', eq: 9007199254740993n },
    note: { type: 'utf8', nullable: true },
    items: { type: 'list', item: { type: 'struct', fields: StaticItem.fields } },
  } as const satisfies ModelFields;
}

const order = Order.compile();
const direct = defineModel('Order', StaticOrder.fields);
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
  class WrongTypes extends ValidationModel {
    // @ts-expect-error UInt64 requires bigint.
    @field('uint64') id!: number;
    // @ts-expect-error Nullable fields need an explicit null union.
    @field('utf8', { nullable: true }) title!: string;
    // @ts-expect-error A nullable property requires the rule too.
    @field('utf8') label!: string | null;
    // @ts-expect-error An Int64 bound must be a bigint.
    @field('int64', { gt: 0 }) value!: bigint;
    // @ts-expect-error The type argument cannot be replaced by an option.
    @field('bool', { type: 'bool' }) flag!: boolean;
    // @ts-expect-error Reject misspelled decorator options.
    @field('int32', { gte: 0 }) count!: number;
    // @ts-expect-error The nested class determines the list item type.
    @field('list', { item: LineItem }) lines!: string[];
  }
  // @ts-expect-error A model without fields cannot compile.
  ValidationModel.compile();
  void [missing, rounded, nested, required, unknown];
}

const fixture = (name: string) => readFileSync(join(process.argv[2], name));
assert.equal(order.modelName, 'Order');
for (const plan of [order, direct, StaticOrder.compile()]) {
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
class Id extends ValidationModel {
  @field('uint64', { alias: 'order_id', eq: 9007199254740993n })
  id!: bigint;
}

class WithNote extends Id {
  @field('utf8', { nullable: true })
  note!: string | null;
}

class Override extends WithNote {
  @field('uint64', { alias: 'order_id', eq: 9007199254740992n })
  override id: bigint = 0n;
}

class Container extends ValidationModel {
  @field('struct', { fields: LineItem })
  first!: LineItem;

  @field('list', { item: { type: 'utf8', nullable: true } })
  names!: (string | null)[];
}

const container: Infer<typeof Container> = { first: { quantity: 3n }, names: [null] };
assert.equal(Container.compile().modelName, 'Container');
assert.equal(container.first.quantity, 3n);
const valid = fixture('valid.arrow');
const projection = { extra: 'ignore' } as const;
assert.equal(WithNote.compile(projection).validateIpc(valid).valid, true);
const overridden = Override.compile(projection).validateIpc(valid);
assert.deepEqual(overridden.errors.map(issue => [issue.fieldIndex, issue.path, issue.code]),
  [[0, ['id'], 'not_equal']]);
assert.equal(Id.compile({ ...projection, limits: { maxFields: 1 } }).validateIpc(valid).valid, true);
assert.throws(() => Order.compile({ limits: { maxFields: 3 } }), { code: 'limit_exceeded' });
assert.equal(Order.compile({ limits: { maxFields: 4 } }).validateIpc(valid).valid, true);

assert.throws(() => {
  class Duplicate extends ValidationModel {
    @field('bool')
    @field('bool')
    value!: boolean;
  }
  return Duplicate;
}, { code: 'invalid_contract' });
assert.throws(() => {
  class Invalid extends ValidationModel {
    // @ts-expect-error Static fields cannot define columns.
    @field('bool') static flag: boolean;
  }
  return Invalid;
}, { code: 'invalid_contract' });
assert.throws(() => {
  class Private extends ValidationModel {
    // @ts-expect-error Private fields cannot define columns.
    @field('bool') #flag = false;
  }
  return Private;
}, { code: 'invalid_contract' });
class Mixed extends StaticOrder {
  @field('bool') flag!: boolean;
}
assert.throws(() => Mixed.compile(), { code: 'invalid_contract' });
class OutOfRange extends ValidationModel {
  @field('uint8', { eq: 256 }) score!: number;
}
assert.throws(() => OutOfRange.compile(), { code: 'invalid_contract' });
class NoDecorators extends ValidationModel { quantity!: bigint; }
assert.throws(() => NoDecorators.compile(), { code: 'invalid_contract' });

console.log('Verified TypeScript classes and inferred models on IPC and tables');
