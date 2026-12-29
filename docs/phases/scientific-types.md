---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.34 — Scientific and machine learning types

**Planned for [0.34.0](../../ROADMAP.md#0340--scientific-and-machine-learning-types).** Validate numerical shapes, embeddings, probability distributions and units. Apply the [shared type contract](../CONTRACT.md#planned-type-families). API names and examples are proposals. Implementation and release approval are pending.

## First workflow

```python
import licanius as lc

class Prediction(lc.ValidationModel):
    scores = lc.ProbabilityDistribution(size=3, abs_tol=1e-6)

good = {"scores": [0.25, 0.5, 0.25]}
bad = {"scores": [0.25, 0.5, 0.5]}
assert lc.records.read_one(good).validate(Prediction).valid
report = lc.records.read_one(bad).validate(Prediction)
assert report.error_count == 1 and report.errors[0].field == "scores"
```

## 34A — Shapes and storage

Define element domain, shape, allowed dimensions and null policy before ingestion. Use fixed length for `Vector`, rectangular rows for `Matrix` and checked rank and dimensions for `Tensor`. Specify axis order and verify shape products before allocation. Distinguish zero-length dimensions from missing data. Map compatible [Arrow tensors](../../ROADMAP.md#0200--canonical-arrow-extensions) without silently reshaping or casting.

For `SparseVector`, require matching index and value counts, strictly increasing in-range indices and an explicit logical dimension. Reject duplicates without combining entries. Keep work proportional to stored entries. For `Embedding` require finite elements and support an explicit norm target and tolerance.

## 34B — Numerical meaning

A `Probability` is a finite value in [0, 1]. For a distribution, check cardinality and each element before a single unit-sum check. Suppress dependent sum findings if a required element is unavailable. Pin accumulation order, precision and a reproducible comparison for finite nonnegative tolerances. Test exactly at and just beyond each boundary, including effects of worker partitioning.

For `Quantity`, pair the magnitude with an explicit unit from a pinned definition set. Check the expected dimension and unit. Reject unrequested conversions and incompatible units. Keep normalized values at the declared precision.

## 34C — Installed evidence

Compare both bindings with independent high-precision fixtures. Exercise ragged arrays, extreme dimensions, empty distributions, sparse duplicate indices, nonfinite values and zero vectors. Check logical paths for shared views. Measure parser, shape and reduction scratch separately from consumer-held arrays.

**Primary workload.** Fixed total scalar visits across variable shapes and sparsity. Time norm and distribution checks separately. Follow the [performance policy](../PERFORMANCE.md#primary-workloads-for-remaining-phases).
