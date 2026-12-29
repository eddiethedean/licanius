---
tags:
  - Planned work
search:
  boost: 0.25
---

# Future phase — adapter extensions

**Unscheduled proposal.** Part of the [reader API follow-ups](../../ROADMAP.md#reader-api-follow-ups). Version, implementation and release approval are pending.

Use the [adapter model families](../READERS.md#models-types-and-rules) to add constraints that rely on information specific to a source. Base models retain portable semantics. The 0.13 reader release exposes existing capabilities and family checks.

The [0.21–0.24 field types](../READERS.md#adapter-specific-field-types) and [0.35 extensions](extended-adapter-types.md) have their own scheduled gates. This proposal covers further extensions. Follow the [SQL dialect admission checks](sql-reader.md#sql-dialects) when proposing new database types.

## Candidate rules

| Adapter | Example | Evidence needed |
|---|---|---|
| JSON | Bound the digit count of an integer token. | Check the original token before conversion. Define sign handling and reject unavailable token information. |
| Records | Require an exact built-in value type before conversion. | Distinguish a Boolean, integer, subclass and convertible text even when conversion is enabled. |
| Arrow | Expose additional physical declarations as layouts become available. | Coordinate with the numbered Arrow coverage phases. Preserve their layout, ownership and release gates. |

## Proposed acceptance checks

- Choose rules using real adapter workflows. Define supported source types, strict and converted outcomes, diagnostics and interactions with inherited constraints. Verify direct imports and positive and negative mypy and Pyright examples.
- Compare an accepted and rejected input with an independent oracle for each declaration. Reject misplaced rules even in nested fields or subclasses of portable types. Reject a route missing required source information before acquisition. Never approximate a token check on an already converted value.
- Verify bounded parser work, deterministic findings, unchanged base-model results and explicit support checks on installed adapters. Specify portable contract support or reject unsupported export explicitly. Keep previously released artifact semantics intact.
