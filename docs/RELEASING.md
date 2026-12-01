# Release gates and publication policy

The package metadata is currently set to the unreleased `0.1.0` candidate. This does not mean a release has been approved or published. The Release candidate workflow builds and tests distributions from main when manually dispatched or when a main push changes the Python/Cargo version metadata, Cargo lockfile, or candidate workflow itself. This narrow push trigger prepares and tests a candidate without publishing it. The tag-triggered Release to PyPI workflow matches `v*.*.*`, verifies the annotated tag and approved manifest, runs the regular commit CI checks, then publishes only the previously tested candidate distributions with `PYPI_API_TOKEN`.

## Phase lifecycle

1. Start the next 0.x phase from main. Use short reviewable branches; do not skip prerequisites. Keep roadmap gate IDs stable after the pre-0.1 redistribution recorded in ADR-017. The planned release sequence is 0.1.0 through 0.15.0. Track evidence with test/benchmark artifacts as work advances.
2. Merge completed implementation and updated docs after review. Set target versions (Cargo workspace, Cargo.lock and Python metadata) to the exact next `0.x.0` before preparing the candidate. The initial license and support boundary are recorded in ADR-022/023. Keep the changelog with breaking and migration notes.
3. Freeze the reviewed release candidate by its full commit SHA. Run universal plus specific gates in [ROADMAP.md](../ROADMAP.md) on that commit and prepare the evidence record from [TEMPLATE.md](releases/TEMPLATE.md) outside the candidate's source tree (for example, as a CI artifact or draft GitHub release attachment). If any required check is missing, failed, pending, or skipped, do not publish. Any change to the candidate requires a new SHA, new evidence and retesting. Document and approve any allowed performance tradeoff with concrete evidence; correctness, memory correctness and ownership cannot be waived simply to ship.
4. Dispatch [Release candidate](../.github/workflows/candidate.yml) on main at the frozen SHA. Verify the workflow run targets that SHA. Its regular CI checks include the eight portable stable-ABI wheel builds and matching-runtime tests; the wheel checker verifies MIT SPDX metadata and the complete third-party license/notice bundle. A separate job builds the sdist, verifies the same license/notice set, installs from the exact archive and tests it. The final job creates the `candidate-distributions` artifact containing the nine files (eight distinct platform wheels and one source archive) and `manifest.json` with the commit, version and SHA-256 of every file. Record the run ID, manifest SHA-256 and individual artifact hashes from the successful run. The verifier requires exactly one cp311-abi3 wheel for every target in the matrix and rejects wrong ABI/platform tags, missing or duplicate targets, extra files and hash mismatches. Update the matrix and verifier together if support changes. Verify portable PyPI-compatible manylinux tags and all advertised OS/architecture/interpreter targets on actual hardware. Run any additional required phase gates against those exact installed artifacts; record compiler flags, execution evidence and TestPyPI or equivalent verified dry run using the same files.
5. Complete the pre-publication evidence and have the authorized maintainer approve the exact candidate SHA, manifest SHA-256, candidate run ID and distribution hashes on a protected path. Store the approved evidence and its SHA-256 separately. Before the first release, configure tag creation/update/deletion protection to limit release tags to authorized maintainers, review the main branch and publication permissions, and add a project-scoped PyPI API token as the GitHub Actions secret `PYPI_API_TOKEN`. Tag protection and the evidence review are maintainer setup requirements; the workflow verifies the annotated tag and hashes but cannot itself know whether manual phase gates have been completed.
6. Once all gates and the maintainer approval are complete, create an annotated tag at the frozen commit, using the approved run ID and manifest hash in the tag message (replace the bracketed placeholders):

   ```sh
   git tag -a v0.x.0 <frozen-commit-sha> -m "Release v0.x.0" \
     -m "candidate-run: <approved-run-id>" \
     -m "manifest-sha256: <approved-manifest-sha256>"
   git rev-parse 'v0.x.0^{commit}'
   git push origin v0.x.0
   ```

   The tag must resolve to the exact frozen commit. The release workflow checks the tag version against both manifests, requires the annotated approval fields, runs the regular CI matrix again, verifies that the specified candidate run succeeded on main for the same SHA, downloads its bundle, checks the approved manifest digest and the complete distribution file set and hashes, and only then publishes that bundle to PyPI. CI's fresh build is used for checks only. The approved bundle is retained for 30 days; retain an external approved copy and complete publication within artifact availability. If the bundle expires before publication, produce a new candidate run and obtain fresh artifact approval before tagging. Never substitute or silently rebuild an approved distribution.
