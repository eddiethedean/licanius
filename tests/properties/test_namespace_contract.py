import inspect
import json
from types import ModuleType
from typing import get_type_hints

import licanius as lc
import licanius_api as api
import pytest
from hypothesis import given
from hypothesis import strategies as st

from benchmarks.run_refactor_compatibility import _capture_reader_interfaces


_families = (lc.arrow.Model, lc.json.Model, lc.records.Model)


@given(st.permutations(_families), st.integers(0, 3))
def test_foreign_model_family_cannot_be_hidden_in_lists(families, depth):
    owner, foreign, _ = families
    mixed = type("Mixed", (owner, foreign), {"__annotations__": {"value": int}})
    with pytest.raises(lc.SchemaError, match="at most one adapter family"):
        mixed.compile()

    target = type("Foreign", (foreign,), {"__annotations__": {"value": int}})
    for _ in range(depth):
        target = list[target]
    nested = type("Nested", (owner,), {"__annotations__": {"value": target}})
    with pytest.raises(lc.SchemaError, match="outside that adapter family"):
        nested.compile()


class Item(lc.json.Model):
    number: int


class Order(lc.records.Model):
    payload = lc.List(lc.Struct(Item)).format(lc.json.JsonFormat())


@given(st.lists(st.integers(-10, 10), max_size=12), st.booleans())
def test_records_decode_a_json_model_with_the_public_format(numbers, as_bytes):
    rows = [{"number": n} for n in numbers]
    payload = json.dumps(rows)
    reader = lc.records.read_one({"payload": payload.encode() if as_bytes else payload})
    report, output = reader.normalize(Order)
    assert report.valid and output == {"payload": rows}


@given(
    st.sampled_from(("records", "json", "arrow")),
    st.sampled_from(("read", "Settings", "normalize")),
    st.integers(0, 100),
)
def test_namespace_capture_detects_signature_changes(namespace, symbol, default):
    package = ModuleType("candidate")
    vars(package).update(vars(lc))
    original = getattr(lc, namespace)
    candidate = ModuleType(original.__name__)
    vars(candidate).update(vars(original))
    setattr(package, namespace, candidate)

    def changed(*, limit=default):
        pass

    if symbol == "normalize":
        candidate.Reader = type("ChangedReader", (original.Reader,), {"normalize": changed})
    else:
        setattr(candidate, symbol, changed)
    assert _capture_reader_interfaces(package)[namespace] != _capture_reader_interfaces(lc)[namespace]


@given(
    st.sampled_from((lc, api)),
    st.sampled_from((("records", "read"), ("records", "read_one"), ("json", "read"), ("arrow", "read"))),
    st.sampled_from((lc.records.Settings, lc.json.Settings, lc.arrow.Settings)),
)
def test_factory_names_and_settings_diagnostics_use_the_namespace(package, entry, bad_settings):
    family, name = entry
    module = getattr(package, family)
    factory = getattr(module, name)
    assert factory.__name__ == name
    assert "return" in get_type_hints(factory)
    assert all(parameter.kind is inspect.Parameter.KEYWORD_ONLY
               for parameter in list(inspect.signature(factory).parameters.values())[1:])
    if bad_settings is module.Settings:
        return
    source = {"records": {} if name == "read_one" else [], "json": b"[]", "arrow": None}[family]
    reader = factory(source)
    reader.settings = bad_settings()
    with pytest.raises(lc.InvalidOptionError, match=rf"lc\.{family}\.Settings"):
        reader.validate(Order)


@given(st.integers(min_value=0, max_value=3), st.booleans())
def test_arrow_family_survives_typed_dict_annotations_and_fluent_lists(depth, use_typed_dict):
    from typing import TypedDict

    if use_typed_dict:
        annotation = TypedDict("Details", {"key": lc.arrow.LargeUtf8})
        for _ in range(depth):
            annotation = list[annotation]
        namespace = {"__annotations__": {"value": annotation}}
    else:
        item = lc.arrow.Decimal32(5, 2)
        for _ in range(depth + 1):
            item = lc.List(item)
        namespace = {"value": item}

    matching = type("Matching", (lc.arrow.Model,), namespace.copy())
    foreign = type("Foreign", (lc.records.Model,), namespace.copy())
    assert matching.compile().fields == ("value",)
    with pytest.raises(lc.SchemaError, match=r"lc\.arrow\.Model"):
        foreign.compile()


@given(st.integers(-100, 100), st.booleans())
def test_default_and_override_decode_the_same_records_model(value, as_bytes):
    class Details(lc.records.Model):
        value: int

    class WithDefault(lc.records.Model):
        data = lc.Struct(Details).format(lc.json.JsonFormat())

    class WithOverride(lc.records.Model):
        data: Details

    payload = json.dumps({"value": value})
    row = {"data": payload.encode() if as_bytes else payload}
    configured = lc.records.read_one(row, formats={"data": lc.json.JsonFormat()})
    for reader, model in ((lc.records.read_one(row), WithDefault), (configured, WithOverride)):
        report, output = reader.normalize(model)
        assert report.valid and output == {"data": {"value": value}}


@given(st.integers(24, 40), st.booleans())
def test_embedded_parser_depth_applies_to_ignored_values(depth, normalize):
    class Details(lc.records.Model, extra="ignore"):
        value: int

    class Envelope(lc.records.Model):
        data = lc.Struct(Details).format(lc.json.JsonFormat())

    row = {"data": b'{"value":2,"drop":' + b"[" * depth + b"0" + b"]" * depth + b"}"}
    reader = lc.records.read_one(row)
    operation = reader.normalize if normalize else reader.validate
    if depth >= 32:
        with pytest.raises(lc.LimitExceededError, match="max_depth"):
            operation(Envelope)
    elif normalize:
        report, output = reader.normalize(Envelope)
        assert report.valid and output == {"data": {"value": 2}}
    else:
        assert reader.validate(Envelope).valid


@given(st.sampled_from((lc.records, lc.json, lc.arrow)), st.integers(0, 100))
def test_settings_identity_does_not_require_class_hashing(namespace, size):
    from dataclasses import replace

    class Unhashable(type):
        __hash__ = None

    class Custom(namespace.Settings, metaclass=Unhashable):
        limit: int

    settings = Custom(limit=size)
    assert replace(settings, limit=size + 1).limit == size + 1
    assert settings.limit == size
    assert repr(namespace.Settings()).startswith("Settings(")
