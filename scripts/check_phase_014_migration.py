"""Rehearse the 0.14 package lifecycle with offline wheelhouses."""

from __future__ import annotations

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory
import venv

ADAPTERS = ("records", "columns", "json", "arrow")

PROBE = r"""
from importlib import import_module
from importlib.metadata import distributions
from importlib.util import find_spec
import json
from pathlib import Path
import re
import sys
import sysconfig

version, facade, arrow_producer, first, *adapters = sys.argv[1:]
facade = facade == "yes"
arrow_producer = arrow_producer == "yes"
site = Path(sysconfig.get_path("purelib")).resolve()
projects = {}
owners = {}
for dist in distributions():
    name = re.sub(r"[-_.]+", "-", dist.metadata["Name"]).lower()
    if name == "licanius" or name.startswith("licanius-"):
        assert name not in projects and dist.version == version, (name, dist.version)
        projects[name] = dist.version
        for file in dist.files:
            path = dist.locate_file(file).resolve()
            assert path.is_relative_to(site) and path.exists(), path
            assert path not in owners, (path, owners.get(path), name)
            owners[path] = name
expected = {"licanius-api", *(f"licanius-{name}" for name in adapters)}
if facade:
    expected.add("licanius")
assert set(projects) == expected, projects
assert (find_spec("pyarrow") is not None) == arrow_producer

if version == "0.14.0" and first != "-":
    import_module(f"licanius.{first}")
import licanius_api as api
lc = import_module("licanius") if facade else api
if version == "0.14.0":
    import licanius.api as shared
    assert shared.ValidationModel is api.ValidationModel is lc.ValidationModel
    for name in ("records", "columns", "json", "arrow"):
        module = import_module(f"licanius.{name}")
        assert module.read is getattr(api, name).read
        assert not (site / "licanius" / f"{name}.py").exists()
        if name not in adapters:
            assert find_spec(f"licanius_{name}") is None
else:
    assert not (site / "licanius" / "api" / "__init__.py").exists()
    assert not (site / "licanius" / "columns" / "__init__.py").exists()
    assert find_spec("licanius_columns") is None
    # Pip may leave namespace directories containing only ignored __pycache__ files.
    public_root = site / "licanius"
    for name in ("api", "columns", "records", "json", "arrow"):
        assert not list((public_root / name).rglob("*.py"))
        assert not list((public_root / name).rglob("*.pyi"))
    if not facade:
        assert not list(public_root.rglob("*.py"))
        assert not list(public_root.rglob("*.pyi"))

class Model(api.ValidationModel):
    amount: api.PositiveInt

if not adapters:
    for run in (Model.compile, lambda: api.records.read([{"amount": 1}]).validate(Model)):
        try:
            run()
        except ImportError as error:
            assert "no Licanius adapter is installed" in str(error) or "Install licanius.records" in str(error)
        else:
            raise AssertionError("API-only native operation must require a provider")
else:
    schema = Model.compile()
    if version == "0.14.0":
        schema = api.load_contract(api.export_contract(schema))

readers = {
    "records": lambda: lc.records.read([{"amount": 1}, {"amount": 0}]),
    "columns": lambda: lc.columns.read({"amount": [1, 0]}),
    "json": lambda: lc.json.read(b'[{"amount":1},{"amount":0}]'),
}
if arrow_producer:
    import pyarrow as pa
    readers["arrow"] = lambda: lc.arrow.read(pa.table({"amount": pa.array([1, 0], type=pa.int64())}))
for name in adapters:
    if name == "arrow" and not arrow_producer:
        assert lc.arrow.read(None).check_support(schema).supported
        continue
    reader = readers[name]()
    report, output = reader.normalize(schema)
    assert output is None and report.rows_examined == 2 and report.error_count == 1
    assert [(issue.row, issue.path, issue.code) for issue in report.errors] == [(1, ("amount",), "lower_bound")]
    if name == "arrow":
        valid = lc.arrow.read(pa.table({"amount": pa.array([1], type=pa.int64())}))
    elif name == "columns":
        valid = lc.columns.read({"amount": [1]})
    elif name == "records":
        valid = lc.records.read([{"amount": 1}])
    else:
        valid = lc.json.read(b'[{"amount":1}]')
    result, output = valid.normalize(schema)
    assert result.valid and result.rows_examined == 1 and output is not None

print(json.dumps({"distributions": projects, "owned_files": len(owners), "first_adapter": first,
                  "arrow_producer": arrow_producer}))
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-wheels", type=Path, required=True)
    parser.add_argument("--candidate-revision", required=True)
    parser.add_argument("--baseline-wheels", type=Path, required=True)
    parser.add_argument("--dependency-wheels", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    def hashes(folder):
        result = {}
        for wheel in sorted(folder.glob("*.whl")):
            with wheel.open("rb") as stream:
                result[wheel.name] = file_digest(stream, "sha256").hexdigest()
        return result

    candidate_hashes = hashes(args.candidate_wheels)
    for name, digest in candidate_hashes.items():
        provenance = json.loads((args.candidate_wheels / f"{name}.provenance.json").read_text())
        assert provenance == {"commit": args.candidate_revision, "sha256": digest}

    results = []
    with TemporaryDirectory(prefix="licanius-014-lifecycle-") as temporary:
        root = Path(temporary)
        probe = root / "probe.py"
        probe.write_text(PROBE)

        def environment(name):
            path = root / name
            venv.EnvBuilder(with_pip=True).create(path)
            return path / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")

        def pip(python, *params):
            subprocess.run([str(python), "-I", "-m", "pip", "--disable-pip-version-check", "--no-cache-dir", *params],
                           cwd=root, check=True, stdout=sys.stderr)

        def install(python, wheelhouse, *requirements):
            pip(python, "install", "--no-index", "--only-binary=:all:",
                "--find-links", str(wheelhouse.resolve()), "--find-links", str(args.dependency_wheels.resolve()),
                *requirements)

        def check(python, stage, adapters=(), *, facade=False, arrow=False, old=False, first="-"):
            pip(python, "check")
            version = "0.13.0" if old else "0.14.0"
            print(stage, file=sys.stderr, flush=True)
            command = [str(python), "-I", str(probe), version, "yes" if facade else "no",
                       "yes" if arrow else "no", first, *adapters]
            observed = json.loads(subprocess.check_output(command, cwd=root, text=True))
            results.append({"stage": stage, **observed})

        candidate, baseline = args.candidate_wheels, args.baseline_wheels
        python = environment("api")
        install(python, candidate, "licanius.api==0.14.0")
        check(python, "API only")

        for adapter in ADAPTERS:
            python = environment(adapter)
            install(python, candidate, f"licanius.{adapter}==0.14.0")
            check(python, "Standalone, adapter first", (adapter,), first=adapter)
            check(python, "Standalone, API first", (adapter,))
            if adapter == "arrow":
                install(python, args.dependency_wheels, "pyarrow==23.0.1")
                check(python, "Standalone Arrow with producer", ("arrow",), arrow=True)

        python = environment("facade")
        install(python, candidate, "licanius==0.14.0")
        check(python, "Facade base", ADAPTERS[:2], facade=True)
        install(python, candidate, "licanius[json]==0.14.0")
        check(python, "Facade JSON extra", ADAPTERS[:3], facade=True)
        pip(python, "uninstall", "-y", "licanius.json")
        install(python, candidate, "licanius[arrow]==0.14.0")
        check(python, "Facade Arrow extra", ("records", "columns", "arrow"), facade=True, arrow=True)
        install(python, candidate, "licanius.json==0.14.0")
        check(python, "Optional adapter after facade", ADAPTERS, facade=True, arrow=True)

        for facade in (False, True):
            for separator in ("-", "."):
                label = f"{'Facade' if facade else 'Direct'} with {separator!r} requirements"
                python = environment(f"upgrade-{facade}-{ord(separator)}")
                names = ("records", "json", "arrow")
                old_pins = [f"licanius{separator}{name}==0.13.0" for name in names]
                new_pins = [f"licanius{separator}{name}==0.14.0" for name in names]

                source = ["licanius[arrow,json]==0.13.0"] if facade else []
                install(python, baseline, *source, *old_pins, "pyarrow==23.0.1")
                check(python, f"{label}, before upgrade", ("records", "json", "arrow"),
                      facade=facade, arrow=True, old=True)
                target = ["licanius[arrow,json]==0.14.0"] if facade else []
                install(python, candidate, *target, *new_pins)
                check(python, f"{label}, after upgrade", ADAPTERS if facade else ("records", "json", "arrow"),
                      facade=facade, arrow=True)
                if facade:
                    pip(python, "uninstall", "-y", "licanius.columns")
                install(python, baseline, *source, *old_pins)
                check(python, f"{label}, after downgrade", ("records", "json", "arrow"),
                      facade=facade, arrow=True, old=True)
                if not facade and separator == ".":
                    install(python, candidate, *new_pins)
                    check(python, "Standalone adapters before facade", ("records", "json", "arrow"), arrow=True)
                    install(python, candidate, "licanius[arrow,json]==0.14.0")
                    check(python, "Facade after standalone adapters", ADAPTERS, facade=True, arrow=True)
                    pip(python, "uninstall", "-y", "licanius")
                    check(python, "Facade removed, all adapters remain", ADAPTERS, arrow=True)
                    pip(python, "uninstall", "-y", "licanius.json")
                    check(python, "JSON removed, sibling adapters remain", ("records", "columns", "arrow"), arrow=True)

    args.out.write_text(json.dumps({
        "platform": platform.platform(), "python": platform.python_version(),
        "candidate_revision": args.candidate_revision, "candidate_wheels": candidate_hashes,
        "baseline_wheels": hashes(args.baseline_wheels),
        "dependency_wheels": hashes(args.dependency_wheels), "results": results,
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
