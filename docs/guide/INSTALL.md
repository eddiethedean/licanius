# Install Licanius

Use standard GIL-enabled CPython. Python records and JSON require only the Licanius wheel. The Arrow examples also install PyArrow. A wheel includes the Rust extension.

The standard commands install the platform wheel from PyPI. If a compatible wheel is unavailable, [build from the source archive](#build-from-source). For an offline or hash-pinned installation, use a [verified wheelhouse](#install-from-a-verified-wheelhouse).

These commands target 0.11.0. Check the [publication status and artifact links](../releases/0.11.0.md#publication).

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

### Python records

The same installation works for JSON, including on native Windows ARM64.

~~~bash
python -m pip install --only-binary=:all: "licanius==0.11.0"
python -c "from importlib.metadata import version; import licanius; print(version('licanius'))"
~~~

Expected output is `0.11.0`. [Validate Python dictionaries](QUICKSTART.md#python-records) · [Validate JSON](QUICKSTART.md#flat-json)

### Arrow tables, batches, and streams

The Arrow examples use the pinned PyArrow wheel. Check your platform in the table below before installing.

~~~bash
python -m pip install --only-binary=:all: "licanius==0.11.0"
python -m pip install --only-binary=:all: "pyarrow==23.0.1"
python -c "from importlib.metadata import version; import licanius, pyarrow; print(version('licanius'), pyarrow.__version__)"
~~~

Expected output is `0.11.0 23.0.1`. [Validate an Arrow table](QUICKSTART.md#arrow-tables) · [Check a sequence across batches](DATASETS.md)

## Tested compatibility

Licanius publishes `cp311-abi3` wheels for standard CPython 3.11 and later. Release CI exercises 3.11 and 3.14 on the selected Arrow-capable wheel targets and uses native 3.14 on Windows ARM64. The broader project test matrix covers standard CPython 3.11–3.14. The stable ABI describes wheel compatibility. Free-threaded CPython, PyPy, other interpreters, and later CPython minors are outside this release's tested scope.

| Platform | Architecture | Licanius wheel tag | Records and JSON | Arrow with PyArrow 23.0.1 |
|---|---|---|---|---|
| Linux glibc | x86-64 | manylinux 2.17 | Yes | glibc 2.28+ |
| Linux glibc | ARM64 | manylinux 2.28 | Yes | glibc 2.28+ |
| Linux musl | x86-64, ARM64 | musllinux 1.2 | Yes | musl 1.2+ |
| macOS | Intel | macOS 10.12+ tag (opt-in wheel) | Yes | macOS 12+ |
| macOS | Apple Silicon | macOS 11.0+ tag | Yes | macOS 12+ |
| Windows | x86-64 | win_amd64 | Yes | win_amd64 |
| Windows | ARM64 | win_arm64 | Yes | Pinned producer wheel unavailable. Arrow integration outside tested scope. |

Wheel tags specify platform compatibility. CI uses the runners and container images in the [wheel matrix](../RELEASING.md#python-wheel-targets). PyArrow 23.0.1 wheel availability above applies to standard CPython 3.11–3.14. [Pinned producer files](https://pypi.org/project/pyarrow/23.0.1/#files) · [Support policy](COMPATIBILITY.md)

Compatible CPU C Data or C Stream producers can also work. Test the actual producer and layout before relying on it. The Arrow guide includes the release's primary producer path and links to the measured Polars workload. [Producer contracts](ARROW.md#input-and-ownership)

## If pip cannot select a wheel

1. Run `python --version` and `python -m pip --version` inside the environment used by the application.
2. Upgrade pip in that environment if it is old. Run `python -m pip debug --verbose` and compare the compatible wheel tags to the table.
3. Install Licanius alone first. If only the pinned PyArrow wheel fails, run Arrow examples on a supported producer platform. For checks without dataset rules, you can also use compatible Python records or JSON.
4. When the Licanius wheel itself is unavailable, check the platform toolchain requirements for an [intentional source build](#build-from-source). The example commands use `--only-binary=:all:` so missing wheels fail early.

## Build from source

Use a fresh virtual environment. Install [rustup](https://rustup.rs/) with Rust 1.96 and a host linker. On macOS use Xcode Command Line Tools. On Linux use your distribution's C toolchain and linker. On Windows use the matching MSVC Build Tools and a Windows SDK. Check `rustc --version` and `cargo --version` before building.

Download `licanius-0.11.0.tar.gz` from the [PyPI release files](https://pypi.org/project/licanius/0.11.0/#files). From the directory containing the archive, build a wheel and install it with the same interpreter.

~~~bash
python -m pip wheel --no-deps --wheel-dir wheelhouse licanius-0.11.0.tar.gz
python -m pip install --no-index --find-links wheelhouse "licanius==0.11.0"
python -c "from importlib.metadata import version; import licanius; print(version('licanius'))"
~~~

The build may fetch the pinned maturin backend and Rust crates. The first command builds only Licanius. For Arrow examples install the producer separately. A successful source build validates your local toolchain combination. Supported release platforms and evidence are listed in the [compatibility policy](COMPATIBILITY.md).

## Install from a verified wheelhouse

Download the wheel for the destination's interpreter, operating system, and architecture from the [PyPI release files](https://pypi.org/project/licanius/0.11.0/#files). Look up its exact filename in the tagged distribution manifest or in the published PyPI release metadata. The [artifact links](../releases/0.11.0.md#publication) explain where to find both. Compare the downloaded wheel's SHA-256 with the expected value, then use that digest in the requirement below.

~~~text
licanius==0.11.0 --hash=sha256:<verified-wheel-digest>
~~~

Save that line in `requirements-verified.txt` and run:

~~~bash
python -m pip install --no-index --find-links wheelhouse --require-hashes -r requirements-verified.txt
python -c "from importlib.metadata import version; import licanius; print(version('licanius'))"
~~~

For an Arrow environment, include the producer wheel and its hash, plus any dependencies required by your chosen producer. [Artifact evidence](COMPATIBILITY.md#verify-release-artifacts)
