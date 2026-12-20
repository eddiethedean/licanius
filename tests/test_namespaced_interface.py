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


@pytest.mark.parametrize(
    ("parent", "child"), [
        (parent, child)
        for parent in (lc.records.Model, lc.json.Model, lc.arrow.Model)
        for child in (lc.records.Model, lc.json.Model, lc.arrow.Model)
        if parent is not child
    ],
)
def test_model_families_reject_mixed_inheritance_and_nesting(parent, child):
    mixed = type("Mixed", (parent, child), {"__annotations__": {"value": int}})
    with pytest.raises(lc.SchemaError, match="at most one adapter family"):
        mixed.compile()

    foreign = type("Foreign", (child,), {"__annotations__": {"value": int}})
    nested = type("Nested", (parent,), {"__annotations__": {"items": list[foreign]}})
    with pytest.raises(lc.SchemaError, match="outside that adapter family"):
        nested.compile()


def test_declared_json_boundary_is_scoped_and_cannot_be_removed():
    class Item(lc.json.Model):
        qty: int

    class Envelope(lc.records.Model):
        items = lc.List(lc.Struct(Item)).format(lc.json.JsonFormat())

    model = Envelope.compile()
    report, output = lc.records.read_one({"items": '[{"qty": 2}]'}).normalize(model)
    assert report.valid and output == {"items": [{"qty": 2}]}

    class Extended(Envelope):
        plain: list[Item]

    with pytest.raises(lc.SchemaError, match="nested field 'plain'"):
        Extended.compile()

    def untouched():
        pytest.fail("source pulled before the format boundary was checked")
        yield {}

    reader = lc.records.read(untouched(), formats={"items": None})
    with pytest.raises(lc.InvalidOptionError, match=r"nested field 'items' uses lc\.json\.Model"):
        reader.validate(model)


@pytest.mark.parametrize("module", [lc.records, lc.json, lc.arrow])
def test_factory_metadata_matches_the_namespace(module):
    import inspect
    import pickle
    from typing import get_type_hints

    for name in ("read", "read_one") if module is lc.records else ("read",):
        factory = getattr(module, name)
        assert factory.__name__ == factory.__qualname__ == name
        assert factory.__module__ == module.__name__.replace("licanius.", "licanius_api.")
        assert pickle.loads(pickle.dumps(factory)) is factory
        assert "return" in get_type_hints(factory)
        assert inspect.signature(factory).parameters["formats"].kind is inspect.Parameter.KEYWORD_ONLY


def test_records_only_guide_examples_use_public_declarations():
    code = """
import sys
from importlib.abc import MetaPathFinder


class RecordsOnly(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] in {"licanius_arrow", "licanius_json", "pyarrow"}:
            raise AssertionError(f"unexpected optional adapter import: {fullname}")
        return None


sys.meta_path.insert(0, RecordsOnly())
import licanius as lc


class Encoded(lc.arrow.Model):
    label: lc.arrow.LargeUtf8


assert lc.records.read_one({"label": "bolt"}).validate(Encoded).valid


class Item(lc.json.Model):
    qty: int


class Order(lc.records.Model):
    items = lc.List(lc.Struct(Item)).format(lc.json.JsonFormat())


report, normalized = lc.records.read_one({"items": '[{"qty": 2}]'}).normalize(Order)
assert report.valid and normalized == {"items": [{"qty": 2}]}
"""
    subprocess.run([sys.executable, "-c", code], check=True)