7. Verify public PyPI metadata, artifact hashes and clean installation. Include the evidence, changelog, support matrix, known limitations, artifacts/provenance and workflow URL in the GitHub release. Attach a separate post-publication verification record referencing the approved evidence and tag; preserve the approved record unchanged. Update release status only after verification. An optional in-repository archival copy of the evidence may be committed after tagging under `docs/releases/0.x.0.md`; it must explicitly reference the frozen candidate SHA and must not change the tag. If partial publishing fails, compare every existing PyPI file hash against the approved manifest, then upload only missing files from the exact retained approved bundle using the authorized recovery procedure. Do not automatically skip unknown published files or recreate an expired bundle for an already tagged/published version. Never replace published files or reuse versions.
8. Retain prior results and raw artifacts; begin next phase. Defects in a released phase may require 0.x.y maintenance/security patches with relevant gates and regression evidence. Do not use patches to bypass next feature phase. Cargo crate publishing is separately scoped, not assumed.

No release dates promised. Version 0.x allows documented breaking changes; avoid gratuitous churn. 1.0 has its own stability signoff.

## Python wheel targets

Release wheels use PyO3's CPython 3.11 stable ABI (`cp311-abi3`) for CPython 3.11+, with no separate wheel per minor Python version. The release targets match the Skarmory project; the Intel macOS build uses a native Intel runner.

| Target | Rust target | Runner | Compatibility |
|---|---|---|---|
| Linux glibc x86_64 | x86_64-unknown-linux-gnu | ubuntu-24.04 | manylinux_2_17 |
| Linux glibc AArch64 | aarch64-unknown-linux-gnu | ubuntu-24.04-arm | manylinux_2_28 |
| Linux musl x86_64 | x86_64-unknown-linux-musl | ubuntu-24.04 | musllinux_1_2 |
| Linux musl AArch64 | aarch64-unknown-linux-musl | ubuntu-24.04-arm | musllinux_1_2 |
| macOS Intel | x86_64-apple-darwin | macos-15-intel | Native macOS |
| macOS Apple Silicon | aarch64-apple-darwin | macos-15 | Native macOS |
| Windows x86_64 | x86_64-pc-windows-msvc | windows-2022 | win_amd64 |
| Windows ARM64 | aarch64-pc-windows-msvc | windows-11-arm | win_arm64 |

Linux wheels use Zig for portable libc compatibility; musl wheels are installed and tested in matching-architecture Alpine containers. The other release wheels are tested on their matching native runner. Test the exact wheel with CPython 3.11 and 3.14 where available; Windows ARM64 builds the CPython 3.11 stable-ABI wheel and smoke-tests it under native CPython 3.14. Regular CI also exercises CPython 3.11, 3.12, 3.13 and 3.14 on Linux x86_64, macOS arm64 and Windows x86_64. Source builds use the same stable-ABI feature. The stable ABI provides compatibility across newer CPython minors; claim runtime verification only for versions/platforms actually executed, and treat free-threaded Python separately.

The current pinned test producer, [PyArrow 23.0.1](https://pypi.org/project/pyarrow/23.0.1/#files), publishes Windows x86_64 wheels but no Windows ARM64 wheel. CI builds and imports the Licanius Windows ARM64 wheel and runs API smoke tests, but cannot run the Arrow integration suite there from PyPI. Under ADR-023, the 0.1 support claim is explicitly narrowed: Windows ARM64 is a package/API target only, and Arrow ingestion is not supported or claimed there. The gate can be revisited in a later phase after a conforming producer is tested on that platform.

## Evidence rules

Each gate records status (pending/pass/fail, not applicable only when explicitly outside phase), artifact or test link, commit, measured value and notes. Required gate status starts pending. Controls: approval after exact SHA is known, CI permissions separated, no publication secrets for untrusted workflows, reproducible release build and provenance. The candidate evidence may evolve before approval. Once approved, preserve that record unchanged and record any post-publication updates separately. Evidence attached to a release certifies its frozen candidate SHA.

## Current release engineering status

Main CI run [46581285932](https://github.com/eddiethedean/licanius/actions/runs/46581285932) passed 20/20 jobs on commit [3f7c837](https://github.com/eddiethedean/licanius/commit/3f7c8372a499300ef80c8fa5e7f434a99e952002). Candidate run [46581285997](https://github.com/eddiethedean/licanius/actions/runs/46581285997) passed on that same commit and produced the `candidate-distributions` artifact: eight platform wheels, one sdist and a generated manifest. These results apply only to that frozen SHA; any later change needs a fresh candidate run. The bundle is a build result, not owner approval or completion of the full 0.1 gates. Dedicated-host performance/memory evidence remains pending. The repository's rulesets endpoint currently returns no rulesets, and the GitHub connection cannot inspect secrets or branch protection. The project-scoped PyPI secret, protected tag setup, PyPI project creation, exact candidate approval and publishing still require maintainer setup/action. Follow the phase gates above before creating an annotated release tag.
