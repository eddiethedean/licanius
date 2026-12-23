import { lc } from 'licanius';

export const Id = lc.uint64().eq(9007199254740993n).alias('order_id');
export const Money = lc.float64().nonnegative().nullable();
export const Identifier = lc.object({ id: Id });
export const plan = Identifier.compile({ extra: 'ignore' });
