# Behavior-preserving refactor

The refactor starts at [`6e74489`](https://github.com/eddiethedean/licanius/commit/6e744894c463f0c845302fc4a986e06ff355fada), the pre-tag 0.3.0 commit. Its tree is `4291a97658dc3de1826776c8a284a3ff9935459a`, identical to the tree built at `c9e6674e71d2f457a08dd6a27923d13502e59971` in [CI run 46907242827](https://github.com/eddiethedean/licanius/actions/runs/46907242827). The [0.3.0 release evidence](releases/0.3.0.md) remains the historical record for that tree.

## Compatibility baseline

The pre-tag artifact manifest SHA-256 is `d42e89d70d7ab6c6b4a0e37e3bcd7d165bb4d50468a8dfd557e487c61fb2a154`. These are the distribution hashes from that manifest.

```text
acc68df90448ae887740fe105550db5f3645855813b75f9019e55f429b8b2a33  licanius-0.3.0-cp311-abi3-macosx_10_12_x86_64.whl
c58ca2d116cded80ae8f69e4c5f6c9d3b30f10bec5134006b794ea4a4591d0ac  licanius-0.3.0-cp311-abi3-macosx_11_0_arm64.whl
0fe663d8ea79effc16b453e6b30b139e11b0755f6a3461c9174ce0dd8a95fa88  licanius-0.3.0-cp311-abi3-manylinux_2_17_x86_64.manylinux2014_x86_64.whl
dfbe6e94d42c924b3f834c854a3690d08759644d8b4262a945871b58ca6a282f  licanius-0.3.0-cp311-abi3-manylinux_2_28_aarch64.whl
70f0e997da2e76beb94fe5518fa2b2df8684861039cb9f51ede696a3612b4938  licanius-0.3.0-cp311-abi3-musllinux_1_2_aarch64.whl
77c6a445188690d92f1484bd6199bc13c377e477caf116eadb05f4f52bf342ed  licanius-0.3.0-cp311-abi3-musllinux_1_2_x86_64.whl
97397b486143744418c4a1c626c0fc4c4aaf7d3a319bde4099a1fdc7c4ff195a  licanius-0.3.0-cp311-abi3-win_amd64.whl
643b66022fe10b0c0b54bf065264175e8a66389915c92c564623382343f457db  licanius-0.3.0-cp311-abi3-win_arm64.whl
cb122fb86d4ddf63d353344a9da55105ae3cc0128fc7b2d9d009ba9c4969c659  licanius-0.3.0.tar.gz
```

Use the installed-wheel suite for both sides of the comparison. The compatibility tests cover public package identities, call signatures, report fields including execution metadata, and itemized workspace and structured errors. The existing independent oracles, ownership fixtures, published 0.2.0 pickle fixtures, and process-pool exception tests remain part of the gate.

## Review sequence

1. Pin the compatibility baseline and test it against the original installed wheel.
2. Separate Python declarations, schema compilation, cache, and native result translation.
3. Isolate the Arrow adapter, with explicit ownership at each import boundary.
4. Separate Python row traversal, exact scalar parsing and coercion, and copy-on-write output.
5. Separate core schema compilation, diagnostics, kernels, workspace planning, and metadata comparison.
6. Type native failures and call modes, and share equivalent numeric rule preparation.

The [validation contract](CONTRACT.md) and [Phase 0.3 gates](phases/0.3.md#8-release-gates) govern the implementation. Compare performance against a release build of the baseline tree using the same toolchain, interpreter, and host as the refactor. Record execution metadata and managed workspace independently of timing. Publish refactor evidence separately from the pre-tag record.
