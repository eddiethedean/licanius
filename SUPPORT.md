# Get help with Licanius

Start with [Troubleshooting and FAQ](docs/guide/TROUBLESHOOTING.md) for installation, schema mismatches, report behavior, and JSON errors. Use [Compatibility and support](docs/guide/COMPATIBILITY.md) for the tested environment and release policy.

| Topic | Where to go |
|---|---|
| Usage or compatibility question | Search [GitHub issues](https://github.com/eddiethedean/licanius/issues). If you still need help, [open a usage question](https://github.com/eddiethedean/licanius/issues/new?title=Usage%20question%3A%20). |
| Reproducible bug or docs gap | Use the [issue chooser](https://github.com/eddiethedean/licanius/issues/new/choose). |
| Benchmark result or regression | Choose **Benchmark report** in the [issue chooser](https://github.com/eddiethedean/licanius/issues/new/choose) and attach the raw output for the matched workload. |
| Security vulnerability | Follow the private route in the [security policy](SECURITY.md). |
| Conduct concern | Use the reporting routes in the [Code of Conduct](CODE_OF_CONDUCT.md). |
| Contributing | Follow [Your first pull request](CONTRIBUTING.md#your-first-pull-request). |

For Node.js issues, include `node --version`, `npm --version`, `npm ls licanius apache-arrow`, OS, CPU and Linux libc when applicable. State which [validation method](docs/NODE_API.md#validation-methods) failed, whether you enabled trusted reads, and the report status or error code. See [Node troubleshooting](docs/guide/TROUBLESHOOTING.md#nodejs).

For a Python report, include the Licanius version, interpreter, OS and architecture, a minimal synthetic schema and input, the method and options you called, and the observed report or exception attributes. For Arrow, provide the producer version and physical schema. For JSON, give a small bytes fixture and any error code or offset. For installation, provide the failing command and relevant wheel tags from `python -m pip debug --verbose`. Redact sensitive filenames, field names, and payloads.
