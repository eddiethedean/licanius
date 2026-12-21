---
name: licanius-release-review
description: Review a Licanius release candidate or distribution bundle, reconcile phase gates with exact-commit evidence, and prepare a maintainer handoff.
---

# Licanius release review

1. Identify the candidate version and full commit SHA. Read [AGENTS.md](../../../AGENTS.md), [universal gates U1–U9 and the phase acceptance criteria](../../../ROADMAP.md#universal-gates-u1u9-every-phase), the phase plan, the release record and the matching section of [RELEASING.md](../../../docs/RELEASING.md). Use [the release template](../../../docs/releases/TEMPLATE.md) when requested to draft a record.
2. Match the CI run and distribution bundle to that exact commit. Follow the repository's [candidate wheel review](../../../docs/RELEASING.md#review-a-candidate-wheel) where applicable. For a split adapter bundle, use the documented manifest and provenance verification with the expected commit and verify the distribution checksums. Record the manifest digest alongside the full commit. Evidence from earlier revisions keeps its original attribution.
3. Verify the phase's clean-install and source-rebuild requirements on the declared matrix. Check public imports and examples, dependency and adapter combinations, and upgrade or migration cases where required. For affected docs, check the rendered site and versioned install, compatibility and publication links as described in the phase gates.
4. Cite the run, artifact or result supporting each gate. Keep failed, missing and unknown mandatory checks open. Cite maintainer approval for any accepted tradeoff. The handoff identifies the candidate commit, manifest digest and remaining blockers.

This workflow ends at candidate review. Tagging, publisher changes and publication require separate authorization and the completed gates in the release procedure.
