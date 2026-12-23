import typia, { tags } from "typia";
import { wellFormed } from "./unicode.js";

interface RecordSchema {
  id: number & tags.Type<"uint32"> & tags.Minimum<1>;
  score: number & tags.Minimum<0> & tags.Maximum<100>;
  active: boolean;
}

export const validateRecord = typia.createValidateEquals<RecordSchema>();

// Keep full-width endpoints out of Number literals in generated checks.
type OrderId = bigint & tags.TagBase<{
  target: "bigint";
  kind: "orderId";
  value: true;
  validate: "9007199254740993n <= $input && $input <= 18446744073709551615n";
  exclusive: true;
}>;
type Cents = bigint & tags.TagBase<{
  target: "bigint";
  kind: "cents";
  value: true;
  validate: "1n <= $input && $input <= 9223372036854775807n";
  exclusive: true;
}>;
type Name = string & tags.MinLength<1>;
// Keep a local binding for the expression emitted by the transformer.
const checkUnicode = wellFormed;
type UnicodeName = Name & tags.TagBase<{
  target: "string";
  kind: "wellFormed";
  value: true;
  validate: "checkUnicode($input)";
  exclusive: true;
}>;
type Positive = number & tags.Type<"uint32"> & tags.Minimum<1>;

export const validateExtended = {
  strings: typia.createValidateEquals<{ name: Name; city: Name }>(),
  stringsUnicode: typia.createValidateEquals<{ name: UnicodeName; city: UnicodeName }>(),
  nestedUnicode: typia.createValidateEquals<{ customer: { id: Positive; name: UnicodeName } }>(),
  bigint: typia.createValidateEquals<{ id: OrderId; cents: Cents }>(),
  nested: typia.createValidateEquals<{ customer: { id: Positive; name: Name } }>(),
  arrays: typia.createValidateEquals<{ values: Positive[] & tags.MinItems<1> }>(),
  orders: typia.createValidateEquals<{
    id: OrderId;
    customer: { name: Name };
    items: { sku: Name; quantity: Positive }[] & tags.MinItems<1>;
  }>(),
};
