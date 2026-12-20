import pickle
from contextlib import nullcontext
from typing import Annotated, TypedDict

import licanius as lc
import pytest


def test_adapter_declarations_inside_typed_dicts_and_fluent_lists():
    class ArrowFields(TypedDict):
        label: lc.arrow.LargeUtf8

    class Foreign(lc.records.Model):
        child: ArrowFields

    class Arrow(lc.arrow.Model):
        child: ArrowFields

    assert lc.records.read_one({"child": {"label": "bolt"}}).validate(Arrow).valid
    with pytest.raises(lc.SchemaError, match="derive the model from lc.arrow.Model"):
        Foreign.compile()

    for annotation in (
        lc.List(lc.List(lc.arrow.Decimal32(5, 2))),
        lc.List(lc.arrow.Decimal128(5, 2)),
    ):
        model = type("Foreign", (lc.records.Model,), {"values": annotation})
        with pytest.raises(lc.SchemaError, match="derive the model from lc.arrow.Model"):
            model.compile()


def test_list_item_decoder_must_be_on_containing_field():
    class Child(lc.ValidationModel):
        value: int

    class Invalid(lc.records.Model):
        items = lc.List(lc.Struct(Child).format(lc.json.JsonFormat()))

    with pytest.raises(lc.SchemaError, match="containing list field"):
        Invalid.compile()


def test_json_decoder_default_override_and_clear_agree_for_records_model():
    class Child(lc.records.Model):
        value: int

    class Default(lc.records.Model):
        data = lc.Struct(Child).format(lc.json.JsonFormat())

    class Override(lc.records.Model):
        data: Child

    data = {"value": 7}
    encoded = {"data": '{"value":7}'}
    report, default = lc.records.read_one(encoded).normalize(Default.compile())
    assert report.valid and default == {"data": data}
    report, explicit = lc.records.read_one(encoded, formats={"data": lc.json.JsonFormat()}).normalize(Override)
    assert report.valid and explicit == default
    report, cleared = lc.records.read_one(default, formats={"data": None}).normalize(Default)
    assert report.valid and cleared == default


class EmbeddedItem(lc.records.Model, extra="ignore"):
    value: int


class Embedded(lc.records.Model):
    payload = lc.Struct(EmbeddedItem).format(lc.json.JsonFormat())


@pytest.mark.parametrize(
    ("discarded", "limit_name", "limit"),
    [
        (b"[" * 32 + b"0" + b"]" * 32, "max_depth", 32),
        (b'"' + b"x" * 262143 + b'"', "max_string_token_bytes", 262144),
        (b"1" * 1025, "max_number_token_bytes", 1024),
        (b"[" + b"0," * 524288 + b"0]", "max_record_bytes", 1048576),
        (b"{" + b",".join(f'"k{i}":0'.encode() for i in range(4096)) + b"}", "max_record_members", 4096),
    ],
    # Name cases by limit: payload-derived ids overflow PYTEST_CURRENT_TEST on Windows.
    ids=["max_depth", "max_string_token_bytes", "max_number_token_bytes", "max_record_bytes", "max_record_members"],
)
@pytest.mark.parametrize("operation", ["validate", "normalize"])
def test_embedded_limits_cover_ignored_content(discarded, limit_name, limit, operation):
    row = {"payload": b'{"value":1,"discarded":' + discarded + b"}"}
    with pytest.raises(lc.LimitExceededError) as caught:
        getattr(lc.records.read_one(row), operation)(Embedded)
    assert (caught.value.limit_name, caught.value.limit) == (limit_name, limit)


