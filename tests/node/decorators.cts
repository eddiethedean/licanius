import licanius = require('licanius');

class Identifier extends licanius.ValidationModel {
  @licanius.field('uint64', { alias: 'order_id', eq: 9007199254740993n })
  id!: bigint;
}

export const plan = Identifier.compile({ extra: 'ignore' });
