# Licanius for Node.js

Validate CPU Arrow data against an exported Licanius version 1 contract. The Rust addon ships in the npm tarball. The IPC route needs no Apache Arrow JS installation. The table route uses the optional `apache-arrow@21.2.0` peer.

## Install the candidate

```sh
npm install ./licanius-0.15.0.tgz
npm install apache-arrow@21.2.0
```

Load the contract bytes exported by Python's `licanius.export_contract()`. The examples and the original Python 0.14 export are available in the [Phase 0.15 plan](https://github.com/eddiethedean/licanius/blob/release/phase-0.15/docs/phases/0.15.md#installed-workflow).

```js
import { readFileSync } from 'node:fs';
import { loadContract } from 'licanius';

const contract = loadContract(readFileSync('order.contract.json'));
const report = contract.validateIpc(readFileSync('invalid.arrow'), { maxErrors: 1 });
console.log(report.status, report.errorCount, report.errors);
```

Use `contract.validateTable(table)` for an existing Apache Arrow JS table. Both methods are synchronous. Call them in a Node worker thread when validation needs to run off the calling thread. An IPC source must be a fixed, unshared `Uint8Array` or `Buffer` containing one little-endian uncompressed V5 IPC stream with an explicit end marker. The table route checks the layouts and serializes to IPC. The addon snapshots the exact input view.

The report is immutable. Row positions and exact counts are BigInts. For JSON, pass a replacer to `JSON.stringify` that converts each BigInt to its decimal string. Invalid data and metadata return reports. Malformed input, exhausted limits and insufficient managed workspace raise a `LicaniusError` with a stable `code`.

The candidate targets Node 22.14+, 24.x and 26.x on Linux x64 and ARM64 with glibc 2.28+, macOS 15+ Apple Silicon and Windows x64. See the [support matrix and evidence gates](https://github.com/eddiethedean/licanius/blob/release/phase-0.15/docs/phases/0.15.md#routes-and-supported-layouts) for layout coverage and qualification status.