def test_embedded_workspace_is_checked_and_reported_separately_from_output():
    row = {"payload": b'{"value":1,"discarded":[0,0,0]}'}
    reader = lc.records.read_one(row)
    planned = reader.estimate_workspace(Embedded, operation="normalize")
    report, output = reader.normalize(Embedded)
    required = report.workspace.managed_bytes
    assert report.valid and output == {"payload": {"value": 1}}
    assert "embedded_json_parser" in dict(planned.categories)
    assert "embedded_json" in dict(report.workspace.categories)
    assert required > planned.required_bytes
    report, output = reader.normalize(Embedded, options=lc.ValidationOptions(max_workspace_bytes=required))
    assert report.valid and output == {"payload": {"value": 1}}
    with pytest.raises(lc.MemoryBudgetError) as caught:
        reader.normalize(Embedded, options=lc.ValidationOptions(max_workspace_bytes=required - 1))
    assert caught.value.required_bytes == required


def test_arrow_replay_uses_producer_type_identity():
    pa = pytest.importorskip("pyarrow")

    class Table:
        __module__ = "pyarrow_ext"

        def __init__(self):
            self.calls = 0

        def __arrow_c_stream__(self, requested_schema=None):
            self.calls += 1
            return pa.table({"value": [self.calls]}).__arrow_c_stream__(requested_schema)

    class Entry(lc.ValidationModel):
        value: int

    source = Table()
    reader = lc.arrow.read(source)
    assert not reader.reusable and not reader.reopenable
    assert reader.validate(Entry).valid
    with pytest.raises(lc.ReaderExhaustedError):
        reader.validate(Entry)
    assert source.calls == 1
    assert lc.arrow.read(pa.table({"value": [1]})).reusable


def test_unhashable_settings_class_can_construct_and_bind():
    class Unhashable(type):
        __hash__ = None

    class Custom(lc.records.Settings, metaclass=Unhashable):
        size: int = 2

    class Reader(lc.records.Reader[Custom]):
        settings = Custom()

        def open_source(self):
            return nullcontext([{"value": self.settings.size}])

    class Entry(lc.ValidationModel):
        value: int

    assert Reader().normalize(Entry)[1] == [{"value": 2}]


@pytest.mark.parametrize("namespace", (lc.records, lc.json, lc.arrow))
def test_settings_runtime_identity_and_constructor_diagnostics(namespace):
    settings = namespace.Settings()
    assert repr(settings).startswith("Settings(")
    assert pickle.loads(pickle.dumps(type(settings))) is type(settings)
    assert pickle.loads(pickle.dumps(settings)) == settings
    with pytest.raises(TypeError, match=r"Settings\.__init__"):
        namespace.Settings(wrong=True)


def test_strict_json_has_value_diagnostics_for_binary_and_exact_leaves():
    from datetime import date

    class Entry(lc.ValidationModel):
        binary: bytes | None
        day: date | None
        coded: Annotated[bytes | None, lc.Alias("payload")]

    good = lc.json.read(b'[{"binary":null,"day":null,"payload":null}]')
    assert good.check_support(Entry, operation="normalize").supported
    assert good.normalize(Entry)[1] == [{"binary": None, "day": None, "coded": None}]
    bad = lc.json.read(b'[{"binary":"AA==","day":"2026-12-20","payload":null}]')
    report, normalized = bad.normalize(Entry)
    assert normalized is None
    assert [(issue.path, issue.code) for issue in report.errors] == [
        (("binary",), "type_mismatch"), (("day",), "type_mismatch"),
    ]


def test_embedded_parser_discards_duplicate_key_state_and_partial_findings():
    rows = [
        {"payload": b'{"value":0,"drop":{"x":1,"x":2}}'},
        {"payload": b'{"value":3,"drop":{"x":1}}'},
        {"payload": b'{"value":"wrong","drop":{"x":1}}'},
    ]
    reader = lc.records.read(iter(rows))
    report, output = reader.normalize(Embedded, options=lc.ValidationOptions(max_errors=2))
    assert report.rows_examined == 3 and report.error_count == 2
    assert [(issue.row, issue.path, issue.code) for issue in report.errors] == [
        (0, ("payload",), "invalid_json"),
        (2, ("payload", "value"), "type_mismatch"),
    ]
    assert output is None
