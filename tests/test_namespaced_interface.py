import subprocess
import sys
from importlib import import_module
from types import ModuleType

import licanius as lc
import licanius_api as api
import pytest


@pytest.mark.parametrize(
    ("name", "first"),
    [(name, package) for name in ("records", "json", "arrow") for package in ("licanius", "licanius_api")],
)
def test_reader_modules_are_importable_in_either_order_without_native_packages(name, first):
    code = """
import sys
from importlib import import_module
from importlib.abc import MetaPathFinder


class NoNativeImports(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] in {"licanius_records", "licanius_json", "licanius_arrow", "pyarrow"}:
            raise AssertionError(f"unexpected import: {fullname}")
        return None


sys.meta_path.insert(0, NoNativeImports())
name, first = sys.argv[1:]
import_module(f"{first}.{name}")

import licanius as lc
import licanius_api as api

public_module = getattr(lc, name)
shared_module = getattr(api, name)
assert import_module(f"licanius.{name}") is public_module
assert import_module(f"licanius_api.{name}") is shared_module
assert public_module.__all__ == shared_module.__all__
for symbol in public_module.__all__:
    assert getattr(public_module, symbol) is getattr(shared_module, symbol)

class Untouched:
    def __iter__(self):
        raise AssertionError("records source consumed on construction")

    def __arrow_c_stream__(self):
        raise AssertionError("Arrow source exported on construction")

assert isinstance(lc.records.read(Untouched()), lc.records.Reader)
assert isinstance(lc.records.read_one({}), lc.records.SingleReader)
assert isinstance(lc.json.read(b"malformed"), lc.json.Reader)
assert isinstance(lc.arrow.read(Untouched()), lc.arrow.Reader)
"""
    subprocess.run([sys.executable, "-c", code, name, first], check=True)


@pytest.mark.parametrize("package", [lc, api])
def test_removed_factories_and_top_level_reader_types(package):
    for name in ("records", "json", "arrow"):
        module = getattr(package, name)
        assert isinstance(module, ModuleType)
        assert not callable(module)
    for name in (
        "record", "RecordReader", "RecordsReader", "RecordsSettings", "JsonReader",
        "JsonSettings", "ArrowReader", "ArrowSettings", "ArrowTable",
    ):
        assert name not in package.__all__
        assert not hasattr(package, name)


@pytest.mark.parametrize("name", ["records", "json", "arrow"])
def test_native_package_has_no_public_reader_aliases(name):
    pytest.importorskip(f"licanius_{name}")
    native = import_module(f"licanius_{name}")
    namespaced = getattr(lc, name)
    for symbol in {*namespaced.__all__, name, "record", "RecordsReader", "JsonReader", "ArrowReader"}:
        assert not hasattr(native, symbol)
