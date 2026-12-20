"""Properties for the runtime promises of the public type signatures."""

import inspect
from contextlib import nullcontext
from dataclasses import replace
from typing import get_args, get_origin, get_type_hints

import licanius as lc
import licanius.arrow as arrow
import licanius.json as json_reader
import pytest
from hypothesis import given
from hypothesis import strategies as st

from scripts.check_python_typing import doc_examples


_ORDER_EXAMPLE = next(code for _, code in doc_examples() if "class BulkOrder(" in code)


class Entry(lc.ValidationModel):
    x: int


@given(st.lists(st.integers(-100, 100), min_size=1, max_size=8))
def test_reader_narrowing_matches_normalized_shape(values):
    rows = [{"x": value} for value in values]
    for reader, expected in ((lc.records.read_one(rows[0]), rows[0]), (lc.records.read(rows), rows)):
        report, output = reader.normalize(Entry)
        assert report.valid and output == expected
        assert isinstance(reader, lc.records.Reader) == isinstance(output, list)
        assert isinstance(reader, lc.records.SingleReader) == isinstance(output, dict)


@given(st.sampled_from((int, float, bool, str, bytes, dict, list, tuple, object)), st.booleans())
def test_struct_cannot_be_lowered_as_a_non_struct(target, wrapped):
    declaration = lc.Struct(target)
    if wrapped:
        declaration = lc.List(declaration)

    class Envelope(lc.ValidationModel):
        entry = declaration

    with pytest.raises(lc.SchemaError, match="Struct requires"):
        Envelope.compile()


@given(
    st.sampled_from((lc.Int8, lc.Int16, lc.Int32, lc.Int64, lc.UInt8, lc.UInt16, lc.UInt32, lc.UInt64, lc.Bool)),
    st.sampled_from((arrow.Dictionary, arrow.RunEndEncoded)),
    st.sampled_from((lc.Int64, lc.Bool, lc.String, lc.Binary)),
)
def test_arrow_storage_matches_supported_widths_and_scalar_domains(width, storage, base):
    class Encoded(arrow.Model):
        value = base().where(storage(width))

    width_valid = (
        width is not lc.Bool if storage is arrow.Dictionary
        else width in (lc.Int16, lc.Int32, lc.Int64)
    )
    if width_valid and base in (lc.Int64, lc.Bool):
        assert Encoded.compile().fields == ("value",)
    else:
        with pytest.raises(lc.SchemaError):
            Encoded.compile()


_path_segment = st.text(alphabet="abc", min_size=1, max_size=6)


@given(st.lists(_path_segment, min_size=1, max_size=5, unique=True))
def test_settings_snapshots_use_canonical_keys_after_replace(names):
    decoder = json_reader.JsonFormat()
    paths = {name if i % 2 == 0 else ("outer", name): decoder for i, name in enumerate(names)}
    settings = lc.records.Settings(formats=paths)
    paths.clear()
    expected = {(name,) if i % 2 == 0 else ("outer", name): decoder for i, name in enumerate(names)}
    assert settings.formats == expected
    assert replace(settings, formats=settings.formats).formats == expected


@given(st.sampled_from((int, str, bool, bytes)), st.text(alphabet="abc", min_size=1))
def test_declaration_properties_are_stable_through_failed_writes(item, alias):
    for field, attribute, initial in ((lc.List(item), "item", item), (lc.Struct(Entry), "model", Entry)):
        decorated = field.alias(alias).nullable()
        with pytest.raises(AttributeError):
            setattr(decorated, attribute, float)
        with pytest.raises(AttributeError):
            delattr(decorated, attribute)
        assert getattr(field, attribute) is initial
        assert getattr(decorated, attribute) is initial


@given(st.sampled_from((lc.records.Reader, lc.records.SingleReader, lc.json.Reader, lc.arrow.Reader)), st.booleans())
def test_reader_abstractness_tracks_source_implementation(base, implements_hook):
    methods = {"open_source": lambda self: nullcontext("source")} if implements_hook else {}
    child = type("CustomReader", (base,), methods)
    assert inspect.isabstract(child) is not implements_hook
    if implements_hook:
        with child().open_source() as source:
            assert source == "source"
    else:
        with pytest.raises(TypeError, match="open_source"):
            child()


