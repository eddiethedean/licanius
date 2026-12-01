# Release evidence: 0.x.0

Status: **PENDING**. Copy for each actual release candidate and complete outside the frozen candidate tree, as described in [RELEASING.md](../RELEASING.md). Attach the approved evidence to the GitHub release and retain its hash separately. Never change a pending gate to pass without evidence.

- Release / phase:
- Frozen candidate commit SHA (full SHA, source of all built artifacts):
- Proposed tag (must resolve to that SHA):
- Review/maintainer approval of candidate SHA and artifact hashes:
- Location of approved evidence and separate SHA-256 record:
- Build toolchain and dependency lock:
- Target support matrix (platform, arch, interpreter, actual execution):
- Successful candidate workflow run ID / URL / frozen SHA:
- Approved candidate manifest SHA-256 and retained bundle location:
- Artifact filenames and SHA-256:
- CI/build/test URLs (including installed sdist and eight exact candidate cp311-abi3 wheels, including min/latest runtime execution):
- Raw benchmark artifact URLs and hashes:
- Known limitations and migration:
- Approved performance tradeoffs (if any; link decision and evidence):
- Dry-run publish verification:

| Gate | Status | Evidence / command / metric |
|---|---|---|
| U1 Scope | pending | |
| U2 Correctness | pending | |
| U3 Ownership | pending | |
| U4 Memory | pending | |
| U5 Diagnostics | pending | |
| U6 Performance | pending | |
| U7 Packaging | pending | |
| U8 Documentation | pending | |
| U9 Publication approval | pending | |
| Phase-specific gate IDs (expand all) | pending | |

## Publication verification (separate record after approval)

Preserve the approved gate record unchanged. Complete this section in a separate verification record linked to the original evidence.

- Approved evidence link and SHA-256:
- Verified tag target SHA:
- Public PyPI project/version and clean-install command/result:
- GitHub release/tag link:
- Published artifact hash verification:
- Release workflow and provenance:
- Publication date:
- Any post-publication incident/remediation:

A tagged release is not evidence of gate satisfaction. Until the approval and verification exist, report the actual state honestly.
