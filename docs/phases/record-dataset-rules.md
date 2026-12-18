---
tags:
  - Planned work
search:
  boost: 0.25
---

# Future phase — ordered dataset rules on records and JSON

**Unscheduled proposal.** Part of the [reader API follow-ups](../../ROADMAP.md#reader-api-follow-ups). [ADR-046](../DECISIONS.md#adr-046--2026-12-18--narrow-phase-013-to-the-reader-api) moved this work out of 0.13. Version, implementation and release approval are pending.

**Goal.** Run the same ordered dataset rules (`Monotonic`, `SequenceStep`, group counts and exact group sums) on records and JSON readers that strict Arrow readers already run. A model then gives the same findings on every reader.

**0.13 baseline.** The [0.12.2 dataset matrix](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/API.md#ordered-dataset-rules) limits ordered rules to strict Arrow validation. In 0.13, strict Arrow `validate` and `normalize` keep them. A records or JSON request for a model or compiled plan with dataset rules returns `status="unsupported"` during preparation, before automatic acquisition and without consuming a pass. Scalar, nested, row and item rules run on every reader in 0.13.

## Work and evidence

Assess the engine work before committing to adapter integration. Record and JSON readers need new execution support.

- Map ordered dataset rules to the records and JSON readers. Distinguish a missing rule implementation from a value that has no matching source representation. Enforce the base-model contract even when a format cannot express a particular non-null value. Keep conversion and output support in their own matrices.
- Exercise the shared engine through records, JSON and Arrow with independently authored results. For `lc.SequenceStep("next", lc.FieldRef("order_id"), step=1)`, IDs `[1, 2, 4]` give one `sequence_step` finding at zero-based row 2. Changing 4 to 3 passes. Split before the last row in Arrow and use a one-pass iterator for records. A single record starts a fresh dataset and still finalizes group rules.
- Include monotonicity, nullable adjacency, group count and exact sum, group boundaries across batches, end-of-source finalization, invalid keys and concurrent cell failures. Check exact counts and deterministic order at caps zero and one. Verify fresh state on each pass and cleanup on interrupted input.
- Reserve bounded dataset state before scanning. Measure the additional memory and work against matched routes where available. Never buffer a stream for replay. Document gaps and costs for review. Missing support on either reader blocks this phase.

Repeat the [0.13 report, lifecycle and resource gates](0.13.md#completion-evidence) for the new routes and compare against the installed 0.13 Arrow results.