@given(st.sampled_from((
    lc.records.SingleReader.validate, lc.records.Reader.normalize, lc.json.Reader.check_support,
    lc.arrow.Reader.estimate_workspace, lc.arrow.Reader.check_schema, lc.ValidationModel.compile, lc.extend,
)))
def test_public_signatures_resolve_all_annotated_parameters(function):
    signature = inspect.signature(function)
    hints = get_type_hints(function)
    annotated_names = {p.name for p in signature.parameters.values() if p.annotation is not p.empty}
    assert set(hints) == annotated_names | {"return"}


@given(
    st.sampled_from(("orderId", "order-id")),
    st.sampled_from(("Note", "note")),
    st.integers(-3, 15),
)
def test_documented_projection_and_normalization(spelling, note, quantity):
    namespace = {"__name__": __name__}
    exec(compile(_ORDER_EXAMPLE, "<documented Order>", "exec", dont_inherit=True), namespace)
    row = {spelling: 1, "quantity": quantity, note: "message"}
    report, output = lc.records.read_one(row).normalize(namespace["BulkOrder"], names="alias")
    if quantity < 10:
        assert output is None and report.errors[0].code == "lower_bound"
    else:
        assert report.valid and output == {"orderId": 1, "quantity": quantity}


@given(st.booleans(), st.integers(0, 4), st.integers(0, 4))
def test_records_reader_families_cannot_be_mixed_at_any_inheritance_depth(reverse, single_depth, batch_depth):
    single, batch = lc.records.SingleReader, lc.records.Reader
    for depth in range(single_depth):
        single = type(f"Single{depth}", (single,), {})
    for depth in range(batch_depth):
        batch = type(f"Batch{depth}", (batch,), {})
    bases = (batch, single) if reverse else (single, batch)
    with pytest.raises(TypeError, match="cannot inherit from both"):
        type("MixedReader", bases, {})


@given(
    st.sampled_from((lc.records.SingleReader, lc.records.Reader)),
    st.lists(st.sampled_from((dict[str, object], list[dict[str, object]], str)), min_size=1, max_size=4),
)
def test_record_reader_specializations_accept_only_the_settings_parameter(reader, extra_arguments):
    declared = reader[lc.records.Settings]
    assert get_origin(declared) is reader
    assert get_args(declared) == (lc.records.Settings,)
    with pytest.raises(TypeError, match="Too many arguments"):
        reader[(lc.records.Settings, *extra_arguments)]


@given(st.lists(st.tuples(_path_segment, _path_segment), min_size=1, max_size=8, unique=True))
def test_tuple_only_format_paths_round_trip_through_configuration(paths):
    decoder = json_reader.JsonFormat()
    formats = dict.fromkeys(paths, decoder)
    for settings in (lc.records.Settings(), lc.json.Settings(), lc.arrow.Settings()):
        assert replace(settings, formats=formats).formats == formats
    assert lc.records.read([], formats=formats).settings.formats == formats
    assert lc.json.read(b"[]", formats=formats).settings.formats == formats


@given(
    st.sampled_from((lc.ValidationError, lc.SchemaMismatchError, lc.UnsupportedOperationError)),
    st.integers(),
)
def test_resolved_report_parameter_describes_the_report_carried_by_each_error(exception, value):
    report = lc.records.read_one({"x": value}).validate(Entry)
    assert isinstance(report, get_type_hints(exception.__init__)["report"])
    assert exception(report).report is report


@given(_path_segment, st.integers(-100, 100), st.booleans(), st.booleans())
def test_backported_typed_dicts_enforce_required_fields(key, value, use_struct, optional):
    extension = pytest.importorskip("typing_extensions")
    member = extension.NotRequired[int] if optional else extension.Required[int]
    shape = extension.TypedDict("Payload", {key: member}, total=False)
    namespace = {"payload": lc.Struct(shape)} if use_struct else {"__annotations__": {"payload": shape}}
    schema = type("BackportEnvelope", (lc.ValidationModel,), namespace)
    if optional:
        with pytest.raises(lc.SchemaError, match="must all be required"):
            schema.compile()
    else:
        row = {"payload": {key: value}}
        assert lc.records.read_one(row).normalize(schema)[1] == row
        issue, = lc.records.read_one({"payload": {}}).validate(schema).errors
        assert (issue.path, issue.code) == (("payload", key), lc.DiagnosticCode.MISSING_FIELD)
