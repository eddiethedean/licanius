"""Runtime counterparts to the installed-wheel typing fixtures."""

import inspect
import runpy
from contextlib import nullcontext
from dataclasses import replace
from typing import Literal, NotRequired, TypedDict, get_origin, get_overloads, get_type_hints

import licanius as lc
import licanius.arrow as arrow
import licanius.json as json_reader
import pytest

from scripts.check_python_typing import doc_examples


_DOC_EXAMPLES = doc_examples()


class Entry(lc.ValidationModel):
    x: int


def test_reader_kind_narrows_to_its_output_shape():
    def first(reader: lc.records.SingleReader | lc.records.Reader) -> object:
        _, output = reader.normalize(Entry)
        assert output is not None
        if isinstance(reader, lc.records.Reader):
            return output[0]["x"]
        return output["x"]

    assert first(lc.records.read_one({"x": 3})) == 3
    assert first(lc.records.read([{"x": 5}])) == 5


def test_struct_rejects_scalar_mapping_and_optional_typed_dicts():
    class Value(TypedDict):
        x: int

    class Partial(TypedDict):
        x: NotRequired[int]

    class Valid(lc.ValidationModel):
        value = lc.Struct(Value)

    assert lc.records.read_one({"value": {"x": 3}}).validate(Valid).valid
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
        (lc.String().where(arrow.Dictionary(lc.Int8)), "requires flat Arrow storage"),
        (lc.Binary().where(arrow.RunEndEncoded(lc.Int16)), "requires flat Arrow storage"),
    ):
        class Invalid(arrow.Model):
            x = declaration

        with pytest.raises(lc.SchemaError, match=message):
            Invalid.compile()


