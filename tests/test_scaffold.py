from importlib import import_module
from importlib.metadata import version
from pathlib import Path
import tomllib


def test_native_extension_imports():
    import_module("licanius")
    import_module("licanius_records._records_native")


def test_installed_version_matches_project():
    project_file = Path(__file__).resolve().parents[1] / "pyproject.toml"
    with project_file.open("rb") as file:
        project_version = tomllib.load(file)["project"]["version"]
    assert version("licanius") == project_version
