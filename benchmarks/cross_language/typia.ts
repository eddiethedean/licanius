import typia, { tags } from "typia";

interface RecordSchema {
  id: number & tags.Type<"uint32"> & tags.Minimum<1>;
  score: number & tags.Minimum<0> & tags.Maximum<100>;
  active: boolean;
}

export const validateRecord = typia.createValidateEquals<RecordSchema>();
