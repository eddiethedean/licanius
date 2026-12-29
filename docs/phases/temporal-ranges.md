---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.32 — Temporal and range types

**Planned for [0.32.0](../../ROADMAP.md#0320--temporal-and-range-types).** Check calendar periods, time zones, business days and typed intervals. Apply the [shared type contract](../CONTRACT.md#planned-type-families). API names and examples are proposals. Implementation and release approval are pending.

## First workflow

```python
import licanius as lc

class Report(lc.ValidationModel):
    period: lc.YearMonth
    week: lc.ISOWeek

row = {"period": "2020-12", "week": "2020-W53"}
assert lc.records.read_one(row).validate(Report, coerce=True).valid
bad = dict(row, week="2021-W53")
report = lc.records.read_one(bad).validate(Report, coerce=True)
assert report.error_count == 1 and report.errors[0].field == "week"
```

## 32A — Calendar and zone declarations

Define canonical host values and explicit text grammars for `Year`, `YearMonth`, `Quarter` and `ISOWeek`. Pin year and week numbering, the year domain and the first month for non-calendar quarters. Validate week 53 against the actual ISO week-year.

Distinguish an IANA `TimeZone` identifier from a fixed `UTCOffset`. Require a declared zone database revision when resolving local instants. Reject ambiguous or nonexistent local times unless a policy resolves them. Check `BusinessDate` against an immutable, versioned calendar with an explicit working week, holiday exceptions and coverage window. Never use the process timezone or fetch holiday data during a scan.

## 32B — Intervals

Use `Interval[T]` for a value with two typed endpoints and independent inclusion flags. Keep `lc.Range(lo, hi)` as the existing inclusive constraint on one scalar. Start with ordered integers, dates and timestamps. `DateRange` and `TimestampRange` specialize this representation.

Distinguish unbounded ends, an empty interval and a null field. Reject reversed bounds, mismatched units and invalid inclusion flags. Specify how equal endpoints determine emptiness. Compare timestamps only with compatible precision and zone policies. Preserve flags across normalization and [SQL range mappings](extended-adapter-types.md#35a--sql-dialects).

## 32C — Installed evidence

Exercise leap days, quarter boundaries, week-year rollover, clock changes, zero-length intervals and missing calendar snapshots. Compare independently enumerated dates with both installed bindings. Verify calendar identity survives exchange and unsupported revisions fail before access.

**Primary workload.** 1M periods and intervals across leap years and zone transitions. Isolate calendar setup. Follow the [performance policy](../PERFORMANCE.md#primary-workloads-for-remaining-phases).