def test_settings_read_canonical_formats_and_text_sources():
    decoder = json_reader.JsonFormat()
    settings = lc.arrow.Settings(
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


@pytest.mark.parametrize("reader_type", [lc.records.SingleReader, lc.records.Reader, lc.json.Reader, lc.arrow.Reader])
@pytest.mark.parametrize("implements_hook", [False, True])
def test_reader_requires_a_source_hook(reader_type, implements_hook):
    source = object()
    methods = {"open_source": lambda self: nullcontext(source)} if implements_hook else {}
    reader = type("CustomReader", (reader_type,), methods)
    assert inspect.isabstract(reader) is not implements_hook
    if implements_hook:
        with reader().open_source() as opened:
            assert opened is source
    else:
        with pytest.raises(TypeError, match="abstract.*open_source"):
            reader()


def test_custom_records_reader_validates_its_source():
    class Cursor(lc.records.Reader):
        def open_source(self):
            return nullcontext([{"x": 1}])

    assert Cursor().validate(Entry).valid


def test_public_reader_and_model_type_hints_resolve():
    from licanius_api._readers import OutputT
    from licanius_api._types import _Extend, _FieldRule

    common = {"model": type[lc.ValidationModel] | lc.CompiledSchema, "coerce": bool,
              "options": lc.ValidationOptions | None}
    operation = lc.ValidationOperation | Literal["validate", "normalize", "check_schema"]
    for reader in (lc.records.Reader, lc.records.SingleReader):
        assert get_type_hints(reader.validate) == {**common, "return": lc.ValidationReport}
        assert get_type_hints(reader.normalize) == {
            **common, "names": Literal["python", "alias"], "max_output_bytes": int,
            "return": tuple[lc.ValidationReport, OutputT | None],
        }
    assert get_type_hints(lc.json.Reader.check_support) == {
        **common, "operation": operation, "return": lc.SupportResult,
    }
    assert get_type_hints(lc.arrow.Reader.estimate_workspace) == {
        **common, "operation": operation, "return": lc.WorkspaceEstimate | lc.UnsupportedReason,
    }
    assert get_type_hints(lc.arrow.Reader.check_schema) == {
        **common, "schema": object, "return": lc.ValidationReport,
    }
    for model in (lc.ValidationModel, Entry):
        assert get_type_hints(model.compile) == {
            "predicates": tuple[lc.RowPredicate | lc.ItemPredicate, ...],
            "dataset_rules": tuple[lc.Monotonic | lc.SequenceStep | lc.GroupCount | lc.GroupSum, ...],
            "return": lc.CompiledSchema,
        }
    extension = {"rules": _FieldRule, "from_": type[lc.ValidationModel] | None, "return": _Extend}
    assert get_type_hints(lc.extend) == extension
    assert [get_type_hints(overload) for overload in get_overloads(lc.extend)] == [
        {"first": _FieldRule, **extension}, {"from_": type[lc.ValidationModel], "return": _Extend},
    ]


def test_multiple_inheritance_requires_one_records_reader_family():
    class Single(lc.records.SingleReader):
        def open_source(self):
            return nullcontext({"x": 17})

    class Batch(lc.records.Reader):
        def open_source(self):
            return nullcontext([{"x": 19}])

    class Child(Single):
        pass

    for bases in ((Child, Batch), (Batch, Child)):
        with pytest.raises(TypeError, match="cannot inherit from both lc.records.SingleReader and lc.records.Reader"):
            type("Mixed", bases, {})

    class Right(Single):
        pass

    class Diamond(Child, Right):
        pass

    assert Diamond().normalize(Entry)[1] == {"x": 17}
    assert Batch().normalize(Entry)[1] == [{"x": 19}]


def test_tuple_only_decoder_mapping_works_through_settings_and_factory():
    decoder = json_reader.JsonFormat()
    formats = {("outer", "inner"): decoder}

    class Inner(lc.ValidationModel):
        inner: Entry

    class Envelope(lc.ValidationModel):
        outer: Inner

    source = {"outer": {"inner": '{"x": 17}'}}
    expected = {"outer": {"inner": {"x": 17}}}
    assert lc.records.read_one(source, formats=formats).normalize(Envelope)[1] == expected
    settings = replace(lc.records.Settings(), formats=formats)
    assert settings.formats == formats
    assert lc.json.read(b"[]", formats=formats).settings.formats == formats


def test_public_component_snapshot_and_report_errors_resolve_type_hints():
    assert get_type_hints(lc.Component)["rule"] == get_type_hints(lc.Component.__init__)["rule"]
    assert get_origin(get_type_hints(lc.CompiledSchema)["_fields"]) is tuple
    for error in (lc.ValidationError, lc.SchemaMismatchError, lc.UnsupportedOperationError):
        assert get_type_hints(error.__init__)["report"] is lc.ValidationReport


def test_backported_typed_dict_declarations_apply_required_keys_and_nested_rules():
    extension = pytest.importorskip("typing_extensions")

    class Item(extension.TypedDict):
        x: extension.Required[int]

    class OptionalItem(extension.TypedDict):
        x: extension.NotRequired[int]

    class Envelope(lc.ValidationModel):
        direct: Item
        nested: lc.Field = lc.List(lc.Struct(Item))

    row = {"direct": {"x": 1}, "nested": [{"x": 2}]}
    assert lc.records.read_one(row).normalize(Envelope)[1] == row
    issue, = lc.records.read_one({**row, "nested": [{}]}).validate(Envelope).errors
    assert (issue.path, issue.code) == (("nested", 0, "x"), lc.DiagnosticCode.MISSING_FIELD)

    class Invalid(lc.ValidationModel):
        nested = lc.Struct(OptionalItem)

    with pytest.raises(lc.SchemaError, match="must all be required"):
        Invalid.compile()


@pytest.mark.parametrize(("name", "source"), _DOC_EXAMPLES, ids=[name for name, _ in _DOC_EXAMPLES])
def test_typechecked_documentation_examples_run(tmp_path, name, source):
    example = tmp_path / name
    example.write_text(source, encoding="utf-8")
    runpy.run_path(str(example))
