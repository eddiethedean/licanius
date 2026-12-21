---
name: licanius-performance-evidence
description: Run or review Licanius benchmarks, performance regressions, and resource evidence against the applicable phase workload and U4 and U6 gates.
---

# Licanius performance evidence

Start with the phase plan and the [performance protocol and regression policy](../../../docs/PERFORMANCE.md#measurement-protocol). Identify the primary public workflow, baseline version, exact candidate artifacts, host requirements and gate thresholds. Use the harness and fixture settings linked from the phase plan or [release evidence](../../../docs/releases/index.md).

- Match source representation, rows, schema, options, failure density, ordering, caps and output work before calculating a ratio. Check acceptance, exact counts, capped details and any normalized output against an independent oracle before using the timings. Record unsupported routes and semantic differences. Keep report-only scans and normalization separate.
- Use the pinned release builds and the phase's repeat and sampling protocol. Record commit and artifact hashes, host and dependency versions, fixture seed, commands, raw samples and spread. Keep cold setup and repeated scans distinct when the gate calls for both. Attribute retained evidence to the revision and artifact that actually ran, including when a workflow reuses earlier wheels.
- Record managed workspace, borrowed input, producer and process memory, and normalized output allocation separately where measured. For sampled RSS record the method, baseline and peak. Keep a fixed schema, cap and worker configuration when testing bounded workspace across row counts.
- Report regressions, missing host or workload coverage, and any documented owner-approved tradeoff. Local or microbenchmark results can diagnose a change. A release performance claim requires matched end-to-end evidence from the artifacts and environment required by the gate.
