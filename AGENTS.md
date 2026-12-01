# Instructions for contributors and coding agents

- Read ROADMAP.md, docs/CONTRACT.md and the relevant phase acceptance gates before implementing. This is a clean project; the old prototype is research, not implementation. Phase 0.1 is implemented locally, but its release gates remain open; continue only in-scope 0.1 verification or the next approved phase, with no speculative later-phase code.
- Preserve strict default validation, explicit opt-in conversion semantics, independent oracle, deterministic bounded diagnostics, checked managed-workspace reservations, and Arrow ownership. Keep source data immutable and distinguish normalized output allocations from managed scratch. Unsupported inputs must fail explicitly. Avoid undocumented unsafe Rust.
- Write targeted tests and verify on built/installed native package. Distinguish managed bytes, sampled RSS and process/producer memory. Do not infer speedups from microbenchmarks or unsupported comparison cases.
- Amend planning docs when making a genuine design decision; do not treat proposed later features as implemented. Do not mark release gates passed without evidence.
- Keep release versions 0.x.0 tied to completed phases. Follow docs/RELEASING.md; do not publish, tag or configure live publisher until the authorized release has passed gates.
