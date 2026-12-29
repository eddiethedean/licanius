---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.31 — Financial and business types

**Planned for [0.31.0](../../ROADMAP.md#0310--financial-and-business-types).** Validate money, ratios, business identifiers and standard codes. Apply the [shared type contract](../CONTRACT.md#planned-type-families). API names and examples are proposals. Implementation and release approval are pending.

## First workflow

```python
from decimal import Decimal
import licanius as lc

class Invoice(lc.ValidationModel):
    amount = lc.Money(currency="USD", precision=12, scale=2)

row = {"amount": Decimal("12.50")}
assert lc.records.read_one(row).validate(Invoice).valid
bad = dict(row, amount=Decimal("12.501"))
report, output = lc.records.read_one(bad).normalize(Invoice)
assert report.error_count == 1 and output is None
```

The type fixes the currency to USD. For invoices in several currencies, pair each amount with a `CurrencyCode` field and define how the two are bound.

## 31A — Amounts

Build fixed-currency `Money` on [exact decimals](../API.md#temporal-interval-and-decimal-fields). Preserve the currency in the compiled type and artifact. For multi-currency data define an explicit amount-and-code structure. Never infer currency, round values or apply exchange rates. Require compatible currencies and scales for sums and comparisons.

Declare percentage points and fractional ratios separately. Specify inclusive bounds, signed values and a nonzero denominator for rational pairs. Compare using checked exact arithmetic. Test boundary amounts, negative adjustments, scale mismatches and unsupported floating representations.

## 31B — Codes and identifiers

Pin the supported ISO 4217 currency, ISO 3166 country and language code sets by edition, spelling and case. Define the language subtag subset explicitly. Record provenance and redistribution terms for packaged tables. Give artifacts a stable revision identifier and reject an unavailable revision during preparation.

Keep identifiers as text. Specify the IBAN country lengths, ISBN and GTIN forms, check-digit algorithms and permitted separators. Preserve leading zeros. For E.164 phone numbers define the accepted international spelling. Scope validation to the documented syntax, reference data and check digits. No bank, subscriber or product lookup is involved.

## 31C — Installed evidence

Compare exact decimal coefficients and the same reference edition on both bindings. Include a changed or withdrawn code, one altered check digit per supported form and normalized versus rejected input. Exercise cold reference setup and a warm scan. Existing artifacts must retain their original interpretation after a reference update.

**Primary workload.** 1M invoice lines. Measure prepared membership, exact amount checks and identifier parsing separately. Follow the [performance policy](../PERFORMANCE.md#primary-workloads-for-remaining-phases).
