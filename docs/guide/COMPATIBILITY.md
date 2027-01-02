# Compatibility and support

**0.21.** [CSV](CSV_RECORDS.md) uses existing v1 models. The reader settings stay local. Use 0.21.0 or later for native CSV in each runtime that reads it. [Upgrade from 0.20](MIGRATIONS.md#upgrade-to-021) · [Delivery and limits](../releases/0.21.0.md#limitations)

**0.20.** A v1 declaration with `kind: "extension"` requires a 0.20.0 or newer reader. [Upgrade receivers first](MIGRATIONS.md#upgrade-to-020). A successful load establishes that the reader understands the declaration. Check [transport support](../releases/0.20.0.md#layout-support) separately. For example, Node can load a dictionary of extension values but needs buffer descriptors to distinguish the marker placement.

Python and Node.js 0.21.0 both export and load version 1 contracts. Existing v1 artifacts keep their format. The five scalar and byte layouts added in 0.17 require at least a 0.17 reader. The seven collection and union tags require 0.18 or later. New storage placements and `encoding_chain` require 0.19 or later. Reader capabilities differ by layout, so check support in the receiving runtime. Use BigInt for 64-bit JavaScript record values and retain raw JSON tokens for large integers. [Contract exchange](CONTRACTS.md) · [Upgrade notes](MIGRATIONS.md#upgrade-to-021)

| Area | Interface and evidence |
|---|---|
| Node.js | [JavaScript and TypeScript API](../NODE_API.md), [platforms and Arrow JS peer](INSTALL.md#nodejs), [route restrictions](../NODE_API.md#validation-methods). |
| Python | The documented declarations, readers, reports, and exceptions in the facade and standalone dotted modules are the public Python interface. Use the installed release's [API reference](../API.md) and [input matrix](INPUTS.md). |
| Rust | Pin `licanius-core` and its matching Arrow Rust types. Use the [versioned Rust reference](RUST.md). `licanius-engine` supplies shared validation. The 0.11 series used `licanius-python` for its combined binding. |
| Runtimes and producers | The [install matrix](INSTALL.md#tested-compatibility) distinguishes tested interpreters and producer combinations from the wheel tags. |
| Diagnostics | Use documented codes and fields when automating handling. Human-readable exception messages can include producer text. Match the report or exception contract of your pinned release. |
| Changes before 1.0 | Review the changelog and [migration notes](MIGRATIONS.md), pin a version, and test upgrades on representative inputs. The roadmap defines the project's [conditions for considering 1.0](../../ROADMAP.md#full-arrow-type-coverage-before-10). |

The project currently provides public issue triage and a [security reporting route](../../SECURITY.md). There is no published long-term support window, security backport schedule, or response-time commitment. For an affected version, monitor the repository's [security advisories](https://github.com/eddiethedean/licanius/security/advisories) and the [release index](../releases/index.md). [Where to get help](../../SUPPORT.md)

## Verify release artifacts

Use the [0.21.0 release files](../releases/0.21.0.md#publication) for the seven Python distributions, npm package and Rust crates. Check the [maintained record](https://github.com/eddiethedean/licanius/blob/main/docs/releases/0.21.0.md#publication) for verification results.

Earlier publication records cover [0.20.0](../releases/0.20.0.md#publication), [0.19.0](../releases/0.19.0.md#publication) and [0.18.0](../releases/0.18.0.md#publication).

See the [0.17.0 publication record](../releases/0.17.0.md#publication) and [0.16.0 publication record](../releases/0.16.0.md#publication) for verified Python wheels, Rust crates and the Node tarball. For earlier versions, see the [0.15.0 publication record](../releases/0.15.0.md#publication), the [0.14.0 publication record](../releases/0.14.0.md#publication), [0.13.0 publication record](../releases/0.13.0.md#publication), [0.12.2 publication status](../releases/0.12.2.md#publication), [0.12.1 release files and checksums](../releases/0.12.1.md#publication), [partial 0.12.0 publication](../releases/0.12.0.md#publication), [0.11.0 release files and checksums](../releases/0.11.0.md#publication), [0.10.0 release files and checksums](../releases/0.10.0.md#publication) or the [0.9.0 publication record](../releases/0.9.0.md#publication). Compare the downloaded file's SHA-256 for the exact filename before installing from a [verified wheelhouse](INSTALL.md#install-from-a-verified-wheelhouse).

Earlier verification records include the [0.7.0 publication record](../releases/0.7.0.md#publication) and the [0.6.0 publication record](../releases/0.6.0.md#publication).

Use your own integrity and deployment controls for dependency mirrors or air-gapped installations. Licanius's workspace budget and producer trust assumptions apply equally when installed from a mirror. [Production boundaries](PRODUCTION.md) · [Dependency notices](../../LICENSES/THIRD-PARTY-NOTICES.md)
