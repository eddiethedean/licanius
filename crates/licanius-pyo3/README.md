# licanius-pyo3

For the [0.16.0 release](https://github.com/eddiethedean/licanius/blob/dbb7c617b97c4b6982fc200dc312c29b5fb4756b/docs/releases/0.16.0.md), use `licanius-pyo3 = "=0.16.0"`. The versioned reference links below cover 0.15.0.

Shared Python binding code for the Licanius records, columns, JSON, and Arrow adapters. It translates Python declarations into engine schemas and provides the protocol and result payloads shared by the native extensions.

The crate is intended for the matching Licanius adapters and their Python interface. Python applications should use the public `licanius` API. See the [architecture](https://licanius.readthedocs.io/en/v0.15.0/docs/ARCHITECTURE/#current-modules) and [Python installation guide](https://licanius.readthedocs.io/en/v0.15.0/docs/guide/INSTALL/).
