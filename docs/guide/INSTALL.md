# Install Licanius

Choose a runtime and install the packages you need for [Licanius 0.21.0](../releases/0.21.0.md#publication). Keep all Licanius packages in an environment on the same version.

## Node.js

Use npm for JavaScript or TypeScript. See [tarball and binary details](../releases/0.21.0.md#publication). Only the Arrow JS table route requires the optional peer.

```sh
npm install licanius@0.21.0
```

For `validateTable` and `normalizeTable`, also run `npm install apache-arrow@21.2.0`. Records, columns, CSV, JSON, direct buffers and IPC work without that package. The native addon is bundled. No Python installation or local Rust build is required.

| Node.js lines | Platform | Architecture |
|---|---|---|
| 22.x from 22.14.0, 24.x, 26.x | Linux with glibc 2.28+ | x64, ARM64 |
| 22.x from 22.14.0, 24.x, 26.x | macOS 15+ | Apple Silicon |
| 22.x from 22.14.0, 24.x, 26.x | Windows | x64 |

The npm package excludes musl Linux, Intel macOS and native Windows ARM64. The Python wheel matrix below applies separately. [Run your first batch](NODE.md) · [Diagnose installation errors](TROUBLESHOOTING.md#nodejs)

## Python

Use standard GIL-enabled CPython. The base install for 0.21.0 contains `licanius`, `licanius.api`, `licanius.records` and `licanius.columns`. Add the CSV, JSON or Arrow extra for its native adapter. The Arrow extra also installs PyArrow. Keep all Licanius packages on the same version.

Build from source if a compatible wheel is unavailable, or use a verified wheelhouse for offline or hash-pinned installs. [Publication record](../releases/0.21.0.md#publication) · [Build from source](#build-from-source) · [Verified wheelhouse](#install-from-a-verified-wheelhouse)

## Install in a virtual environment

=== "macOS and Linux"

    ~~~bash
    python3 -m venv .venv
    source .venv/bin/activate
    ~~~

=== "Windows PowerShell"

    ~~~powershell
    py -3 -m venv .venv
    .\.venv\Scripts\Activate.ps1
    ~~~

Check `python --version` inside the environment. When activation is unavailable, substitute the environment executable for `python` below. On PowerShell use `.\.venv\Scripts\python.exe`. On macOS and Linux use `.venv/bin/python`.

### Standalone adapters

Pick the adapter for the input you use. Each command works in an environment without the facade. The adapter installs the matching `licanius.api` dependency.

| Input | Install | Import |
|---|---|---|
| Dictionaries | `python -m pip install --only-binary=:all: "licanius.records==0.21.0"` | `import licanius.records as records` |
| Python columns | `python -m pip install --only-binary=:all: "licanius.columns==0.21.0"` | `import licanius.columns as columns` |
| UTF-8 CSV | `python -m pip install --only-binary=:all: "licanius.csv==0.21.0"` | `import licanius.csv as csv_reader` |
| JSON bytes | `python -m pip install --only-binary=:all: "licanius.json==0.21.0"` | `import licanius.json as json_reader` |
| CPU Arrow | `python -m pip install --only-binary=:all: "licanius.arrow==0.21.0"` | `import licanius.arrow as arrow` |

Import shared declarations from `licanius.api`. For Arrow, install PyArrow separately if you need a PyArrow producer or typed normalized output. [Choose a reader](INPUTS.md)

<a name="python-records"></a>
## Python records and columns

The base distribution includes records and columns support, including on native Windows ARM64. On Python 3.11 and 3.12, pip also installs `typing_extensions`. Include its wheel when preparing an offline installation for those versions.

~~~bash
python -m pip install --only-binary=:all: "licanius==0.21.0"
python -c "from importlib.metadata import version; import licanius; print(version('licanius'))"
~~~

Expected output is `0.21.0`. [Validate Python dictionaries](QUICKSTART.md#python-records) · [Validate Python columns](COLUMNS.md)

### Native CSV

~~~bash
python -m pip install --only-binary=:all: "licanius[csv]==0.21.0"
~~~

Use [`lc.csv.read`](CSV_RECORDS.md) for files, bytes or byte chunks. The adapter works without pandas, PyArrow or the JSON adapter. Install pandas separately to consume filtered bytes in a DataFrame.

### Raw JSON

~~~bash
python -m pip install --only-binary=:all: "licanius[json]==0.21.0"
~~~

[Validate JSON](QUICKSTART.md#flat-json)

### Arrow tables, batches, and streams

The Arrow examples use the pinned PyArrow wheel. Check your platform in the table below before installing.

~~~bash
python -m pip install --only-binary=:all: "licanius[arrow]==0.21.0" "pyarrow==23.0.1"
python -c "from importlib.metadata import version; import licanius, pyarrow; print(version('licanius'), pyarrow.__version__)"
~~~

Expected output is `0.21.0 23.0.1`. [Validate an Arrow table](QUICKSTART.md#arrow-tables) · [Check a sequence across batches](DATASETS.md)

### Use a direct Arrow producer

With a compatible CPU C Data or C Stream producer such as Polars, install the matching Arrow adapter directly. This works for validation, metadata checks and report-only text conversion. Install PyArrow as well to return typed tables.

~~~bash
python -m pip install --only-binary=:all: "licanius.arrow==0.21.0"
~~~

Import `licanius.arrow` and call its `read()` factory with your producer. Import `licanius.api` for shared declarations.

[Polars example](ARROW.md#validate-a-polars-dataframe)

## Tested compatibility

Licanius publishes `cp311-abi3` wheels for standard CPython 3.11 and later. Release CI exercises 3.11 and 3.14 on the selected Arrow-capable wheel targets and uses native 3.14 on Windows ARM64. The broader project test matrix covers standard CPython 3.11–3.14. The stable ABI describes wheel compatibility. Free-threaded CPython, PyPy, other interpreters, and later CPython minors are outside this release's tested scope.

| Platform | Architecture | Licanius wheel tag | Records, columns, CSV and JSON | Arrow with PyArrow 23.0.1 |
|---|---|---|---|---|
| Linux glibc | x86-64 | manylinux 2.17 | Yes | glibc 2.28+ |
| Linux glibc | ARM64 | manylinux 2.28 | Yes | glibc 2.28+ |
| Linux musl | x86-64, ARM64 | musllinux 1.2 | Yes | musl 1.2+ |
| macOS | Apple Silicon | macOS 11.0+ tag | Yes | macOS 12+ |
| Windows | x86-64 | win_amd64 | Yes | win_amd64 |
| Windows | ARM64 | win_arm64 | Yes | Direct Arrow protocols tested. Pinned PyArrow wheel unavailable. |

Starting with 0.15.0, macOS wheels are available only for Apple Silicon. Intel Mac users can keep the 0.14.0 wheels or attempt a [source build](#build-from-source) outside the tested matrix. Wheel tags specify platform compatibility. CI uses the runners and container images in the [wheel matrix](../RELEASING.md#python-wheel-targets). PyArrow 23.0.1 wheel availability above applies to standard CPython 3.11–3.14. [Pinned producer files](https://pypi.org/project/pyarrow/23.0.1/#files) · [Support policy](COMPATIBILITY.md)

Compatible CPU C Data or C Stream producers can also work. Test the actual producer and layout before relying on it. The Arrow guide includes the release's primary producer path and links to the measured Polars workload. [Producer contracts](ARROW.md#input-and-ownership)

## If pip cannot select a wheel

1. Run `python --version` and `python -m pip --version` inside the environment used by the application.
2. Upgrade pip in that environment if it is old. Run `python -m pip debug --verbose` and compare the compatible wheel tags to the table.
3. Install the base package for records and columns. If PyArrow is unavailable, install `licanius.arrow` for compatible C Data and C Stream producers. Use the CSV extra for CSV and the JSON extra for JSON arrays.
4. When the Licanius wheel itself is unavailable, check the platform toolchain requirements for an [intentional source build](#build-from-source). The example commands use `--only-binary=:all:` so missing wheels fail early.

## Build from source

Use a fresh virtual environment. Install [rustup](https://rustup.rs/) with Rust 1.96 and a host linker. On macOS use Xcode Command Line Tools. On Linux use your distribution's C toolchain and linker. On Windows use the matching MSVC Build Tools and a Windows SDK. Check `rustc --version` and `cargo --version` before building.

Use the [publication record](../releases/0.21.0.md#publication) to find `licanius_api-0.21.0.tar.gz`, `licanius-0.21.0.tar.gz`, `licanius_records-0.21.0.tar.gz` and `licanius_columns-0.21.0.tar.gz` and verify their SHA-256 digests. Build the four base packages and install them with the same interpreter.

~~~bash
python -m pip wheel --no-deps --wheel-dir wheelhouse licanius_api-0.21.0.tar.gz licanius-0.21.0.tar.gz licanius_records-0.21.0.tar.gz licanius_columns-0.21.0.tar.gz
python -m pip download --no-deps --only-binary=:all: --dest wheelhouse "typing_extensions==4.15.0; python_version < '3.13'"
python -m pip install --no-index --find-links wheelhouse "licanius==0.21.0"
python -c "from importlib.metadata import version; import licanius; print(version('licanius'))"
~~~

Build the matching CSV (`licanius_csv-0.21.0.tar.gz`), JSON or Arrow source distribution in the same way when needed. Include the corresponding wheel and, for the Arrow extra, a compatible PyArrow wheel in the wheelhouse. The native build may fetch the pinned maturin backend and Rust crates. [Platform support](COMPATIBILITY.md)

## Install from a verified wheelhouse

Collect the `licanius.api`, `licanius`, `licanius.records` and `licanius.columns` wheels for the destination's platform. For Python 3.11 and 3.12, also collect the `typing_extensions` wheel pinned below. Add the optional adapter and producer wheels for your route. Match each exact Licanius filename against `digests.sha256` for 0.21.0. Verify third-party wheels against the checksums for their respective releases. To install the base packages with pip's hash checking, save these lines in `requirements-verified.txt` and replace each applicable placeholder with its verified digest. [Release checksums](../releases/0.21.0.md#publication)

~~~text
licanius.api==0.21.0 --hash=sha256:<verified-api-digest>
licanius==0.21.0 --hash=sha256:<verified-interface-digest>
licanius.records==0.21.0 --hash=sha256:<verified-records-digest>
licanius.columns==0.21.0 --hash=sha256:<verified-columns-digest>
typing_extensions==4.15.0 ; python_version < "3.13" --hash=sha256:<verified-typing-extensions-digest>
~~~

~~~bash
python -m pip install --no-index --find-links wheelhouse --require-hashes -r requirements-verified.txt
python -c "from importlib.metadata import version; import licanius; print(version('licanius'))"
~~~

Include hashes for every dependency in an optional route, including PyArrow when it is required. [Artifact evidence](COMPATIBILITY.md#verify-release-artifacts)
