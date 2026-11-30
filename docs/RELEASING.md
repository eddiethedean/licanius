# Release gates and publication policy

This repo starts at local development version 0.0.0.dev0. Creating the skeleton publishes nothing. No release workflow is enabled yet.

## Phase lifecycle

1. Start the next 0.x phase from main. Use short reviewable branches; do not skip prerequisites. Keep roadmap gate IDs stable. Track evidence with test/benchmark artifacts as work advances.
2. Merge completed implementation and updated docs after review. Set target versions (Cargo workspace and Python metadata) to the exact next `0.x.0` in the release candidate commit. Select license and support matrix before first release; keep changelog with breaking and migration notes.
3. Run universal plus specific gates in [ROADMAP.md](../ROADMAP.md) on that exact commit. Complete `docs/releases/0.x.0.md` from [TEMPLATE.md](releases/TEMPLATE.md); if any required check is missing, failed, pending, or skipped, do not publish. Retest after code or dependency changes. Document and approve any allowed performance tradeoff with concrete evidence; correctness, memory correctness and ownership cannot be waived simply to ship.
4. Build portable wheel(s) and sdist using a locked Rust dependency graph, pinned build tools, declared targets and PyPI-compatible manylinux tags. Install each exact artifact in a clean matching environment; run smoke and full integration suites on advertised platforms. Record SHA-256, runtime SIMD selection, compiler flags, artifact/execution evidence. Perform TestPyPI or equivalent verified dry run; do not expose credentials.
5. Maintainer approves release on protected path. Use PyPI [Trusted Publishing](https://docs.pypi.org/trusted-publishers/) via GitHub Actions OIDC, protected environment/manual approval and narrowly scoped permissions. Configure publisher identity and environment in PyPI before first release. Do not store PyPI tokens in source. Workflow must build/test first, publish the already-tested hash-verified artifacts only on the explicit release event, not on PR, ordinary push, schedule or successful unit test alone. Record workflow URL. Do not enable live publishing until the 0.1 gate is complete.
6. Create exact tag `v0.x.0` and publish `licanius==0.x.0` to PyPI with a GitHub release containing changelog, support matrix, known limitations, gate evidence and artifacts/provenance. Verify PyPI package metadata, downloads and clean install of public version. Update release status only after actual release verification. If partial publishing fails, retry missing files for the same approved hashes; never replace published files or reuse versions.
7. Retain prior results and raw artifacts; begin next phase. Defects in a released phase may require 0.x.y maintenance/security patches with relevant gates and regression evidence. Do not use patches to bypass next feature phase. Cargo crate publishing is separately scoped, not assumed.

No release dates promised. Version 0.x allows documented breaking changes; avoid gratuitous churn. 1.0 has its own stability signoff.

## Evidence rules

Each gate records status (pending/pass/fail, not applicable only when explicitly outside phase), artifact or test link, commit, measured value and notes. Required gate status starts pending. Controls: approval after exact SHA is known, CI permissions separated, no publication secrets for untrusted workflows, reproducible release build and provenance. A release gate report is a living release record, not a planning checklist falsely checked off.

## Scaffolding status

Only build and import CI is planned/enabled for the skeleton. No publishing credentials, release tag, PyPI project creation, license selection, releases or automation of approval are performed by this foundation.
