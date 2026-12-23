import tomllib
from importlib.metadata import version
from pathlib import Path

import licanius
import licanius_api


def test_installed_version_matches_project():
    project_file = Path(__file__).resolve().parents[1] / "pyproject.toml"
    with project_file.open("rb") as file:
        project_version = tomllib.load(file)["project"]["version"]
    assert licanius.__version__ == licanius_api.__version__ == project_version
    for package in ("licanius", "licanius.api", "licanius.records", "licanius.columns"):
        assert version(package) == project_version
