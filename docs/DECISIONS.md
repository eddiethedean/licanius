# Architecture decision log

Accepted here means an initial design direction, not a claim of implemented behavior. Record changes as new dated ADR entries containing context, options, decision, consequences, owner and test evidence.

| ID | State | Decision / required decision |
|---|---|---|
| ADR-001 | accepted (direction) | Clean start; prior prototype is evidence only; no implementation copied or published. |
| ADR-002 | accepted (direction) | Rust core separate from thin PyO3 adapter, maturin build; Python declarative interface. |
| ADR-003 | accepted (direction) | Validation only, strict exact physical types, no coercion or reconstruction. |
| ADR-004 | accepted (direction) | Use Arrow C Data/Stream PyCapsules for compatible CPU inputs; zero-copy only as supported, explicit producer trust boundary. |
| ADR-005 | accepted (direction) | Exact counts, deterministic bounded prefix, managed workspace vs RSS separation. |
| ADR-006 | pending 0.1 | Owner selects project license, copyright attribution, package ownership and repository release permissions. |
| ADR-007 | pending 0.1 | Confirm initial supported Python/OS/architecture matrix, minimum Rust/Python versions and exact Arrow dependency family. |
| ADR-008 | pending 0.1 | Finalize public schema API/error codes/defaults, structural vs value semantics, memory categories. |
| ADR-009 | pending 0.3 | Choose parallel/SIMD dispatch/pool policy by scalar parity and measured threshold; fallback required. |
| ADR-010 | pending 0.4 | Large-report global quota strategy and encoded storage cache accounting. |
| ADR-011 | pending 0.5+ | Variable-width/nested type semantics and bounded algorithm choices; scoped later rule model. |
| ADR-012 | pending 0.1 | PyPI Trusted Publishing, release matrix and protected environment setup. |

No license or publishing setup is assumed. Deferred decisions are gates only at their target phase; do useful implementation work independently.
