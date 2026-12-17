"""Build the isolated pure Python candidate while the combined build is active."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
PROJECT = """[build-system]
requires = ["setuptools>=80", "wheel"]
build-backend = "setuptools.build_meta"

[project]
name = "licanius"
version = "0.12.0.dev0"
description = "Validation for Python records, Arrow data and JSON"
requires-python = ">=3.11"
readme = "README.md"
license = "MIT"
license-files = ["LICENSE"]
dependencies = ["licanius-records==0.12.0.dev0"]

[project.optional-dependencies]
arrow = ["licanius-arrow==0.12.0.dev0", "pyarrow"]
json = ["licanius-json==0.12.0.dev0"]

[tool.setuptools]
packages = ["licanius"]

[tool.setuptools.package-data]
licanius = ["py.typed", "*.pyi"]
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    output = parser.parse_args().out.resolve()
    with TemporaryDirectory(prefix="licanius-interface-") as staging:
        project = Path(staging)
        (project / "pyproject.toml").write_text(PROJECT, encoding="utf-8")
        for name in ("README.md", "LICENSE"):
            shutil.copyfile(ROOT / name, project / name)
        shutil.copytree(
            ROOT / "python" / "licanius", project / "licanius",
            ignore=shutil.ignore_patterns("__pycache__", "*.so", "*.pyd"),
        )
        subprocess.run(
            [
                sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
                "--wheel-dir", str(output), str(project),
            ],
            check=True,
        )


if __name__ == "__main__":
    main()
