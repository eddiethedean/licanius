# licanius-pyo3

Shared Python binding code for the Licanius records, columns, CSV, JSON and Arrow adapters. It translates Python declarations into engine schemas and provides the protocol and result payloads shared by the native extensions.

The crate is intended for the matching Licanius adapters and their Python interface. Python applications should use the public `licanius` API. See the [architecture](https://licanius.readthedocs.io/en/v0.21.0/docs/ARCHITECTURE/#current-modules) and [Python installation guide](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/INSTALL/).
