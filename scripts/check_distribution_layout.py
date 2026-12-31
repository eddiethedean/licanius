"""Verify candidate file ownership and imports from separate install directories."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from packaging.utils import parse_wheel_filename

PROBE = r"""
import importlib
import pathlib
import sys

facade, api, facade_first = sys.argv[1:]
roots = [facade, api] if facade_first == "yes" else [api, facade]
sys.path[:0] = roots
import licanius as lc
import licanius.api as shared
import licanius_api as legacy

assert pathlib.Path(lc.__file__).is_relative_to(facade)
assert pathlib.Path(shared.__file__).is_relative_to(api)
assert lc.ValidationModel is shared.ValidationModel is legacy.ValidationModel
for adapter in ("records", "columns", "json", "arrow", "csv"):
    module = importlib.import_module(f"licanius.{adapter}")
    assert pathlib.Path(module.__file__).is_relative_to(api)
    assert module.read is getattr(legacy, adapter).read
    assert getattr(lc, adapter) is module

class Reading(shared.ValidationModel):
    value: int

schema = shared.load_contract(shared.export_contract(Reading.compile()))
assert lc.records.read([{"value": 1}]).validate(schema).valid
assert lc.columns.read({"value": [1]}).validate(schema).valid
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel_dirs", nargs="+", type=Path)
    args = parser.parse_args()
    wheels: dict[str, Path] = {}
    owners = {}
    for directory in args.wheel_dirs:
        for path in directory.glob("*.whl"):
            project, _, _, _ = parse_wheel_filename(path.name)
            if project in wheels:
                raise SystemExit(f"multiple wheels for {project}")
            wheels[project] = path
            with ZipFile(path) as wheel:
                for name in wheel.namelist():
                    if name.endswith("/") or ".dist-info/" in name:
                        continue
                    previous = owners.setdefault(name, project)
                    if previous != project:
                        raise SystemExit(f"{name} is owned by {previous} and {project}")
    root = "licanius/__init__.py"
    if owners.get(root) != "licanius":
        raise SystemExit(f"{root} must be owned by the facade")
    for module in ("api", "records", "columns", "json", "arrow", "csv"):
        for name in ("__init__.py", "py.typed"):
            filename = f"licanius/{module}/{name}"
            if owners.get(filename) != "licanius-api":
                raise SystemExit(f"{filename} must be owned by the shared API wheel")

    with TemporaryDirectory(prefix="licanius-import-roots-") as directory:
        facade = Path(directory) / "facade"
        api = Path(directory) / "api"
        base = [sys.executable, "-m", "pip", "install", "--no-deps", "--no-index", "--target"]
        subprocess.run([*base, str(facade), str(wheels.pop("licanius"))], check=True)
        subprocess.run([*base, str(api), *map(str, wheels.values())], check=True)
        if sys.version_info < (3, 13) and not (api / "typing_extensions.py").is_file():
            import typing_extensions
            shutil.copyfile(typing_extensions.__file__, api / "typing_extensions.py")
        for order in ("yes", "no"):
            subprocess.run([sys.executable, "-I", "-S", "-c", PROBE, str(facade), str(api), order],
                           cwd=directory, check=True)
    print("Verified wheel ownership and two separate import root orders")


if __name__ == "__main__":
    main()
