# Releasing Licanius

Licanius uses the coordinated Python and Rust release procedure. From 0.14 onward, apply the [dotted package release gates](#dotted-python-packages-from-014). From 0.15 onward, CI combines Linux and Windows artifacts with the [local Apple Silicon build](#local-apple-silicon-build) before rehearsing the complete distribution set. The maintainer authorizes a specific commit and manifest before a protected tag and coordinated publication. The single-package tag workflow applies to 0.11 and earlier.

## Release steps for 0.11 and earlier

For the split 0.12 candidate, use the [coordinated distribution gates](#planned-012-adapter-distribution-gates).

1. Finish the phase or patch plan and its required checks. Update the changelog and set the same final numeric version in `pyproject.toml`, `Cargo.toml`, and `Cargo.lock`. Use `0.x.0` for a completed feature phase and increment the patch component for an approved follow-up within that phase. Update the exact `licanius-core` dependency version in `crates/licanius-python/Cargo.toml` to match. Point the README's hosted documentation links and the package's `Documentation` and `Changelog` URLs at the same Read the Docs version. Before tagging, add the new version's `#publication` link to the release index and the compatibility guide. Use the [release record template](releases/TEMPLATE.md) for the version's evidence page. In PR CI, verify the selected wheel targets, the source-archive rebuild, the assembled distribution bundle, and the Cargo package dry run. For Phase 0.2 candidate evidence, the optional `release-benchmarks` PR label runs the benchmark suite on its own ephemeral Ubuntu runner, independently of the build/test jobs. PR checks use no publishing credentials. Merge to `main` only after gates and CI pass.
2. Once per repository, create the PyPI project and add a project-scoped token as the repository Actions secret `PYPI_API_TOKEN`. Add a crates.io API token as repository Actions secret `CARGO_REGISTRY_TOKEN` with permission to publish `licanius-core` and `licanius-python`, including first publication when applicable. Set the Actions variable `RELEASE_MAINTAINERS` to a comma-separated list of GitHub usernames allowed to publish by tagging; if unset, only the repository owner is allowed. Protect `v*` tags so only release maintainers can create them. The active [Maintainer release tags ruleset](https://github.com/eddiethedean/licanius/rules/28511381) limits creation to the owner, matching the default workflow allowlist; if maintainers are added, update both this ruleset and the variable.
3. From the release commit, create and push the matching tag. Substitute the approved version for `X.Y.Z`.

   ```sh
   git tag vX.Y.Z
   git push origin vX.Y.Z
   ```

   Activate the matching version in Read the Docs and wait for its public build. [Versioned docs setup](DOCUMENTATION.md#read-the-docs-setup-one-time)

4. The tag workflow checks the version, verifies the tagger is on the release-maintainer allowlist, and confirms the tagged commit is on `main`. It then tests the source archive and verifies the seven required wheels for Linux, Windows, and Apple Silicon. When the Intel Mac job is enabled, it verifies that eighth wheel before publication. The workflow retains the distributions and hash manifest for 30 days. The shared publishing preflight checks registry credentials, version availability, and anonymous access to the tagged documentation pages and anchors linked from the README and package metadata. If the docs check fails, run `python scripts/check_published_docs.py --verify-navigation` from the tagged checkout once the site is live, then select **Re-run failed jobs**. After the preflight passes, the PyPI job uploads the verified bundle. The crates.io jobs publish `licanius-core` and then `licanius-python` once the matching core is indexed.
5. After PyPI and both crates.io uploads succeed, the workflow checks that the remote tag still points to the tested commit and publishes a GitHub Release. It includes generated change notes and links to the packages, versioned documentation, release evidence, and workflow run. The job uses the built-in Actions token with repository contents write access.
6. Confirm the GitHub Release is public, verify the version and files on PyPI, install the Python package in a clean environment, and confirm both crate versions on crates.io.

When `Cargo.lock` changes, run `python scripts/collect_dependency_licenses.py` to refresh the third-party notice bundle. The collector stages the complete bundle before replacing the installed files and restores the prior bundle if installation fails. If rollback fails, restore the previous license directory from the reported staging path before removing the `LICENSES/.license-refresh` lock. If the collector reports a cleanup warning, the active bundle is ready and subsequent refreshes can run. Remove the leftover staging directory once its files can be deleted.

If a release needs source changes after any artifact was published, use a new version. Never replace files on PyPI or reuse a published version for different source. For a partial upload, first check which files and crate versions landed. If the core job succeeded and the binding job failed before crates.io accepted its upload, use **Re-run failed jobs** to publish the binding from the same tag. That rerun preserves the successful preflight and core jobs. If a registry accepted an upload from a failed job, verify the published artifacts against the tagged release before recovering only the missing artifacts.

If GitHub Release publishing fails after the registry jobs succeed, select **Re-run failed jobs**. An existing published stable release satisfies the job on rerun. Review any existing draft or prerelease and publish it as a stable release before retrying.

The release workflow performs build, test, package and version checks. It does not certify manual phase gates. Complete the required correctness, ownership, memory, performance, documentation and support evidence in the relevant [roadmap phase](../ROADMAP.md) before tagging. Keep benchmark results and known tradeoffs in the release notes or evidence record; the CI manifest is automatically generated from the release build.

## Planned 0.12 adapter distribution gates

The [adapter redesign](ADAPTERS.md#migration-and-acceptance-gates) changes the distribution set. Before 0.12 release approval, rehearse a coordinated build from one commit for the pure Python interface, the three adapters and the shared Rust libraries. Verify the exact wheels, source distributions and packaged crates in clean environments. Include records-only, each extra, combined extras and direct Arrow installation without PyArrow. Record supported platforms and hashes per distribution.

Run the credential-free CI workflow on the candidate PR. It builds three native wheels for each of the eight declared targets, one pure interface wheel, four source distributions and three Cargo archives. It tests installed distribution selections and rebuilds the Python wheels from their source archives. Windows ARM64 also runs the raw C producer cases in an installation without PyArrow. The `release-distributions` artifact carries the checked manifest and all files. For the split candidate, the Apple Silicon job runs on `macos-15` and builds wheels with a macOS 11.0 deployment target. [Hosted runner labels](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)

Download the `release-distributions` artifact from the candidate's CI run. The checker rebuilds the artifact inventory and verifies it against the supplied manifest. It also checks each source archive for every `License-File` declared in its metadata at the path relative to the archive root. It checks Python artifact hashes against the `.provenance.json` records written by the build jobs and requires one revision across those records and the Cargo archives. Compare that revision with the Actions checkout log using `--expected-commit`. The distribution jobs build the exact pull request head commit. Retain the verified bundle for approval.

```sh
python scripts/adapter_release.py check ./release-distributions --out ./review-manifest.json
python -m venv .venv
.venv/bin/python -m pip install --no-index --find-links ./release-distributions 'licanius[json]==0.12.2'
```

Use `.venv\Scripts\python.exe` on Windows. For an Arrow producer that uses the C Data or C Stream interface, add the matching `licanius-arrow` wheel. Before installing the combined extra offline, add the PyArrow wheel for the review interpreter and platform. [Adapter installation selections](guide/MIGRATIONS.md#upgrade-from-0110)


From a clean checkout on a matching local host, build the files in `dist` and verify the appropriate target. When collecting files from build jobs, keep the provenance records with their Python artifacts. A full matrix manifest checks all eight targets by default.

```sh
python scripts/build_adapter_wheels.py --record-provenance --out dist
python scripts/build_adapter_wheels.py --record-provenance --sdist --out dist
cargo package --locked -p licanius-engine -p licanius-core -p licanius-pyo3
cp target/package/*.crate dist/
python scripts/adapter_release.py check dist --target macos-aarch64 --out dist/manifest.json
```

Rehearse dependency order and recovery in a new local directory. The script verifies every previously copied hash before writing anything else. An interrupted rehearsal resumes only missing files. Hash divergence halts the rehearsal. A changed artifact set requires a new version. Use the same artifact order for an authorized publication.

```sh
registry=$(mktemp -d)
python scripts/adapter_release.py rehearse dist/manifest.json dist "$registry" --stop-after 5
python scripts/adapter_release.py rehearse dist/manifest.json dist "$registry"
```

The legacy tag workflow accepts only 0.11 and earlier. Coordinated releases use the separately authorized publication procedure. Separate authorization must identify the exact revision, version and manifest before publication. All U1–U9 gates still apply.

## 0.13 reader distribution gates

Start with the [0.12.2 coordinated procedure](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/RELEASING.md) and apply the [0.13 package graph](READERS.md#distribution-and-migration). Use this inventory for 0.13 in place of the historical single-package counts above.

| Candidate artifacts | Count |
|---|---:|
| `licanius-api` and `licanius` pure Python wheels | 2 |
| Three native adapters on each of the eight declared targets | 24 |
| Python source distributions, one per distribution | 5 |
| `licanius-engine`, `licanius-core` and `licanius-pyo3` Cargo archives | 3 |
| Total distribution artifacts, excluding manifests and attestations | 34 |

Require one approved commit and matching internal versions. Verify name ownership and publication access for the additional `licanius-api` distribution before release authorization. Rehearse shared crates in dependency order, then the shared Python API, adapters and facade. Rebuild from source and verify exact hashes, provenance, license files and the generated protocol 2 sources. Test imports with each adapter installed alone, with facade extras and with PyArrow absent. Exercise CPython 3.11–3.14, including the conditional typing dependency. Keep raw C producer coverage for targets without PyArrow.

Verify mismatched adapters fail before source access. Rehearse an interrupted upload by reconciling each existing artifact with the approved manifest before resuming only missing files. Require a fresh version for changed published files. Keep a clean 0.12.2 environment for rollback and independently test an upgrade from its pinned artifacts. No registry access or publisher configuration is authorized by this plan.

Require [13A–13E](../ROADMAP.md#0130--reader-first-python-api) and U1–U9 with the [phase evidence](phases/0.13.md). Publish a breaking-change guide covering removals and replacements. No compatibility delegates are required. Planning grants no permission to tag or publish.

### Prepare the reviewed bundle

1. Use the successful `CI` run for the exact candidate revision and download its `release-distributions` artifact. The workflow builds all eight native targets, rebuilds the source archives, runs installed-wheel tests and rehearses failure and resumption without publishing credentials.
2. Run the checks below in the candidate checkout. Compare the approved commit with the revision in `manifest.json` before handing off the bundle.

   ```sh
   python scripts/adapter_release.py check "$bundle" --expected-commit "$candidate_commit"
   (cd "$bundle" && shasum -a 256 -c digests.sha256)
   ```

3. Review the [phase gates](phases/0.13.md#completion-evidence) and resolve any outstanding findings before authorizing the bundle. Approval must identify the exact release commit and manifest digest. The protected tag identifies the approved commit. If the merge creates a new commit, build and verify the bundle from that revision before publication.
4. Follow the coordinated procedure for the approved bundle. Publish and verify the shared crates in dependency order. Publish the `licanius-api` source archive and wheel before the native adapters, and the facade after its dependencies. Compare public file hashes with the manifest before completing the release record. Run the public installation and documentation smoke workflow on the published ref.

The legacy tag workflow rejects 0.13 tags. Publication uses the separately authorized coordinated path. The [0.13.0 publication record](releases/0.13.0.md#publication) links to the completed workflow and the verified bundle manifest.

## Dotted Python packages from 0.14

When preparing a Python release, update the Python install pins and hosted documentation links in the root `README.md`, `python/README.md` and `docs/guide/INSTALL.md`. In `python/README.md`, check the base install, the CSV, JSON and Arrow extras individually and the combined `[arrow,json,csv]` install. Align the `Documentation` and `Changelog` URLs in `pyproject.toml` with the Python release. For npm-only releases, keep `python/README.md` on the published Python version.

Apply the [14E matrix](phases/0.14.md#installed-acceptance-matrix) under U7–U9 from 0.14 onward. For later Python releases use the previous supported release as the migration baseline and the candidate’s own adapter inventory, dependency pins and target matrix. Use dotted project names for the API and adapters. Check normalized project identity throughout build, dependency resolution, publication and reinstall. Validate each candidate against its actual filename, metadata, version, wheel tags and hash. Publish the shared API first, then adapters, then the facade.

- For 0.15, verify the six Python distributions and three Rust crates together at 0.15.0. Test upgrades from 0.14.0. Run the Python side of 15D with the published 0.14 standalone Arrow adapter and facade against the original 14B archive. Keep the candidate export separate. The npm package follows its own naming and distribution gates.
- For 0.17–0.20 and 0.23, exercise new Python Arrow layouts through standalone `licanius.arrow` and the facade extra on the same candidate. Compare reports with the independent oracle and installed Node route.
- For 0.21 and every future Python adapter, add `licanius.<adapter>` to the direct installation, import, typing, ownership, migration and removal checks. A new reader inside an existing adapter uses its parent distribution. Verify its public factory from the standalone module and the facade.

<a id="local-apple-silicon-build-for-015"></a>

### Local Apple Silicon build

Routine CI and Node candidate runs require Linux and Windows. The manual `hosted_macos` input adds optional hosted Apple Silicon checks. Both modes produce test artifacts named `ci-distributions` and `node-ci-candidate`. For a Linux and Windows run, download these directories from the two successful workflows for the same commit. Check out that commit and run the following commands.

```sh
commit=$(git rev-parse HEAD)
python3 scripts/adapter_release.py check ci-distributions --ci-only --expected-commit "$commit"
(cd ci-distributions && shasum -a 256 -c digests.sha256)
python3 scripts/package_node.py --bundle node-ci-candidate --ci-only --commit "$commit"
```

For hosted Mac runs, omit `--ci-only`. Only runs with the verified local handoff produce the release artifacts consumed below. Keep the CI digests separate from the approved release digests.

Build locally from a clean checkout of the proposed commit. Use native Apple Silicon with macOS 15 or later, Xcode Command Line Tools, the pinned Rust toolchain, uv, standard CPython 3.11–3.14, a supported Node.js and npm. Install the Python build requirements in a virtual environment. Keep the output outside the checkout.

```sh
commit=$(git rev-parse HEAD)
review=$(mktemp -d)
python3 scripts/apple_silicon.py build --commit "$commit" --output "$review/apple-silicon.zip"
sha=$(shasum -a 256 "$review/apple-silicon.zip" | cut -d ' ' -f1)
python3 scripts/apple_silicon.py verify "$review/apple-silicon.zip" --commit "$commit" --sha256 "$sha"
```

The builder makes a detached checkout, tests the native adapter wheels (five from 0.21) with standalone imports, separate import roots, PyArrow absent and present, properties, stress and all four Python minors. It also builds and loads the native Node addon. Inspect the JUnit reports, SHA-256, toolchain and source identity before staging. The maintainer vouches for the local build. Archive verification binds its contents to those reviewed bytes.

After approval to stage, create an unpublished draft with the exact commit as its target. Run both workflows against that same ref. Use a new draft and repeat all checks for a new merge commit. Never use the protected version tag for staging.

```sh
draft="apple-silicon-$commit"
gh release create "$draft" --draft --target "$commit" --title "$draft" --notes "Local Apple Silicon checks" "$review/apple-silicon.zip"
id=$(gh release view "$draft" --json databaseId --jq .databaseId)
for workflow in ci.yml node-candidate.yml; do
  gh workflow run "$workflow" --ref main -f handoff_release_id="$id" -f handoff_sha256="$sha"
done
```

Use these commands on `main` at the reviewed commit. The draft download alone requires write access. The read-only assembly jobs check the archive, reports, commit, tree, wheel metadata, license files and provenance. They reject mixing a local handoff and hosted Mac jobs. Require both successful runs. Download `release-distributions` from CI, plus `node-release-candidate` and `node-conformance-fixtures` from Node candidate. Check the inventory for the release under review. The npm tarball contains four binaries and is counted separately.

| Version | Native wheels | Pure wheels | Source archives | Rust crates | Python and Rust total |
|---|---:|---:|---:|---:|---:|
| 0.15–0.20 | 28 | 2 | 6 | 3 | 39 |
| 0.21 | 35 | 2 | 7 | 3 | 47 |

For 0.21, the six Linux and Windows targets account for 30 native wheels. The Apple Silicon handoff adds five, including `licanius.csv`. Check that the release manifest lists all [seven targets](#python-wheel-targets). Use the pinned ARM64 Node distributions unpacked as `node-v<version>-darwin-arm64` under `$runtimes`.

```sh
python3 scripts/adapter_release.py check release-distributions --expected-commit "$commit"
(cd release-distributions && shasum -a 256 -c digests.sha256)
bash scripts/test_apple_silicon_node.sh node-release-candidate node-conformance-fixtures "$runtimes"
shasum -a 256 release-distributions/manifest.json node-release-candidate/manifest.json
```

Compare the Apple Silicon hashes in both manifests with `handoff.json` inside the archive. Keep the exact tarball's local test output with the hosted results. Run the Apple Silicon performance checks locally. Apply the [npm release gates](#planned-npm-release-gates) and [coordinated publication procedure](#publish-the-coordinated-bundle) only after approval of both manifests and the commit.

## Python adapter additions

- In [0.14](phases/0.14.md), follow the [columns packaging plan](phases/columns-reader.md#packaging). The required fourth native adapter brings the candidate inventory to 43 artifacts. Build 2 pure wheels, 32 native wheels, 6 source distributions and 3 Cargo archives. Verify the [standalone adapter and facade matrix](phases/columns-reader.md#release-gates) and retain the 14B export for 15D. The distribution verification job runs `scripts/archive_phase_014_fixture.py` in a clean environment with the verified interface and Linux x86-64 wheels from the release bundle.
- In [0.21](phases/csv-reader.md), verify `licanius.csv` directly and through the facade extra under V5. Verify the seven Python distributions against the [release inventory](releases/0.21.0.md#publication). Verify the [Node CSV gates](phases/csv-reader.md#nodejs-acceptance) in the same release using the existing npm distribution.
- In [0.22](phases/ndjson-reader.md#acceptance-gates), verify `read_lines` in standalone `licanius.json` and the `json` extra. Exercise all three NDJSON operations in the installed npm package and rerun JSON array and CSV controls.
- In [0.23](phases/parquet-reader.md), verify `read_parquet` through the standalone Arrow adapter and facade extra on the supported PyArrow matrix. Record accepted-batch parity on Node and retain the independent Variant checks.
- In [0.24](phases/sql-reader.md), verify standalone `licanius.sql` and the `sql` extra. In [0.25](phases/spark-reader.md), verify standalone `licanius.spark` and the `spark` extra. Test the base install without either integration. Record the installed Node cursor and portable contract checks alongside the Python results.

### Merge and tag 0.14.0

1. Review the successful PR CI run, its complete bundle and its candidate 14B fixture. Merge after the candidate gates pass. If the merge creates a new SHA, use the successful push CI run on that SHA to verify the release bundle and replay the candidate fixture again.
2. Before tagging, confirm publisher access for the six Python distributions, including first publication of `licanius.columns`, and the three Rust crates. The maintainer approves 0.14.0, the exact commit on `main` and the SHA-256 of its verified manifest.
3. The maintainer creates the protected `v0.14.0` tag on that approved commit. The tag identifies the release and enables versioned documentation. Use the [coordinated publishing workflow](#publish-the-coordinated-bundle) to upload the verified files. Record the [live publication checks](#verify-the-public-install-and-docs) and archive 14B from the verified published wheel.

### Publish the coordinated bundle

The **Publish coordinated distributions** workflow verifies the tag's commit on
`main`, the successful CI run, the manifest digest, and the tagged documentation
before using the registry credentials. Configure `CARGO_REGISTRY_TOKEN` for the
shared crates and `PYPI_API_TOKEN` for every Python distribution, including first
publication of a new project. The workflow publishes the exact CI archives and
checks the files downloaded from both registries. It stops on unexpected files or
hash mismatches and resumes with only the missing files on a retry.

For a new release, include the first two lines below in the protected annotated tag.
When the Node package version matches the tag, also include the last two lines.
Use the SHA-256 of each approved `manifest.json` and the corresponding successful
workflow run ID. Pushing the tag starts publication.

```text
Verified release manifest SHA-256 <approved-manifest-sha256>
Release CI run: <approved-ci-run-id>
Verified npm manifest SHA-256 <approved-node-manifest-sha256>
Node candidate run: <approved-node-candidate-run-id>
```

For an existing tag without a CI run ID in its annotation, use a manual run
from `main`. The tag already supplies the approved manifest digest. The following
command verifies the 0.14.0 bundle and reconciles any public artifacts.

```sh
gh workflow run coordinated-release.yml --ref main -f tag=v0.14.0 -f ci_run_id=51170013686
```

An authorized maintainer uses `-F publish=true` to upload after verification.
Use the same tag, CI run and manifest when resuming a partial publication.

### Trusted npm staging after bootstrap

The [npm trusted publisher](https://docs.npmjs.com/trusted-publishers/) for
`licanius` uses GitHub Actions, `eddiethedean/licanius`, `coordinated-release.yml`
and the `pypi` environment. Keep direct publication and dist-tag management
disabled. Only the separate npm job can request an OIDC token. It runs on
hosted Linux without an npm secret.

Before any upload, the workflow checks the Node candidate run on `main`, the
tagged commit, the approved npm manifest, dependency locks and complete archive.
An identical public version skips staging. A public mismatch stops the release.
After the Python and Rust uploads succeed, the npm job rechecks the tag and
tarball digest, then runs `npm stage publish` on those exact bytes.

For a credential check on an existing combined release with retained CI
artifacts, dispatch from `main` with the tag and `-F verify_npm_oidc=true`.
Leave `publish` false. This tests package-scoped token exchange without
uploading anything. Check the publisher status in npm Settings separately.

An authorized maintainer completes [staged publishing](https://docs.npmjs.com/staged-publishing/)
with two-factor authentication. Use `npm stage list licanius`, inspect the stage
with `npm stage view <id>`, then use `npm stage download <id>` and compare the
archive SHA-256 to the approved manifest. Only approve a matching stage with
`npm stage approve <id>`. After an interruption, check existing stages and the
public version before retrying. Finish with the public installation and docs
checks below.

### Publish the GitHub Release

On a protected tag push or an authorized manual run with `publish=true`,
**Publish GitHub Release** runs after the PyPI and crates.io downloads match
the approved bundle. For a combined release, successful npm staging or a
verified existing npm version satisfies the npm prerequisite. GitHub publishes
the approved checksums immediately, even while npm 2FA approval is pending.
Approve the stage separately as described above. No GitHub Release rerun is
needed after approval.

The job rechecks the annotated tag and its commit, then creates a stable
release with generated notes and links to the packages, docs and CI evidence.
It attaches the original `manifest.json` and `digests.sha256` for Python and
Rust. Combined releases also include `npm-manifest.json` and a single
`public-files.sha256` covering all three registries. Only this job has
repository contents write access.

The job checks GitHub's SHA-256 digests for the expected assets. A matching
stable release is left unchanged. A draft, prerelease, missing asset or digest
mismatch for the same tag stops the job for maintainer review.

To rehearse with retained CI artifacts, leave both publication and the npm
credential check disabled. This checks the tag and assembles the assets,
comparing them with an existing release when present. It writes nothing to
the registries or GitHub Releases.

```sh
gh workflow run coordinated-release.yml --ref main -f tag=v0.15.0 -F publish=false -F verify_npm_oidc=false
```

## Planned npm release gates

The [Phase 0.15 plan](phases/0.15.md#packaging-and-support-matrix) defines the candidate npm name, native artifacts and support matrix. Apply U1–U6 to the declared Node support matrix. For npm distribution use these equivalents of U7–U9.

| Gate | npm evidence |
|---|---|
| U7 — packaging | Build the candidate tarball and bundled native addons from the approved commit. Record hashes, dependency lock and toolchain. Install the exact tarball in clean environments on each declared platform and runtime. Verify native addon loading, TypeScript declarations and public examples. |
| U8 — documentation | Complete the release evidence, npm README, versioned install and API examples, changelog, platform and producer support, known limitations and applicable migration notes. Include benchmark graphics grounded in the release measurements. |
| U9 — publication | Rehearse the reviewed protected-tag procedure. Have an authorized maintainer approve the exact commit, version and artifact manifest before publication. Verify public artifact hashes and reinstall from npm in a clean environment to rerun the public smoke examples. |

### Coordinated releases from 0.16

Use one approved commit and version for the Python distributions, Rust crates and npm package in every phase, including 0.21. Complete the pre-publication checks in [N1–N4](phases/node-parity.md#required-checks-for-each-phase) before candidate approval. Leave registry verification pending until publication. Attach the updated capability matrix and per-binding evidence to the release record. Verify upgrades, installed positive and negative examples, contract exchange and each changed route. Block approval for regressions, missing evidence or any unresolved portable gap. In 0.16 require [16E](phases/0.16.md#delivery-order) to close the entire 0.15 matrix. Verify host-specific boundaries separately.

After authorized publication, compare each registry download against its own approved manifest. Reinstall the public packages and replay the shared fixtures and onboarding examples. Record any incomplete publication explicitly and follow the recovery procedure below.

### First npm release in 0.15

Download `node-release-candidate` from the **Node candidate** workflow for the approved source revision. Run the verifier in that revision's checkout. Verify the complete installed matrix before approving its manifest.

```sh
python scripts/package_node.py --bundle node-dist --commit "$candidate_commit"
shasum -a 256 node-dist/manifest.json
```

1. Build one candidate tarball on non-publishing CI from the proposed release commit. Record the full source SHA, package name, version, toolchain, dependency locks, tarball digest and each bundled binary digest in the manifest. Use that tarball for installed matrix checks, source-rebuild comparison and the credential-free publication rehearsal. Keep the unchanged [published 14B export](releases/0.14.0.md#public-verification) with the matched Python and Node evidence.
2. Confirm npm name availability and the authorized maintainer account. After gate review, authorize the exact release commit, package version and manifest digest. The protected release tag identifies that commit. The tag handoff verifies the previously tested tarball and passes those bytes to the authorized publisher. A new merge commit needs a fresh candidate and review.
3. Plan for an authorized maintainer to bootstrap the public npm package from the reviewed tarball with npm's interactive two-factor publishing flow. Rehearse with a local registry and simulate an interrupted upload. Check the public version before retrying. If it exists, compare its tarball digest with the approved bundle. A digest mismatch stops the release. This step covers only the npm package. Publish the Python packages and Rust crates for 0.15.0 through the [coordinated workflow](#publish-the-coordinated-bundle). [npm first-time public package publishing](https://docs.npmjs.com/creating-and-publishing-unscoped-public-packages/) · [npm two-factor publishing](https://docs.npmjs.com/requiring-2fa-for-package-publishing-and-settings-modification/)
4. Download the public version, verify its package metadata and tarball and binary digests, and rerun installed examples from the public package in clean environments. Record results and links to versioned npm documentation and the release record before marking U9 passed.

### Recover a partial publication

Keep separate manifests and installed-route evidence for each distribution in the release record. During a partial publication, verify artifacts already accepted by their registries against the approved manifests and resume only the missing publications from that tag. Use a new version for source changes after publication.

## Review a candidate wheel

For Phase 0.6, apply the `phase-0.6-evidence` label to the release candidate PR. The CI job runs the complete JSON benchmark protocol from the installed manylinux x86-64 wheel and verifies the published 0.5.1 baseline against its manifest. Review the `phase-0.6-evidence-linux-x86_64` artifact before approving the candidate. [Phase 0.6 performance protocol](phases/0.6.md#4-primary-benchmark-and-controls)

CI verifies that each wheel and the sdist contain the declared license and notice files and that their contents match the source checkout. The sdist must contain exactly one regular file at each declared license or notice path. LF and CRLF line endings are equivalent for this comparison.

For 0.13, use the successful **CI** run for the PR head and its `release-distributions` artifact. The archive contains the files directly, including provenance records, `manifest.json` and `digests.sha256`. Compare the manifest commit with the full PR head SHA. For a tagged release review, use the approved tagged SHA.

Set `run_id` to the CI run ID and `candidate_commit` to the full candidate SHA from GitHub. Run from the repository root. Pip selects the platform's wheels from the verified bundle. The example installs the base packages and the JSON adapter.

```bash
run_id=123456789
candidate_commit="replace-with-the-full-candidate-sha"
review_dir="$(mktemp -d)"
bundle="$review_dir/bundle"
gh run download "$run_id" --repo eddiethedean/licanius --name release-distributions --dir "$bundle"
python3 scripts/adapter_release.py check "$bundle" --expected-commit "$candidate_commit"
(cd "$bundle" && shasum -a 256 -c digests.sha256)
python3 -m venv "$review_dir/.venv"
review_python="$review_dir/.venv/bin/python"
"$review_python" -m pip download --only-binary=:all: --dest "$review_dir/dependencies" "typing_extensions==4.15.0; python_version < '3.13'"
"$review_python" -m pip install --no-index --only-binary=:all: --find-links "$bundle" --find-links "$review_dir/dependencies" "licanius[json]==0.13.0"
"$review_python" -m pip check
"$review_python" -c "from importlib.metadata import version; import licanius; print(version('licanius'))"
```

For PowerShell, use the environment's `Scripts\python.exe` and `Get-FileHash -Algorithm SHA256` to check files against the checksum list. For Arrow examples, download a compatible PyArrow wheel into the dependency directory and install `licanius[arrow,json]==0.13.0` from the same bundle. To test a direct Arrow producer without PyArrow, install the matching `licanius-arrow` wheel alongside the base installation. [Install options](guide/INSTALL.md)

## Manual Apple Silicon wheel handoff

This single-wheel fallback applies through 0.11. From 0.15 onward use the [split-package handoff](#local-apple-silicon-build).

Use this fallback when the hosted Apple Silicon job cannot run. A release maintainer approves the exact commit on `main` and the archive digest. The fallback keeps the normal Linux and Windows checks, source rebuild, package verification, and publishing preflight. It also keeps the Intel job if `RELEASE_MACOS_INTEL=true`.

1. On a native Apple Silicon Mac, use a trusted checkout at the approved commit. Install the pinned Rust toolchain and standard ARM64 CPython 3.11, 3.12, 3.13, and 3.14. In a terminal at the repository root, set `tag` and `commit` to the protected release tag and the full approved Git SHA. Run:

   ```sh
   archive=/tmp/licanius-apple-silicon-handoff.zip
   python3 scripts/macos_handoff.py build --commit "$commit" --output "$archive"
   ```

   The script builds from a fresh detached checkout of that commit, sets the macOS 11.0 ARM64 deployment target, and installs the same wheel into four isolated Python environments. It runs the normal macOS build-interpreter, dependency-free, stress, and CPython 3.12–3.14 tests. If needed, pass explicit interpreter paths with `--python3.11`, `--python3.12`, `--python3.13`, or `--python3.14`. Save the printed SHA-256.

2. Create a **separate staging draft** that targets the exact approved SHA. Leave the draft unpublished. Use the filename from the command above.

   ```sh
   staging_tag="apple-silicon-handoff-$tag"
   gh release create "$staging_tag" "$archive" --target "$commit" --draft \
     --title "Apple Silicon handoff for $tag" --notes "CI staging only"
   handoff_id=$(gh release view "$staging_tag" --json databaseId --jq .databaseId)
   ```

3. After the release workflow is merged to the default branch and the protected version tag exists, wait for the normal tagged run to finish or cancel it while it is still waiting for the hosted runner. Confirm no artifacts for the version have been published. Set `archive_sha256` to the digest saved from the local build, then dispatch the release workflow on the existing tag.

   ```sh
   gh workflow run release.yml --ref "$tag" \
     -f handoff_release_id="$handoff_id" -f handoff_sha256="$archive_sha256"
   ```

   The manual run uses the same per-tag concurrency group as the automatic run. It checks the maintainer, the protected tag and `main` ancestry, the staging draft's target, and the archive SHA-256. It compares the recorded commit, source tree, and package version with its tagged checkout. It checks the wheel filename, ABI, licenses, README metadata, digest, and required passing test reports. Only the verified wheel enters the distribution bundle. CI retains the handoff evidence separately and checks the wheel's digest again before PyPI upload. After the release succeeds, the staging draft can be removed.

The handoff relies on the maintainer's approval of the locally built bytes. The checked metadata and report hashes bind the submitted files to that approval. CI cannot independently attest how the Mac compiled the wheel.

## Verify the public install and docs

For the current release, wait for npm approval (when applicable), publication of the release artifacts, and deployment of both the tagged and stable docs for that version. Then run **Verify public installation and docs** on the matching release tag. The check runs the homepage and `python/README.md` examples against the exact public base install. It verifies that CSV operations need the optional adapter, adds the CSV extra and checks the CSV README before adding JSON and Arrow. Fresh environments install `licanius.columns` and `licanius.csv` individually from PyPI. Each checks that the facade and sibling adapters are absent and runs the standalone checker and README example. The Node examples check the filtered CSV and diagnostics on separate output streams. It checks rendered onboarding links and any benchmark cards. It follows the package and README links to the matching tagged site and checks the stable publication and compatibility destinations. A failed link or missing anchor identifies the destination to repair.

```bash
gh workflow run public-release-smoke.yml --ref vX.Y.Z -f version=X.Y.Z
```

The input selects the documentation release. The workflow resolves each package version from its own manifest. For tags that include **Verify the public npm tarball against the annotated tag**, the checkout and npm manifest must match the tagged commit. Before running the Node examples, the workflow checks the manifest digest against the tag and verifies the public registry metadata and tarball SHA-256. Verify the native binary hashes separately under [the npm gates](#first-npm-release-in-015).

### Verify a historical release

Once the stable alias points to a newer release, rerunning an older smoke workflow can fail because it looks for the older version’s headings and links on the current stable site. From a checkout of the historical tag, check its versioned documentation without `--verify-stable`.

```bash
python scripts/check_published_docs.py --verify-navigation
```

The workflows for `v0.15.0` through `v0.18.0` also lack the automated npm tarball check. Verify these artifacts manually, substituting the release version for `0.15.0` in both commands.

1. Download `npm-manifest.json` from the matching GitHub Release. Compare its SHA-256 with `Verified npm manifest SHA-256` in the annotated tag and its commit with the tagged commit.
2. Compare `npm view licanius@0.15.0 dist.integrity` with the manifest’s `integrity` field.
3. Run `npm pack licanius@0.15.0 --ignore-scripts` and compare the archive’s SHA-256 with the manifest’s `sha256` field. Verify each native binary against its digest in the manifest.

## Python wheel targets

Release wheels use PyO3's CPython 3.11 stable ABI (`cp311-abi3`) for CPython 3.11+, with no separate wheel per Python minor version. The coordinated bundles from 0.15 through 0.21 require the following seven targets. The 0.14 release also shipped Intel Mac wheels.

| Target | Rust target | Runner | Compatibility |
|---|---|---|---|
| Linux glibc x86_64 | x86_64-unknown-linux-gnu | ubuntu-24.04 | manylinux_2_17 |
| Linux glibc AArch64 | aarch64-unknown-linux-gnu | ubuntu-24.04-arm | manylinux_2_28 |
| Linux musl x86_64 | x86_64-unknown-linux-musl | ubuntu-24.04 | musllinux_1_2 |
| Linux musl AArch64 | aarch64-unknown-linux-musl | ubuntu-24.04-arm | musllinux_1_2 |
| macOS Apple Silicon | aarch64-apple-darwin | Local release build, optional hosted `macos-15` | macOS 11.0+ ARM64 |
| Windows x86_64 | x86_64-pc-windows-msvc | windows-2022 | win_amd64 |
| Windows ARM64 | aarch64-pc-windows-msvc | windows-11-arm | win_arm64 |

For releases through 0.11, regular commit and PR CI run the six Linux and Windows wheel jobs by default. Use the `macos-wheels` label on a PR or the `macos_wheels` input on a manual CI run to include both Mac jobs. Tagged release CI always requires the Apple Silicon job. Set the repository Actions variable `RELEASE_MACOS_INTEL` to `true` before tagging to require the Intel job as well. The publish job verifies the selected wheels before uploading to PyPI. Intel Mac users can [build from source](guide/INSTALL.md#build-from-source) if their release has no wheel. The manifest lists the files built and tested in that run.

For 0.14, the Apple Silicon job uses the hosted ARM64 `macos-15` runner. Its wheel targets macOS 11.0 and later through `MACOSX_DEPLOYMENT_TARGET=11.0`. See the [GitHub-hosted runner labels](https://docs.github.com/en/actions/how-tos/write-workflows/choose-where-workflows-run/choose-the-runner-for-a-job).

Linux wheels use Zig for portable libc compatibility. Musl wheels are installed and tested in matching-architecture Alpine containers pinned by image index digest. Other wheels are tested on native runners. The matrix tests CPython 3.11 and 3.14 on each supported runner where available. Windows ARM64 builds the stable-ABI wheel and smoke-tests it with native CPython 3.14. The release workflow pins the PyPI publishing action by commit SHA.

Windows ARM64 runs the dependency-free Python record and JSON suites, including nested cases, on native CPython 3.14. Arrow ingestion is covered on the wheel targets with a compatible PyArrow producer. See [ADR-023](DECISIONS.md) and the [0.1 phase plan](phases/0.1.md).

## Current status

See [Releases and publication](releases/index.md) for published versions and post-tag evidence, including independent manifest verification. Tagged documentation stays tied to the release commit. Add the registry links and verified evidence to the maintained publication record after the post-publication smoke test passes.
