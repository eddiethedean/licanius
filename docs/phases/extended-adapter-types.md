---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.35 — Extended adapter types

**Planned for [0.35.0](../../ROADMAP.md#0350--extended-adapter-types).** Require source-specific encodings and SQL dialect declarations. Apply the [shared type contract](../CONTRACT.md#planned-type-families). API names and examples are proposals. Implementation and release approval are pending.

## First workflow

```python
import licanius as lc

class Network(lc.sql.Model):
    network = lc.sql.postgresql.CIDR()

def validate_networks(stmt, conn):
    reader = lc.sql.read(stmt, connection=conn)
    return reader.validate(Network)
```

Use a typed PostgreSQL CIDR projection containing `192.0.2.0/24`. Expect success with a qualified driver. Cast the projection to text and expect a metadata mismatch even if the spelling is identical. Reuse the compiled model against MySQL and require an unsupported decision with zero statements.

## 35A — SQL dialects

Keep the [0.23 dialect rules](sql-reader.md#sql-dialects). Check the declared SQLAlchemy projection plus the actual connection dialect. Qualify each entry against a real server and pinned driver. Keep Python value checks independent from expression metadata.

| Namespace | Planned types | Evidence to verify |
|---|---|---|
| `lc.sql.postgresql` | `UUID`, `JSONB`, `INET`, `CIDR`, `ARRAY`, `Range`, `Enum` | Native UUID mapping, JSON null versus SQL null, host versus network values, array elements and dimensions, range flags, enum identity and labels |
| `lc.sql.mysql` | `UnsignedInteger`, `Enum`, `Set`, `Year` | Signedness and width, ordered labels, set members, year boundaries and server modes |
| `lc.sql.mssql` | `UniqueIdentifier`, `Money`, `DateTimeOffset`, `RowVersion` | UUID representation, exact scale, preserved offset, and opaque version bytes |

Distinguish SQL storage from business concepts. For example, SQL Server `Money` does not supply a currency code. Compare range declarations with [typed intervals](temporal-ranges.md#32b--intervals). Reject unavailable evidence if a driver discards required distinctions. Pin exact mappings before implementation, including unsupported dialect variants and result processors.

## 35B — Files and Spark

| Namespace | Planned types | Acceptance pair |
|---|---|---|
| `lc.csv` | `FixedWidthString`, `FormattedDate`, `FormattedDecimal`, `BooleanToken` | Equivalent values with different widths, date orders, decimal separators and Boolean spellings. Specify bytes versus code points and the grammar after CSV unquoting. |
| `lc.parquet` | `FixedLenByteArray`, `Int96Timestamp`, `LogicalType`, `PhysicalType` | Matching decoded Arrow values with different footer leaf widths, timestamp storage or annotations. Require exact leaf binding before decoding. |
| `lc.spark` | `DecimalType`, `ArrayType`, `MapType`, `StructType`, `TimestampNTZType` | Different precision, scale, element or value nullability, struct order and timestamp semantics. Verify the resolved schema and execution plan separately. |

Apply the [shared reader contract](../READERS.md#adapter-specific-field-types). Preserve explicit conversion and original admitted rows. Validate nested Spark values only after the corresponding worker expressions pass parity checks. Schema support alone cannot authorize a row plan.

## 35C — Installed evidence

Run the declared server and producer matrix with empty, valid, conflicting and unavailable metadata. Test typed casts, aliases, unsupported variants, session settings and driver upgrades. Exercise exact preflight, standalone imports, optional dependencies and cleanup on rejection. Compare portable controls in Python and Node. For each host-only requirement, reject lossy export or unsupported execution on other routes.

**Primary workload.** 1M equivalent values per reader. Isolate metadata binding, token checks and decoding from logical validation. Follow the [performance policy](../PERFORMANCE.md#primary-workloads-for-remaining-phases).
