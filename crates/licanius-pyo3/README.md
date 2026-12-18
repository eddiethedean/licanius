# licanius-pyo3

Shared Python binding code for the Licanius records, JSON, and Arrow adapters. It translates Python declarations into engine schemas and provides the protocol and result payloads shared by the native extensions.

The crate is intended for the matching Licanius adapters and their Python interface. Python applications should use the public `licanius` API. See the [adapter architecture](https://licanius.readthedocs.io/en/v0.12.2/docs/ADAPTERS/) and [Python installation guide](https://licanius.readthedocs.io/en/v0.12.2/docs/guide/INSTALL/).
