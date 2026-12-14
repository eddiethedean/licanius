# Install Licanius

Use CPython 3.11 or newer. Published Licanius wheels include the Rust extension and support flat and nested Python records and JSON without additional dependencies. The Arrow quickstart also uses PyArrow as its CPU Arrow producer.

## Install in a virtual environment

From your project directory, create a fresh environment.

```bash
python -m venv .venv
source .venv/bin/activate
```

In Windows PowerShell, activate it with `.\.venv\Scripts\Activate.ps1`. You can also run the environment's Python directly, such as `.\.venv\Scripts\python.exe`, when activation is unavailable.

### Python records

```bash
python -m pip install --only-binary=:all: "licanius==0.7.0"
python -c "from importlib.metadata import version; import licanius; print(version('licanius'))"
```

The check prints `0.7.0`. This is the path for native Windows ARM64. [Python records quickstart](QUICKSTART.md#python-records) · [Nested quickstart](QUICKSTART.md#nested-records) · [JSON guide](JSON.md)

### Arrow tables, batches, and streams

To run the Arrow examples, install both wheels on regular CPython 3.11–3.14. The pinned PyArrow wheel requires glibc 2.28+ on glibc-based Linux and macOS 12+ on both Mac architectures. See the table below for Linux musl and Windows.

```bash
python -m pip install --only-binary=:all: "licanius==0.7.0" "pyarrow==23.0.1"
python -c "from importlib.metadata import version; import licanius, pyarrow; print(version('licanius'), pyarrow.__version__)"
```

The check prints `0.7.0 23.0.1`. Other producers can provide compatible Arrow C Data or C Stream exports. [Arrow quickstart](QUICKSTART.md#arrow-tables)

## Tested compatibility

The Licanius `cp311-abi3` wheels target regular CPython 3.11+. The CI wheel matrix covers CPython 3.11 and 3.14 on Arrow-capable targets. Native Windows ARM64 runs the dependency-free Python record and JSON suites on CPython 3.14. The PyArrow column gives the platform requirements for the pinned producer on CPython 3.11–3.14. [PyArrow 23.0.1 wheel files](https://pypi.org/project/pyarrow/23.0.1/#files)

| Platform | Architecture | Licanius wheel | Python records | PyArrow 23.0.1 wheel requirement |
|---|---|---|---|---|
| Linux glibc | x86-64 | manylinux 2.17 | Yes | glibc 2.28+ |
| Linux glibc | ARM64 | manylinux 2.28 | Yes | glibc 2.28+ |
| Linux musl | x86-64, ARM64 | musllinux 1.2 | Yes | musl 1.2+ |
| macOS | Intel | macOS 10.12+ wheel tag | Yes | macOS 12+ |
| macOS | Apple Silicon | macOS 11.0+ wheel tag | Yes | macOS 12+ |
| Windows | x86-64 | win_amd64 | Yes | win_amd64 |
| Windows | ARM64 | win_arm64 | Yes | Wheel unavailable |

If the pinned PyArrow wheel is unavailable on your system, start with [Python records](QUICKSTART.md#python-records) or use [a compatible CPU Arrow producer](ARROW.md#input-and-ownership). See the [release wheel matrix](../RELEASING.md#python-wheel-targets) for runner details.

## If pip cannot select a wheel

Run `python --version` and `python -m pip --version` to confirm which interpreter and environment pip is using. This command displays the interpreter, architecture, and compatible wheel tags.

```bash
python -m pip debug --verbose
```

If pip reports no matching distribution, upgrade pip inside the environment and compare the wheel tags with the table. Try the Python-record install by itself to distinguish a missing Licanius wheel from a missing PyArrow wheel. For an intentional source build, follow the [Rust and Python build instructions](../../CONTRIBUTING.md#local-setup-and-checks). An import check for the wheel should use the same Python executable as the install command.
