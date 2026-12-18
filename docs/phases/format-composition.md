---
tags:
  - Planned work
search:
  boost: 0.25
---

# Future phase — advanced format composition

**Unscheduled proposal.** Part of the [reader API follow-ups](../../ROADMAP.md#reader-api-follow-ups). Version, implementation and release approval are pending.

Extend the [records workflow](../READERS.md#shared-formats-and-embedded-data) to JSON objects and arrays stored in declared Arrow UTF-8 columns. Evaluate other source and format combinations individually. Each requires an explicit binding, supported layouts and independent evidence. No standalone codec or user callback is required.

## Proposed workflow

Reuse the [receipt model](../READERS.md#normalized-embedded-values) with an Arrow table containing a `data` text column. Configure the JSON format for that field, validate in strict mode, and normalize with explicit conversion. A text quantity should fail strict validation. Successful conversion should return an Arrow struct with a typed count and no ignored fields. Keep the user's original table unchanged.

## Proposed acceptance checks

- Specify the column layouts, offsets, target struct and list types, missing dependencies and conflicts with `text_sources`. Resolve overrides and model defaults before acquisition. Reject unsupported combinations without exporting a stream.
- Compare with equivalent native Arrow children and embedded JSON in records. Test outer row and inner paths, alias modes, null parents, duplicate keys, malformed payloads, hostile depth, slicing, empty batches and late errors. Keep one diagnostic cap and exact counts.
- Preserve layout across batches and normalized output ownership after source release. Verify checked reservations for scratch and separate output charges for child buffers, offsets and bitmaps. Cover one-pass consumption, exact fits, overflow, failure cleanup and no partial output or fallback to raw text.
- Measure parsing, copying and retained buffers separately on installed adapters. Record the cost against equivalent native inputs without claiming a matched speedup.
