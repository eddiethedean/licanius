---
name: licanius-native-verification
description: Verify Licanius runtime changes through installed native packages, including reader, adapter, Arrow ownership, diagnostics, and workspace regressions.
---

# Licanius native verification

1. Locate the affected public route and read [AGENTS.md](../../../AGENTS.md), the [validation contract](../../../docs/CONTRACT.md), and the applicable [roadmap](../../../ROADMAP.md) and phase gates. Use the supported route and options for the version under test.
2. Choose focused cases using [TESTING.md](../../../docs/TESTING.md). Derive expected results independently of the implementation. Check exact failure counts and ordered details when reports change. For changed Arrow or reader lifetimes, exercise success and the affected rejection or failure path with observable cleanup counts. For changed reservations, check exact fit and one byte short. For changed normalization, check source immutability and late-failure atomicity. Apply the cases relevant to the change.
3. Follow the [contributor build and install commands](../../../CONTRIBUTING.md#local-setup-and-checks). For the split Python packages, use [the adapter wheel builder](../../../scripts/build_adapter_wheels.py) and a clean environment with the pinned test dependencies. Build into a fresh artifact directory and install the matching package set and extras from it. Confirm the installed versions and import locations before testing, especially after rebuilding a wheel at the same version. Use the producer-free selection when appropriate and run the Arrow cases with the declared producer when required by the affected route.
4. Run the focused public integration tests against that install. Add the locked Rust checks for core or binding changes and the repository typing check for public typing changes. Use the declared CI matrix for platform claims and keep producer-dependent skips visible.

Report the tested revision or working tree, artifact and environment, commands and results, and any route that still needs verification.
