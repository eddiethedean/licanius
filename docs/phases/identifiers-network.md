---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.29 — Identifiers and network types

**Planned for [0.29.0](../../ROADMAP.md#0290--identifiers-and-network-types).** Validate native identifiers, addresses and networks. Apply the [shared type contract](../CONTRACT.md#planned-type-families). API names and examples are proposals. Implementation and release approval are pending.

## First workflow

```python
from uuid import UUID
from ipaddress import IPv4Address
import licanius as lc

class Visit(lc.ValidationModel):
    event_id: lc.UUID
    client: lc.IPAddress

text = {"event_id": "01890f3e-7b48-7b27-8b89-5f426ff624f7", "client": "192.0.2.7"}
native = {"event_id": UUID(text["event_id"]), "client": IPv4Address(text["client"])}
assert lc.records.read_one(native).validate(Visit).valid
assert not lc.records.read_one(text).validate(Visit).valid
report, value = lc.records.read_one(text).normalize(Visit, coerce=True)
assert report.valid and value == native
```

Change the address to `192.0.2.256`. Expect one client finding and no normalized output. A filtered CSV pass with conversion must preserve the original admitted spelling.

## 29A — Identifiers

- Give `lc.UUID` a native Python UUID representation and an exact 16-byte identity for exchange. Specify byte order, permitted spellings and version policy. Check the [0.20 Arrow extension](../../ROADMAP.md#0200--canonical-arrow-extensions) separately from plain binary input. Keep `lc.Uuid()` as an independent text constraint.
- Specify the ULID alphabet, case policy, maximum encoded value, binary order and normalized host representation. Reject overflow, truncated inputs and ambiguous characters. Check equivalent encodings against independent vectors.

## 29B — Addresses and names

Distinguish individual addresses from networks. Pin IPv4 and IPv6 parsing, family tags, prefix bounds, IPv4-mapped addresses and scope identifier handling. Reject host bits on strict network input. Never silently truncate a prefix. Specify MAC width and separators. Start hostname and domain checks with explicit ASCII label, length and trailing-dot policies. Perform all checks offline.

## 29C — Installed evidence

Test strict values, explicit decoding and exact normalized round trips in Python and Node. Verify family-sensitive equality for [dataset keys](dataset-fundamentals.md#25a--exact-keys) on each supported domain. Include empty inputs, leading zeros, boundary prefixes, invalid lengths and equal values spanning batches. Document unsupported routes before adding the SQL mappings.

**Primary workload.** 1M identifiers and addresses. Separate strict native checks from text parsing and normalization. Follow the [performance policy](../PERFORMANCE.md#primary-workloads-for-remaining-phases).
