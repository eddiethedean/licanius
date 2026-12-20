"""Runtime counterparts to the installed-wheel typing fixtures."""

import runpy
from contextlib import nullcontext
from dataclasses import replace
from typing import NotRequired, TypedDict, get_overloads, get_type_hints

import licanius as lc
import licanius_arrow as arrow
import licanius_json as json_reader
import pytest

from scripts.check_python_typing import doc_examples


_DOC_EXAMPLES = doc_examples()


class Entry(lc.ValidationModel):
    x: int


def test_reader_kind_narrows_to_its_output_shape():
    def first(reader: lc.RecordReader | lc.RecordsReader) -> object:
        _, output = reader.normalize(Entry)
        assert output is not None
        if isinstance(reader, lc.RecordsReader):
            return output[0]["x"]
        return output["x"]

    assert first(lc.record({"x": 3})) == 3
    assert first(lc.records([{"x": 5}])) == 5


def test_struct_rejects_scalar_mapping_and_optional_typed_dicts():
    class Value(TypedDict):
        x: int

    class Partial(TypedDict):
        x: NotRequired[int]

    class Valid(lc.ValidationModel):
        value = lc.Struct(Value)

    assert lc.record({"value": {"x": 3}}).validate(Valid).valid
    for target in (int, dict, Partial):
        class Invalid(lc.ValidationModel):
            value = lc.Struct(target)

        with pytest.raises(lc.SchemaError):
            Invalid.compile()


def test_storage_constraints_check_width_and_field_domain():
    class Good(arrow.Model):
        indices = lc.Int64().where(arrow.Dictionary(lc.UInt8))
        runs = lc.Bool().where(arrow.RunEndEncoded(lc.Int16))

    assert Good.compile().fields == ("indices", "runs")
    for declaration, message in (
        (lc.Int64().where(arrow.Dictionary(lc.Float32)), "requires one of"),
        (lc.Int64().where(arrow.RunEndEncoded(lc.UInt16)), "requires one of"),
        (lc.String().where(arrow.Dictionary(lc.Int8)), "variable-width"),
        (lc.Binary().where(arrow.RunEndEncoded(lc.Int16)), "variable-width"),
    ):
        class Invalid(arrow.Model):
            x = declaration

        with pytest.raises(lc.SchemaError, match=message):
            Invalid.compile()


def test_settings_read_canonical_formats_and_text_sources():
    decoder = json_reader.JsonFormat()
    settings = lc.ArrowSettings(
        formats={"a": decoder, ("b", "c"): None}, text_sources={"a": arrow.LargeUtf8()},
    )
    assert dict(settings.formats) == {("a",): decoder, ("b", "c"): None}
    assert settings.text_sources["a"] is arrow.LargeUtf8
    assert replace(settings) == settings
    with pytest.raises(KeyError):
        settings.formats["a"]


def test_container_descriptors_expose_read_only_properties():
    items = lc.List(int)
    nested = lc.Struct(Entry)
    assert items.nullable().item is int
    assert nested.nullable().model is Entry
    with pytest.raises(AttributeError):
        items.item = str
    with pytest.raises(AttributeError):
        nested.model = lc.ValidationModel


@pytest.mark.parametrize("reader_type", [lc.RecordReader, lc.RecordsReader, lc.JsonReader, lc.ArrowReader])
def test_reader_requires_a_source_hook(reader_type):
    class Incomplete(reader_type):
        pass

    with pytest.raises(TypeError, match="abstract.*open_source"):
        Incomplete()

    class Cursor(lc.RecordsReader):
        def open_source(self):
            return nullcontext([{"x": 1}])

    assert Cursor().validate(Entry).valid


def test_public_reader_and_model_type_hints_resolve():
    for method in (
        lc.RecordsReader.validate, lc.RecordReader.normalize, lc.JsonReader.check_support,
        lc.ArrowReader.estimate_workspace, lc.ArrowReader.check_schema,
    ):
        assert get_type_hints(method)["model"] == type[lc.ValidationModel] | lc.CompiledSchema
    hints = get_type_hints(Entry.compile)
    assert hints["return"] is lc.CompiledSchema
    assert hints["predicates"] == tuple[lc.RowPredicate | lc.ItemPredicate, ...]
    assert get_type_hints(lc.extend)["from_"] == type[lc.ValidationModel] | None
    assert all("from_" in get_type_hints(overload) for overload in get_overloads(lc.extend))


@pytest.mark.parametrize(("name", "source"), _DOC_EXAMPLES, ids=[name for name, _ in _DOC_EXAMPLES])
def test_typechecked_documentation_examples_run(tmp_path, name, source):
    example = tmp_path / name
    example.write_text(source, encoding="utf-8")
    runpy.run_path(str(example))
