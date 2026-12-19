# Upgrade from Licanius 0.3 to 0.4

**Historical guide.** The examples use the 0.4 API and do not run on 0.13. For current encoded-column declarations, see [encoded Arrow columns](ARROW.md#encoded-columns) and [Upgrade to 0.13](MIGRATIONS.md#upgrade-to-013).

Licanius 0.4.0 keeps the 0.3 Python method signatures and adds direct validation of dictionary and run-end-encoded Arrow columns. Existing flat Arrow and Python-record declarations still use their declared storage and scalar rules. [Install 0.4.0](https://licanius.readthedocs.io/en/v0.4.0/docs/guide/INSTALL/) · [Release record](../releases/0.4.0.md)

## Validate encoded columns directly

In a 0.3 pipeline, decode encoded columns before checking a flat declaration. With 0.4, declare the logical scalar and the exact physical encoding at the field. Keep the flat declaration if the producer already supplies flat storage.

The example compares both paths on the same values. The run-end declaration keeps the lower-bound rule, and its final run contributes two failing rows.

```python
from typing import Annotated

import licanius as lc
import pyarrow as pa
import pyarrow.compute as pc


class FlatReadings(lc.ValidationModel):
    zone: lc.UInt8
    reading: Annotated[lc.Float64, lc.Ge(0.0)]


class EncodedReadings(lc.ValidationModel):
    zone: Annotated[lc.UInt8, lc.Dictionary(lc.Int16)]
    reading: Annotated[lc.Float64, lc.RunEndEncoded(lc.Int32), lc.Ge(0.0)]


zones = pa.DictionaryArray.from_arrays(
    pa.array([0, 1, 0, 1], type=pa.int16()), pa.array([2, 3], type=pa.uint8())
)
readings = pa.RunEndEncodedArray.from_arrays(
    pa.array([2, 4], type=pa.int32()), pa.array([5.0, -1.0], type=pa.float64())
)
names = ["zone", "reading"]

# The 0.3 path decodes before checking the flat declaration.
flat = pa.record_batch([zones.dictionary_decode(), pc.run_end_decode(readings)], names=names)
before = FlatReadings.compile().validate_many(flat, max_errors=1, summarize=True)

# The 0.4 path passes the encoded buffers to an encoded declaration.
encoded = pa.record_batch([zones, readings], names=names)
schema = EncodedReadings.compile()
assert schema.check_schema(encoded.schema).valid
after = schema.validate_many(encoded, max_errors=1, summarize=True)
assert after.error_count == before.error_count == 2
assert after.errors == before.errors
assert after.failure_summary == before.failure_summary
```

Dictionary keys use explicit signed or unsigned integer descriptors. Run ends use `Int16`, `Int32`, or `Int64`. A flat declaration and an encoded producer yield a schema mismatch. [Encoded Arrow semantics](ARROW.md#encoded-columns)

## Recheck staging behavior

- Preflight the actual producer metadata. Verify column names, order, value type, encoding, and index width. Treat a readable mismatch as a schema issue and a malformed encoded layout as `UnsupportedInputError`.
- Verify null handling against the Licanius declaration. A null dictionary key, a referenced null value, and a null run follow the same field nullability rule. For flat inputs with Arrow metadata marked non-nullable, the Licanius field still governs how actual nulls are reported.
- If you set `memory_budget`, recompute the estimate with the same detail cap, summary setting, and worker ceiling. Caps above 1,024 use one call-wide sample buffer and can now use multiple partitions. That buffer reserves the requested capacity even for short input. [Memory and limits](RESOURCES.md)
- Compare exact counts, summaries, and ordered details on representative good and bad inputs. A diff in effective workers or managed capacity can reflect the new strategy. Use fresh readers for each staged comparison.
