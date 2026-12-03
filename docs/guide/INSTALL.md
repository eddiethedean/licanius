# Install Licanius 0.4.0

Use CPython 3.11 or newer. Licanius wheels include the Rust extension. The Python-record path needs only Licanius. The Arrow quickstart also uses PyArrow as its CPU Arrow producer.

## Install in a virtual environment

From your project directory, create a fresh environment.

```bash
python -m venv .venv
source .venv/bin/activate
```

In Windows PowerShell, activate it with `.\.venv\Scripts\Activate.ps1`. You can also run the environment's Python directly, such as `.\.venv\Scripts\python.exe`, when activation is unavailable.

### Python records

```bash
python -m pip install --only-binary=:all: "licanius==0.4.0"
python -c "from importlib.metadata import version; import licanius; print(version('licanius'))"
```

The check prints `0.4.0`. This is the path for native Windows ARM64. [Validate your first Python records](QUICKSTART.md#python-records)

### Arrow tables, batches, and streams

Use a platform with a compatible CPU Arrow producer. To run the tested PyArrow examples, install both wheels.

```bash
python -m pip install --only-binary=:all: "licanius==0.4.0" "pyarrow==23.0.1"
python -c "from importlib.metadata import version; import licanius, pyarrow; print(version('licanius'), pyarrow.__version__)"
```

The check prints `0.4.0 23.0.1`. Other producers can provide compatible Arrow C Data or C Stream exports. [Validate your first Arrow table](QUICKSTART.md#arrow-tables)

## Tested compatibility

The `cp311-abi3` wheels target regular CPython 3.11+. The 0.4.0 release matrix exercises CPython 3.11 and 3.14 on Arrow-capable wheel targets and native CPython 3.14 for Windows ARM64 rows. The Arrow column lists installed-wheel coverage with the pinned test producer, PyArrow 23.0.1.

| Platform | Architecture | Licanius wheel | Python records | PyArrow validation tested |
|---|---|---|---|---|
| Linux glibc | x86-64 | manylinux 2.17 | Yes | Yes |
| Linux glibc | ARM64 | manylinux 2.28 | Yes | Yes |
| Linux musl | x86-64, ARM64 | musllinux 1.2 | Yes | Yes |
| macOS | Intel | macOS 10.12+ wheel tag | Yes | Yes |
| macOS | Apple Silicon | macOS 11.0+ wheel tag | Yes | Yes |
| Windows | x86-64 | win_amd64 | Yes | Yes |
| Windows | ARM64 | win_arm64 | Yes | — |

An operating system that accepts the Licanius wheel can still require a newer OS for a particular PyArrow wheel. See the [release wheel matrix](../RELEASING.md#python-wheel-targets) for runner details.

## If pip cannot select a wheel

Run `python --version` and `python -m pip --version` to confirm which interpreter and environment pip is using. This command displays the interpreter, architecture, and compatible wheel tags.

```bash
python -m pip debug --verbose
```

If pip reports no matching distribution, upgrade pip inside the environment and compare the wheel tags with the table. Try the Python-record install by itself to distinguish a missing Licanius wheel from a missing PyArrow wheel. For an intentional source build, follow the [Rust and Python build instructions](../../CONTRIBUTING.md#local-setup-and-checks). An import check for the wheel should use the same Python executable as the install command.
