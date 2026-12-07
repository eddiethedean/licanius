# Releasing Licanius

The current Python and Rust release path starts by merging a finished version to `main` and pushing its version tag. GitHub Actions tests, builds, verifies and publishes that exact commit. The protected tag identifies the approved commit directly. The same commit approval applies to the [planned npm release](#planned-npm-release-gates).

## Release steps

1. Finish the phase or patch plan and its required checks. Update the changelog and set the same final numeric version in `pyproject.toml`, `Cargo.toml`, and `Cargo.lock`. Use `0.x.0` for a completed feature phase and increment the patch component for an approved follow-up within that phase. Update the exact `licanius-core` dependency version in `crates/licanius-python/Cargo.toml` to match. Point the README's hosted documentation links and the package's `Documentation` and `Changelog` URLs at the same Read the Docs version. In PR CI, verify all tested wheel targets, the source-archive rebuild, the assembled nine-file distribution bundle, and the Cargo package dry run. For Phase 0.2 candidate evidence, the optional `release-benchmarks` PR label runs the benchmark suite on its own ephemeral Ubuntu runner, independently of the build/test jobs. PR checks use no publishing credentials. Merge to `main` only after gates and CI pass.
2. Once per repository, create the PyPI project and add a project-scoped token as the repository Actions secret `PYPI_API_TOKEN`. Add a crates.io API token as repository Actions secret `CARGO_REGISTRY_TOKEN` with permission to publish `licanius-core` and `licanius-python`, including first publication when applicable. Set the Actions variable `RELEASE_MAINTAINERS` to a comma-separated list of GitHub usernames allowed to publish by tagging; if unset, only the repository owner is allowed. Protect `v*` tags so only release maintainers can create them. The active [Maintainer release tags ruleset](https://github.com/eddiethedean/licanius/rules/28511381) limits creation to the owner, matching the default workflow allowlist; if maintainers are added, update both this ruleset and the variable.
3. From the release commit, create and push the matching tag. Substitute the approved version for `X.Y.Z`.

   ```sh
   git tag vX.Y.Z
   git push origin vX.Y.Z
   ```

   Activate the matching version in Read the Docs and wait for its public build. [Versioned docs setup](DOCUMENTATION.md#read-the-docs-setup-one-time)

4. The tag workflow checks the version, verifies the tagger is on the release-maintainer allowlist, and confirms the tagged commit is on `main`. It then runs the full CI matrix, tests the source archive, and verifies and retains the eight wheels, sdist, and hash manifest for 30 days. The shared publishing preflight checks registry credentials, version availability, and anonymous access to the tagged documentation pages and anchors linked from the README and package metadata. If the docs check fails, run `python scripts/check_published_docs.py` from the tagged checkout once the site is live, then select **Re-run failed jobs**. After the preflight passes, the PyPI job uploads the verified bundle. The crates.io jobs publish `licanius-core` and then `licanius-python` once the matching core is indexed.
5. After PyPI and both crates.io uploads succeed, the workflow checks that the remote tag still points to the tested commit and publishes a GitHub Release. It includes generated change notes and links to the packages, versioned documentation, release evidence, and workflow run. The job uses the built-in Actions token with repository contents write access.
6. Confirm the GitHub Release is public, verify the version and files on PyPI, install the Python package in a clean environment, and confirm both crate versions on crates.io.

When `Cargo.lock` changes, run `python scripts/collect_dependency_licenses.py` to refresh the third-party notice bundle. The collector stages the complete bundle before replacing the installed files and restores the prior bundle if installation fails. If rollback fails, restore the previous license directory from the reported staging path before removing the `LICENSES/.license-refresh` lock. If the collector reports a cleanup warning, the active bundle is ready and subsequent refreshes can run. Remove the leftover staging directory once its files can be deleted.

If a release needs source changes after any artifact was published, use a new version. Never replace files on PyPI or reuse a published version for different source. For a partial upload, first check which files and crate versions landed. If the core job succeeded and the binding job failed before crates.io accepted its upload, use **Re-run failed jobs** to publish the binding from the same tag. That rerun preserves the successful preflight and core jobs. If a registry accepted an upload from a failed job, verify the published artifacts against the tagged release before recovering only the missing artifacts.

If GitHub Release publishing fails after the registry jobs succeed, select **Re-run failed jobs**. An existing published stable release satisfies the job on rerun. Review any existing draft or prerelease and publish it as a stable release before retrying.

The release workflow performs build, test, package and version checks. It does not certify manual phase gates. Complete the required correctness, ownership, memory, performance, documentation and support evidence in the relevant [roadmap phase](../ROADMAP.md) before tagging. Keep benchmark results and known tradeoffs in the release notes or evidence record; the CI manifest is automatically generated from the release build.

## Planned npm release gates

[Phase 0.13](../ROADMAP.md#0130--nodejs-arrow-validation) defines the npm package identity, native artifact layout, support matrix and reviewed tag workflow before implementation. Apply U1–U6 to the declared Node support matrix. For npm distribution use these equivalents of U7–U9.

| Gate | npm evidence |
|---|---|
| U7 — packaging | Build the candidate tarballs and native addon artifacts from the approved commit. Record hashes, dependency lock and toolchain. Install the exact tarballs in clean environments on each declared platform and runtime. Verify native addon loading, TypeScript declarations and public examples. |
| U8 — documentation | Complete the release evidence, npm README, versioned install and API examples, changelog, platform and producer support, known limitations and applicable migration notes. Include benchmark graphics grounded in the release measurements. |
| U9 — publication | Rehearse the reviewed protected-tag procedure. Have an authorized maintainer approve the exact commit, version and artifact manifest before publication. Verify public artifact hashes and reinstall from npm in a clean environment to rerun the public smoke examples. |

For 0.13, retain the contract exported by the installed Python 0.12 wheel and verify shared-contract behavior with both installed bindings. For the combined releases in 0.14–0.17, satisfy the Python and Rust release steps and the npm gates from the same approved commit. Keep separate manifests and installed-route evidence for each distribution in the release record. During a partial publication, verify artifacts already accepted by their registries against the approved manifests and resume only the missing publications from that tag. Use a new version for source changes after publication.

## Review a candidate wheel

For Phase 0.6, apply the `phase-0.6-evidence` label to the release candidate PR. The CI job runs the complete JSON benchmark protocol from the installed manylinux x86-64 wheel and verifies the published 0.5.1 baseline against its manifest. Review the `phase-0.6-evidence-linux-x86_64` artifact before approving the candidate. [Phase 0.6 performance protocol](phases/0.6.md#4-primary-benchmark-and-controls)

CI verifies that each wheel and the sdist contain the declared license and notice files and that their contents match the source checkout. The sdist must contain exactly one regular file at each declared license or notice path. LF and CRLF line endings are equivalent for this comparison.

Use the pull request's successful **CI** run. Open its `release-distributions` artifact and choose the wheel that matches your operating system, architecture, and Linux libc where applicable. The `manifest.json` records the tested commit, version, and SHA-256 for each file. A pull-request run usually records GitHub's test-merge commit. Compare it with the commit in the CI checkout log.

This example uses the macOS ARM64 wheel. Set `run_id` to the CI run ID and use the matching wheel filename from the manifest on other platforms. GitHub CLI requires access to the run artifacts.

```bash
run_id=123456789
wheel_name=licanius-0.4.0-cp311-abi3-macosx_11_0_arm64.whl
review_dir="$(mktemp -d)"
gh run download "$run_id" --repo eddiethedean/licanius --name release-distributions --dir "$review_dir"
python3 -m venv "$review_dir/.venv"
review_python="$review_dir/.venv/bin/python"
"$review_python" - "$review_dir" "$wheel_name" <<'VERIFY_WHEEL'
import hashlib
import json
from pathlib import Path
import subprocess
import sys

bundle = Path(sys.argv[1])
manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
wheel = bundle / "dist" / sys.argv[2]
with wheel.open("rb") as stream:
    digest = hashlib.file_digest(stream, "sha256").hexdigest()
if digest != manifest["files"].get(wheel.name):
    raise SystemExit(f"Wheel checksum differs from the CI manifest for {wheel.name}")
print(manifest["version"], manifest["commit"], digest)
subprocess.run([sys.executable, "-m", "pip", "install", "--no-deps", str(wheel)], check=True)
VERIFY_WHEEL
"$review_python" -c "from importlib.metadata import version; import licanius; print(version('licanius'))"
```

For PowerShell, use the environment's `Scripts\python.exe` and the wheel selected for your Windows architecture. Compare the installed version with the version printed from the manifest. For Arrow examples, add the compatible PyArrow wheel from [Install and compatibility](guide/INSTALL.md#arrow-tables-batches-and-streams) to this environment.

## Verify the public install and docs

After the release artifacts and tagged docs are live, run **Verify public installation and docs** on the matching source ref. The check installs the exact public PyPI wheel in a fresh environment, runs the README and documentation examples, and follows the package and README documentation links to the matching tagged site. A failed link or missing anchor identifies the destination to repair.

```bash
gh workflow run public-release-smoke.yml --ref v0.5.0 -f version=0.5.0
```

Use the same tag and package version for later releases. If the docs are still building, rerun this verification after deployment.

## Python wheel targets

Release wheels use PyO3's CPython 3.11 stable ABI (`cp311-abi3`) for CPython 3.11+, with no separate wheel per Python minor version. The release targets match the Skarmory project; the Intel macOS build uses a native Intel runner.

| Target | Rust target | Runner | Compatibility |
|---|---|---|---|
| Linux glibc x86_64 | x86_64-unknown-linux-gnu | ubuntu-24.04 | manylinux_2_17 |
| Linux glibc AArch64 | aarch64-unknown-linux-gnu | ubuntu-24.04-arm | manylinux_2_28 |
| Linux musl x86_64 | x86_64-unknown-linux-musl | ubuntu-24.04 | musllinux_1_2 |
| Linux musl AArch64 | aarch64-unknown-linux-musl | ubuntu-24.04-arm | musllinux_1_2 |
| macOS Intel | x86_64-apple-darwin | macos-15-intel | Native macOS |
| macOS Apple Silicon | aarch64-apple-darwin | macos-latest | macOS 11.0+ ARM64 |
| Windows x86_64 | x86_64-pc-windows-msvc | windows-2022 | win_amd64 |
| Windows ARM64 | aarch64-pc-windows-msvc | windows-11-arm | win_arm64 |

The macOS Apple Silicon job uses the standard ARM64 hosted `macos-latest` runner. The wheel targets macOS 11.0 and later through `MACOSX_DEPLOYMENT_TARGET=11.0`. See the [GitHub-hosted runner labels](https://docs.github.com/en/actions/how-tos/write-workflows/choose-where-workflows-run/choose-the-runner-for-a-job).

Linux wheels use Zig for portable libc compatibility. Musl wheels are installed and tested in matching-architecture Alpine containers pinned by image index digest. Other wheels are tested on native runners. The matrix tests CPython 3.11 and 3.14 on each supported runner where available. Windows ARM64 builds the stable-ABI wheel and smoke-tests it with native CPython 3.14. The release workflow pins the PyPI publishing action by commit SHA.

Windows ARM64 runs the dependency-free Python record and JSON suites, including nested cases, on native CPython 3.14. Arrow ingestion is covered on the wheel targets with a compatible PyArrow producer. See [ADR-023](DECISIONS.md) and the [0.1 phase plan](phases/0.1.md).

## Current status

The `v0.5.1` tag points to `d1f3ebebae705e952d6ddda54f3606642dd36069`. All 25 required tag workflow jobs passed on the first attempt. The release is public on PyPI, crates.io, and GitHub. The public smoke test passed, and independent downloads of all nine PyPI distributions and both crate archives matched their recorded SHA-256 digests. [Tag workflow](https://github.com/eddiethedean/licanius/actions/runs/47554814176) · [Public smoke test](https://github.com/eddiethedean/licanius/actions/runs/47555370126) · [0.5.1 release record](releases/0.5.1.md#distribution-and-compatibility)

The `v0.5.0` tag points to `8196c04bb270910e142579253208a68e6b7a5cae`. The tag workflow passed all 25 required jobs on its second attempt and published to PyPI, crates.io, and GitHub Releases. The public smoke test passed, and downloads of all nine PyPI distributions and both crate archives matched their recorded hashes. [Tag workflow](https://github.com/eddiethedean/licanius/actions/runs/47479575543) · [Public smoke test](https://github.com/eddiethedean/licanius/actions/runs/47481070041) · [0.5.0 release record](releases/0.5.0.md#distribution-and-compatibility)

The [`v0.4.0` tag workflow](https://github.com/eddiethedean/licanius/actions/runs/47245945359) passed all 24 required jobs and published to PyPI and crates.io. The [0.4.0 release record](releases/0.4.0.md) links the tagged docs build and records checksums from the public registries, the independent installed-wheel test, and the measured builds. The optional `phase-0.3-evidence` PR label runs the historical native x86-64 benchmark with default and forced-portable release builds.

The `v0.1.0` tag points to [`4944385`](https://github.com/eddiethedean/licanius/commit/4944385c137b25579567bb6c5a46fab919194107). The [tag release workflow](https://github.com/eddiethedean/licanius/actions/runs/46683468393) passed all 19 jobs (maintainer validation, 16 CI checks, source distribution and PyPI publishing), including all eight wheel targets. The workflow reported successful PyPI publication; the published macOS ARM64 wheel was later independently retrieved and installed for the 0.2 benchmark comparison. Dedicated-host performance and memory evidence remains an open 0.1 gate. The [0.2.0 release](https://github.com/eddiethedean/licanius/releases/tag/v0.2.0) was published to [PyPI](https://pypi.org/project/licanius/0.2.0/) on 2026-12-01. Tag `v0.2.0` points to `c9460bf100dbd2331497bcbb0d73571eb849f3d7`; the [tag workflow](https://github.com/eddiethedean/licanius/actions/runs/46770004628) passed all 21 required jobs. The verified eight wheels and sdist match PyPI by SHA-256, and the independently downloaded macOS ARM64 wheel passed all 295 Python tests. See [the 0.2.0 release record](releases/0.2.0.md) for the exact manifest and post-publication verification.
