from __future__ import annotations


import json
import licanius as lc
import math
import signal
import subprocess
import sys
from typing import Annotated

import pytest

from licanius import (
    Alias,
    Float32,
    Int8,
    JsonDocumentError,
    LimitExceededError,
    MaxLength,
    MemoryBudgetError,
    MinLength,
    NotBlank,
    OneOf,
    PositiveFloat,
    PositiveInt,
    UInt64,
    ValidationModel,
)
from test_phase_07_rows import Order

def test_nested_json_matches_python_paths_and_normalizes_exact_values():
    schema = Order.compile()
    payload = (
        b'[{"id":9007199254740993,"shipping_address":{"street":"1 Main",'
        b'"city":"Albany","postalCode":"12207"},"billing_address":null,'
        b'"products":[{"name":"bolt","price":1.5,"quantity":1},'
        b'{"name":"nut","price":2.5,"quantity":2}],"tags":[],'
        b'"quantities":[[],[0,2]]}]'
    )
    report = lc.json.read(payload).validate(schema)
    assert report.valid
    assert report.rows_examined == 1

    bad = payload.replace(b'"quantity":2', b'"quantity":0')
    report = lc.json.read(bad).validate(schema, options=lc.ValidationOptions(max_errors=0))
    assert report.error_count == 1
    assert report.errors == ()
    report = lc.json.read(bad).validate(schema, options=lc.ValidationOptions(max_errors=1))
    assert [(item.code, item.path) for item in report.errors] == [
        ("lower_bound", ("products", 1, "quantity")),
    ]
    report, normalized = lc.json.read(bad).normalize(schema, coerce=True, names='alias')
    assert not report.valid
    assert normalized is None

    report, normalized = lc.json.read(payload).normalize(schema, coerce=True, names='alias')
    assert report.valid
    assert normalized[0]["id"] == 9007199254740993
    assert normalized[0]["shipping_address"]["postalCode"] == "12207"
    assert normalized[0]["quantities"] == [[], [0, 2]]

    coercible = payload.replace(b'"quantity":2', b'"quantity":"2"')
    strict = lc.json.read(coercible).validate(schema)
    assert [(issue.code, issue.path) for issue in strict.errors] == [
        ("type_mismatch", ("products", 1, "quantity")),
    ]
    converted, normalized = lc.json.read(coercible).normalize(schema, coerce=True, names='alias')
    assert converted.valid
    assert normalized[0]["products"][1]["quantity"] == 2


@pytest.mark.parametrize("large_string_cache", (False, True))
def test_nested_normalization_reuses_values_without_changing_text_or_float_bits(large_string_cache):
    class TextAndFloat(ValidationModel):
        names: list[str]
        prices: list[float]

    schema = TextAndFloat.compile()
    for names, prices in (
        (["é" * 16, "é" * 15 + "a", "same"] * 60, [0.0, 0.0, -0.0, -0.0] * 60),
        ([f"name-{i}" for i in range(120)], [i + 0.5 for i in range(120)]),
    ):
        row = {"names": names, "prices": prices}
        for escaped in (False, True):
            payload = json.dumps([row], ensure_ascii=escaped).encode()
            report, output = lc.json.read(payload, large_string_cache=large_string_cache).normalize(
                schema, coerce=True, names="alias"
            )
            assert report.valid and output == [row]
            observed = output[0]["prices"]
            assert isinstance(observed, list)
            assert [value.hex() for value in observed] == [value.hex() for value in prices]


def test_nested_short_decimals_preserve_exact_float_bits_and_fallback():
    class Record(ValidationModel):
        values: list[float]

    tokens = (
        b"0.0", b"-0.0", b"0.1", b"-1.2345", b"99999999.9999", b"100000000.0",
        b"0.00001", b"1.5e+2", b"-0.0e0",
    )
    payload = b'[{"values":[' + b", ".join(tokens) + b"]}]"
    schema = Record.compile()
    assert lc.json.read(payload).validate(schema).valid
    report, output = lc.json.read(payload).normalize(schema, coerce=True, names='alias')
    assert report.valid and output is not None
    values = output[0]["values"]
    assert isinstance(values, list)
    assert [value.hex() for value in values] == [float(token).hex() for token in tokens]


@pytest.mark.parametrize("separator", [b"", b" "])
def test_final_array_integers_keep_signed_and_unsigned_bounds(separator):
    class Record(ValidationModel):
        signed: list[Int8]
        unsigned: list[UInt64]

    schema = Record.compile()
    payload = (
        b'[{"signed":[127],"unsigned":[9999999999999999999]},'
        b'{"signed":[128],"unsigned":[18446744073709551616]}]'
    )
    report = lc.json.read(payload.replace(b"]", separator + b"]")).validate(schema)
    assert report.error_count == 2
    assert [(e.row, e.path, e.code) for e in report.errors] == [
        (1, ("signed", 0), "out_of_range"),
        (1, ("unsigned", 0), "out_of_range"),
    ]


def test_nested_signed_digits_keep_range_rules_and_fallback():
    class Record(ValidationModel):
        small: list[Int8]
        positive: list[PositiveInt]

    schema = Record.compile()
    valid, output = lc.json.read(b'[{"small":[-9,-0,1,9,10,-128,127],"positive":[1,2e0]}]').normalize(
        schema, coerce=True, names="alias"
    )
    assert valid.valid
    assert output == [{"small": [-9, 0, 1, 9, 10, -128, 127], "positive": [1, 2]}]
    strict = lc.json.read(b'[{"small":[-9,128],"positive":[0,1.0]}]').validate(schema)
    assert [(issue.code, issue.path) for issue in strict.errors] == [
        ("out_of_range", ("small", 1)),
        ("lower_bound", ("positive", 0)),
        ("type_mismatch", ("positive", 1)),
    ]
    prefix = b'[{"small":[-9,0'
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(prefix + b'1],"positive":[]}]').validate(schema, options=lc.ValidationOptions(max_errors=0))
    assert (error.value.code, error.value.byte_offset) == ("invalid_json", len(prefix))


def test_nested_text_cache_compares_colliding_strings_after_warmup():
    class Record(ValidationModel):
        names: list[str]

    names = ["same"] * 120 + [f"head-{i:04d}-é-tail" for i in range(110)] + ["head-0000-é-tail"]
    payload = json.dumps([{"names": names}], ensure_ascii=True).encode()
    schema = Record.compile()
    estimate = lc.json.read(b"[]").estimate_workspace(
        schema, operation="normalize", coerce=True, options=lc.ValidationOptions(max_errors=0)
    )
    report, output = lc.json.read(payload).normalize(
        schema,
        coerce=True,
        names="alias",
        options=lc.ValidationOptions(max_errors=0, max_workspace_bytes=estimate.required_bytes),
    )
    assert report.valid and report.workspace.managed_bytes == estimate.required_bytes
    assert output == [{"names": names}]


def test_nested_short_decimals_keep_rules_and_scalar_kinds():
    class Item(ValidationModel):
        price: PositiveFloat
        narrow: Float32
        real: float

    class Record(ValidationModel):
        item: Item

    schema = Record.compile()
    payload = b'[{"item":{"price":-0.1,"narrow":0.1,"real":1}}]'
    strict = lc.json.read(payload).validate(schema)
    assert [(issue.code, issue.path) for issue in strict.errors] == [
        ("lower_bound", ("item", "price")),
        ("precision_loss", ("item", "narrow")),
        ("type_mismatch", ("item", "real")),
    ]
    report, output = lc.json.read(payload).normalize(schema, coerce=True, names='alias')
    assert output is None
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("lower_bound", ("item", "price")),
        ("precision_loss", ("item", "narrow")),
    ]


@pytest.mark.parametrize("cap", [0, 1, 3])
def test_ordered_numeric_fields_preserve_diagnostics_and_atomic_output(cap):
    class Item(ValidationModel):
        price: PositiveFloat
        quantity: PositiveInt

    class Batch(ValidationModel):
        items: list[Item]

    schema = Batch.compile()
    valid = (
        b'[{"items":[{"price":1.5,"quantity":1},{"price":1.5,"quantity":1},'
        b'{"price":1.50,"quantity":10},{"quantity":2,"price":1.5}]}]'
    )
    report, rows = lc.json.read(valid).normalize(
        schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=cap)
    )
    assert report.valid
    assert rows == json.loads(valid)
    assert rows is not None
    for item in rows[0]["items"]:
        assert list(item) == ["price", "quantity"]
        assert type(item["price"]) is float
        assert type(item["quantity"]) is int

    bad = valid.replace(b'"price":1.50,"quantity":10', b'"price":-1.5,"quantity":0')
    assert lc.json.read(bad).validate(schema, options=lc.ValidationOptions(max_errors=cap)).error_count == 2
    report, rows = lc.json.read(bad).normalize(
        schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=cap)
    )
    assert rows is None
    assert report.error_count == 2
    assert report.truncated == (cap < 2)
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("lower_bound", ("items", 2, "price")),
        ("lower_bound", ("items", 2, "quantity")),
    ][:cap]

    prefix = bad[:-3] + b',{"price":1.5'
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(prefix + b'e,"quantity":1}]}]').normalize(
            schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=cap)
        )
    assert (error.value.code, error.value.byte_offset) == ("invalid_json", len(prefix) + 1)

    duplicate = br'"pr\u0069ce"'
    start = bad[:-3] + b',{"price":1.5,"quantity":1,'
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(start + duplicate + b":1.0}]}]").normalize(
            schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=cap)
        )
    assert (error.value.code, error.value.byte_offset) == ("duplicate_key", len(start))


@pytest.mark.parametrize("token,offset", [(b"01.2", 1), (b"1.", 2), (b"1.2e", 4), (b"1.2x", 3)])
def test_nested_malformed_short_decimals_keep_document_error_offsets(token, offset):
    class Record(ValidationModel):
        values: list[PositiveFloat]

    schema = Record.compile()
    prefix = b'[{"values":[0.0,'
    payload = prefix + token + b"]}]"
    for validate in (
        (
            lambda payload, max_errors: lc.json.read(payload).validate(
                schema, options=lc.ValidationOptions(max_errors=max_errors)
            )
        ),
        (
            lambda payload, max_errors: lc.json.read(payload).normalize(
                schema, options=lc.ValidationOptions(max_errors=max_errors), coerce=True
            )
        ),
    ):
        with pytest.raises(JsonDocumentError) as error:
            validate(payload, max_errors=0)
        assert (error.value.code, error.value.byte_offset) == ("invalid_json", len(prefix) + offset)


def test_nested_json_diagnostic_order_aliases_and_document_key_failures():
    schema = Order.compile()
    payload = (
        b'[{"id":1,"shipping_address":{"street":"1 Main","city":"Albany",'
        b'"postal_code":"12207"},"billing_address":null,"products":[],'
        b'"tags":[],"quantities":[]}]'
    )
    report = lc.json.read(payload).validate(schema)
    # The Python name of an aliased field is forbidden; it is not also missing.
    assert [(item.code, item.path) for item in report.errors] == [
        ("forbidden_name", ("shipping_address", "postal_code")),
        ("min_length", ("products",)),
    ]

    for invalid in (
        b'[{"id":1,"unknown":{"\\ud800":1,"\\uD800":2}}]',
        b'[{"id":1,"shipping_address":{"street":"a","street":"b",'
        b'"city":"c","postalCode":"d"}}]',
    ):
        with pytest.raises(JsonDocumentError) as error:
            lc.json.read(invalid).validate(schema)
        assert getattr(error.value, "code", None) in {
            "invalid_key_unicode",
            "duplicate_key",
        }


def test_nested_json_checks_keys_in_skipped_wrong_shape_and_unknown_subtrees():
    class Item(ValidationModel):
        label: str

    class Record(ValidationModel):
        items: list[Item]

    schema = Record.compile()
    cases = (
        (r'[{"items":[{"label":"ok","\ud800":1}]}]', "invalid_key_unicode"),
        (r'[{"items":[],"unknown":{"\ud800":1,"\uD800":2}}]', "invalid_key_unicode"),
        (r'[{"items":{"\ud800":1}}]', "invalid_key_unicode"),
        (r'[{"items":[],"unknown":{"😀":1,"\uD83D\uDE00":2}}]', "duplicate_key"),
    )
    for text, code in cases:
        payload = text.encode("utf-8")
        with pytest.raises(JsonDocumentError) as error:
            lc.json.read(payload).validate(schema, options=lc.ValidationOptions(max_errors=0))
        assert error.value.code == code

    long_key = "x" * 300
    payload = ('[{"items":[],"' + long_key + '":1}]').encode("utf-8")
    report = lc.json.read(payload).validate(schema)
    issue = next(issue for issue in report.errors if issue.code == "extra_field")
    assert not issue.path_truncated
    assert issue.render_path() == ""
    assert issue.source_name.endswith("…")
    assert len(issue.source_name.encode("utf-8")) <= 256


def test_nested_json_duplicate_key_state_is_scoped_to_open_objects():
    class Item(ValidationModel):
        label: str

    class Record(ValidationModel):
        items: list[Item]

    schema = Record.compile()
    siblings = b'[{"items":[' + b",".join(
        b'{"label":"same"}' for _ in range(1000)
    ) + b"]}]"
    report = lc.json.read(siblings).validate(schema)
    assert report.valid
    assert report.rows_examined == 1

    duplicate_in_child = b'[{"items":[{"label":"first","label":"second"}]}]'
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(duplicate_in_child).validate(schema)
    assert error.value.code == "duplicate_key"

    duplicate_in_parent = (
        b'[{"items":[{"label":"child"}],"items":[{"label":"second"}]}]'
    )
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(duplicate_in_parent).validate(schema)
    assert error.value.code == "duplicate_key"


def test_nested_json_stream_fallback_keeps_declared_diagnostic_order():
    class Child(ValidationModel):
        first: PositiveInt
        second: PositiveInt
        third: PositiveInt

    class Record(ValidationModel):
        lead: PositiveInt
        child: Child
        tail: PositiveInt

    schema = Record.compile()
    payload = (
        b'[{"lead":1,"child":{"first":1,"third":0,"extra":1},'
        b'"tail":0,"root_extra":1}]'
    )
    report = lc.json.read(payload).validate(schema)
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("missing_field", ("child", "second")),
        ("lower_bound", ("child", "third")),
        ("extra_field", ("child",)),
        ("lower_bound", ("tail",)),
        ("extra_field", ()),
    ]
    assert [e.source_name for e in report.errors if e.code == "extra_field"] == ["extra", "root_extra"]


class JsonItems(ValidationModel):
    items: list[UInt64]


def json_routes(schema):
    def scan(payload, *, max_errors=100, max_rows=None, max_workspace_bytes=64 * 1024**2,
             coerce=False, normalize=False):
        reader = lc.json.read(payload, max_rows=max_rows)
        options = lc.ValidationOptions(max_errors=max_errors, max_workspace_bytes=max_workspace_bytes)
        if normalize:
            return reader.normalize(schema, coerce=True, options=options)[0]
        return reader.validate(schema, coerce=coerce, options=options)

    from functools import partial
    return {("validate", False): scan, ("validate", True): partial(scan, coerce=True),
            ("normalize", True): partial(scan, normalize=True)}


def test_nested_string_scan_preserves_utf8_and_escape_boundaries():
    class Record(ValidationModel):
        names: list[str]

    schema = Record.compile()
    widths = (
        0, 7, 8, 15, 16, 31, 32, 62, 63, 64, 65, 119, 124, 125, 126, 127, 128, 129,
        255, 256, 511, 512, 1023, 1024,
    )
    suffixes = ("", "é", "é€🌍", '"\\\x1f')
    names = ["a" * width + suffix for width in widths for suffix in suffixes]
    for escaped in (False, True):
        payload = json.dumps([{"names": names}], ensure_ascii=escaped).encode()
        assert lc.json.read(payload).validate(schema).valid
        report, output = lc.json.read(payload).normalize(schema, coerce=True, names='alias')
        assert report.valid and output == [{"names": names}]

    for validate in json_routes(schema).values():
        for width in widths:
            prefix = b'[{"names":["' + b"a" * width
            for fragment, code in (
                (b"\x1f", "invalid_json"),
                (b"\xc3(", "invalid_utf8"),
                (b"\xe0\x80\x80", "invalid_utf8"),
                (b"\xed\xa0\x80", "invalid_utf8"),
                (b"\xf4\x90\x80\x80", "invalid_utf8"),
            ):
                with pytest.raises(JsonDocumentError) as error:
                    validate(prefix + fragment + b'"]}]', max_errors=0)
                assert (error.value.code, error.value.byte_offset) == (code, len(prefix))


def test_nested_nonempty_text_uses_the_declared_rules_at_each_leaf():
    class Item(ValidationModel):
        text: Annotated[str, MinLength(1)] | None
        brief: Annotated[str, MinLength(1), MaxLength(2)]
        label: Annotated[str, MinLength(1), NotBlank()]

    class Record(ValidationModel):
        items: list[Item]

    schema = Record.compile()
    valid = (
        br'[{"items":[{"text":"\u0000","brief":"\ud83d\ude80","label":"ok"},'
        br'{"text":null,"brief":"ab","label":"ok"},{"text":" ","brief":"x","label":"ok"}]}]'
    )
    report, output = lc.json.read(valid).normalize(schema, coerce=True, names='alias')
    assert report.valid and output == json.loads(valid)

    invalid = (
        br'[{"items":[{"label":" ","brief":"abc","text":""},'
        br'{"text":"\ud800","brief":"","label":"ok"}]}]'
    )
    expected = [
        ("min_length", ("items", 0, "text")),
        ("max_length", ("items", 0, "brief")),
        ("blank", ("items", 0, "label")),
        ("invalid_unicode", ("items", 1, "text")),
        ("min_length", ("items", 1, "brief")),
    ]
    for validate in json_routes(schema).values():
        for cap in (0, 1, 100):
            report = validate(invalid, max_errors=cap)
            assert report.error_count == 5 and report.truncated == (cap < 5)
            assert [(issue.code, issue.path) for issue in report.errors] == expected[:cap]
    assert lc.json.read(invalid).normalize(schema, coerce=True, names='alias')[1] is None


def test_nested_unconstrained_text_output_preserves_aliases_and_failures():
    class Address(ValidationModel):
        street: str
        postcode: Annotated[str, Alias("postalCode")]

    class Record(ValidationModel):
        addresses: list[Address]

    schema = Record.compile()
    addresses = [
        {"street": "", "postalCode": "é"},
        {"street": "a" * 127, "postalCode": "é" * 64},
        {"street": "b" * 128, "postalCode": "b" * 129 + '"'},
        {"street": "é" * 513 + '"', "postalCode": ""},
    ]
    payload = json.dumps([{"addresses": addresses}], ensure_ascii=False).encode()
    report, output = lc.json.read(payload).normalize(schema, coerce=True, names='alias')
    assert report.valid and output is not None
    assert output == [{"addresses": addresses}]
    assert [list(address) for address in output[0]["addresses"]] == [
        ["street", "postalCode"]
    ] * len(addresses)

    invalid = br'[{"addresses":[{"street":"\ud800","postalCode":""}]}]'
    report, output = lc.json.read(invalid).normalize(schema, coerce=True, names='alias')
    assert output is None
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("invalid_unicode", ("addresses", 0, "street"))
    ]
    for width in (7, 127, 128, 1024):
        prefix = b'[{"addresses":[{"street":"' + b"x" * width
        for validate in json_routes(schema).values():
            with pytest.raises(JsonDocumentError) as error:
                validate(prefix + b'\xff\\n","postalCode":""}]}]', max_errors=0)
            assert (error.value.code, error.value.byte_offset) == ("invalid_utf8", len(prefix))

    # Collection validates even the plain string beneath an undeclared member.
    prefix = b'[{"extra":{"text":"' + b"x" * 1024
    for validate in json_routes(schema).values():
        with pytest.raises(JsonDocumentError) as error:
            validate(prefix + b'\xff"},"addresses":[]}]', max_errors=0)
        assert (error.value.code, error.value.byte_offset) == ("invalid_utf8", len(prefix))


@pytest.mark.parametrize("reversed_keys", [False, True])
def test_nested_ordered_text_matches_replay(reversed_keys):
    class Address(ValidationModel):
        street: Annotated[str, MinLength(1)]
        postal_code: Annotated[str | None, Alias("postalCode")]

    class Record(ValidationModel):
        addresses: list[Address]

    schema = Record.compile()

    def payload(street, postcode):
        fields = [b'"street":' + street, b'"postalCode":' + postcode]
        if reversed_keys:
            fields.reverse()
        return b'[{"addresses":[{' + b",".join(fields) + b"}]}]"

    text = "a" * 127 + "😀" + "界é" * 256
    token = b'"' + text.encode() + b'"'
    escaped = token[:-1] + br'\u0000\""'
    report, rows = lc.json.read(payload(token, escaped)).normalize(schema, coerce=True, names='alias')
    assert report.valid and rows is not None
    address, = rows[0]["addresses"]
    assert list(address) == ["street", "postalCode"]
    assert address == {"street": text, "postalCode": text + '\x00"'}
    assert lc.json.read(payload(token, b'null')).normalize(schema, coerce=True, names='alias')[1] == [
        {"addresses": [{"street": text, "postalCode": None}]},
    ]
    dense = ('界' * 10 + '"') * 32
    report, rows = lc.json.read(payload(token, json.dumps(dense, ensure_ascii=False).encode())).normalize(
        schema, coerce=True, names="alias"
    )
    assert report.valid and rows == [{"addresses": [{"street": text, "postalCode": dense}]}]

    invalid = payload(br'""', token[:-1] + br'\ud800"')
    assert lc.json.read(invalid).normalize(schema, coerce=True, names='alias')[1] is None
    expected = [
        ("min_length", ("addresses", 0, "street")),
        ("invalid_unicode", ("addresses", 0, "postal_code")),
    ]
    for validate in json_routes(schema).values():
        for cap in (0, 1, 2):
            findings = validate(invalid, max_errors=cap)
            assert findings.error_count == 2 and findings.truncated == (cap < 2)
            assert [(issue.code, issue.path) for issue in findings.errors] == expected[:cap]
        for fragment, byte, code in (
            (b'\xf4\x90\x80\x80"', b"\xf4", "invalid_utf8"),
            (b'\\n\xff"', b"\xff", "invalid_utf8"),
            (b'\xe2\\n"', b"\xe2\\n", "invalid_utf8"),
            (b'\x1f\\n"', b"\x1f", "invalid_json"),
        ):
            raw = payload(br'""', token[:-1] + fragment)
            with pytest.raises(JsonDocumentError) as error:
                validate(raw, max_errors=0)
            assert (error.value.code, error.value.byte_offset) == (
                code, raw.index(byte),
            )


def test_nested_compiled_prefix_preserves_fallback_and_diagnostic_order():
    class Address(ValidationModel):
        street: Annotated[str, MinLength(1)]
        postal_code: Annotated[str | None, Alias("postalCode")]

    class Pair(ValidationModel):
        shipping: Address
        billing: Annotated[Address, Alias("billing_addr")]

    schema = Pair.compile()
    street = ("qa" * 15 + 'é"\\\n') * 32
    token = json.dumps(street, ensure_ascii=False).encode()
    for space in (b"", b" ", b"\t", b"  "):
        prefix = b'[{"shipping":' + space + b'{"street":' + space
        raw = prefix + token + (
            b',"postalCode":null},"billing_addr":' + space
            + br'{"postal\u0043ode":"2","street":"second"}}]'
        )
        report, rows = lc.json.read(raw).normalize(schema, coerce=True, names='alias')
        assert report.valid and rows is not None
        assert rows == [{
            "shipping": {"street": street, "postalCode": None},
            "billing_addr": {"street": "second", "postalCode": "2"},
        }]
        assert list(rows[0]) == ["shipping", "billing_addr"]
        assert list(rows[0]["billing_addr"]) == ["street", "postalCode"]

    # Put the single space after a colon at the whitespace interrupt boundary.
    prefix = b'{"shipping":'
    padded = b"[" + b" " * (65_535 - 1 - len(prefix)) + prefix
    assert len(padded) == 65_535
    raw = padded + b' {"street":"a","postalCode":"1"},"billing_addr":{"street":"b","postalCode":"2"}}]'
    assert lc.json.read(raw).normalize(schema, coerce=True, names='alias')[0].valid

    invalid = (
        br'[{"shipping":{"street":"","postalCode":"\ud800"},'
        br'"billing_addr":{"postalCode":null,"street":0}}]'
    )
    expected = [
        ("min_length", ("shipping", "street")),
        ("invalid_unicode", ("shipping", "postal_code")),
        ("type_mismatch", ("billing", "street")),
    ]
    assert lc.json.read(invalid).normalize(schema, coerce=True, names='alias')[1] is None
    for validate in json_routes(schema).values():
        for cap in (0, 1, 3):
            report = validate(invalid, max_errors=cap)
            assert report.error_count == len(expected)
            assert [(issue.code, issue.path) for issue in report.errors] == expected[:cap]
        duplicate = invalid.replace(b'"postalCode":"\\ud800"', br'"str\u0065et":"ok"')
        with pytest.raises(JsonDocumentError) as error:
            validate(duplicate, max_errors=0)
        assert (error.value.code, error.value.byte_offset) == (
            "duplicate_key", duplicate.index(br'"str\u0065et"'),
        )


def test_nested_terminal_escape_requires_valid_prefix_and_escape():
    class Record(ValidationModel):
        text: Annotated[str, MinLength(1)]

    schema = Record.compile()
    value = "é界" * 250
    prefix = b'[{"text":"' + value.encode()
    for escape, decoded in (
        (br'\"', '"'), (br"\\", "\\"), (br"\/", "/"), (br"\b", "\b"),
        (br"\f", "\f"), (br"\n", "\n"), (br"\r", "\r"), (br"\t", "\t"),
    ):
        report, rows = lc.json.read(prefix + escape + b'"}]').normalize(schema, coerce=True, names='alias')
        assert report.valid and rows == [{"text": value + decoded}]

    for validate in json_routes(schema).values():
        for suffix, code, offset in (
            (br'\x"}]', "invalid_json", 1),
            (b'\\\xff"}]', "invalid_utf8", 1),
            (b'\xff\\n"}]', "invalid_utf8", 0),
        ):
            with pytest.raises(JsonDocumentError) as error:
                validate(prefix + suffix, max_errors=0)
            assert (error.value.code, error.value.byte_offset) == (code, len(prefix) + offset)


@pytest.mark.parametrize("lane", range(8))
def test_nested_escape_after_copied_span_preserves_values_and_error_offsets(lane):
    class Record(ValidationModel):
        items: list[Annotated[str, MinLength(1)]]

    schema = Record.compile()
    head = br'a\"'
    span = b"b" * (24 + lane)
    suffix = b'"]}]'
    prefix = b'[{"items":["' + head + span
    escaped = br'\n\uD83D\uDE00\/'
    raw = prefix + escaped + "é".encode() + suffix
    report, rows = lc.json.read(raw).normalize(schema, coerce=True, names='alias')
    assert report.valid and rows == [{"items": ['a"' + span.decode() + "\n😀/é"]}]

    prefix = b'[{"items":["","' + head + span
    for validate in json_routes(schema).values():
        for bad_tail, code, offset in (
            (b'\xc3\\n', "invalid_utf8", 0),
            (b'\\n\xff', "invalid_utf8", 2),
            (br'\x', "invalid_json", 1),
            (b'\x1f\\n', "invalid_json", 0),
        ):
            with pytest.raises(JsonDocumentError) as error:
                validate(prefix + bad_tail + suffix, max_errors=0)
            assert (error.value.code, error.value.byte_offset) == (code, len(prefix) + offset)


def test_nested_long_borrowed_value_respects_token_and_record_limits():
    class Record(ValidationModel):
        names: list[Annotated[str, MinLength(1)]]

    schema = Record.compile()
    token_limit = 262_144
    record_limit = 1_048_576
    prefix = b'{"names":['
    token = b'"' + b'a' * (token_limit - 2) + b'"'
    record = prefix.ljust(record_limit - len(token) - 2, b" ") + token + b"]}"
    escaped = token[:-3] + br'\n"'
    escaped_record = record.replace(token, escaped)
    for validate in json_routes(schema).values():
        assert validate(b"[" + record + b"]").valid
        assert validate(b"[" + escaped_record + b"]").valid
        for source, expected in (
            (b"[" + prefix + token[:-1] + b'a"]}]', ("max_string_token_bytes", token_limit)),
            (b"[" + prefix + b"  " + record[len(prefix):] + b"]", ("max_record_bytes", record_limit)),
            (b"[" + prefix + escaped[:-3] + b'a\\n"]}]', ("max_string_token_bytes", token_limit)),
            (b"[ " + escaped_record[:-2] + b" ]}]", ("max_record_bytes", record_limit)),
        ):
            with pytest.raises(LimitExceededError) as error:
                validate(source, max_errors=0)
            assert (error.value.limit_name, error.value.limit) == expected


def test_nested_compact_separator_preserves_key_checks_and_record_limit():
    class Record(ValidationModel):
        items: list[int]
        tail: str

    schema = Record.compile()
    for payload in (
        b'[{"items":[0],"tail":"ok"}]',
        b'[{"items":[0], \n"tail":"ok"}]',
        b'[{"tail":"ok","items":[0]}]',
    ):
        report, output = lc.json.read(payload).normalize(schema, coerce=True, names='alias')
        assert report.valid and output == [{"items": [0], "tail": "ok"}]

    size_limit = 1_048_576
    prefix, suffix = b'{"items":[', b'0],"tail":"ok"}'
    for validate in json_routes(schema).values():
        for before, after, code in (
            (b'[{"items":[0],', b"}]", "invalid_json"),
            (b'[{"items":[0],', br'"\u0069tems":[],"tail":"ok"}]', "duplicate_key"),
        ):
            with pytest.raises(JsonDocumentError) as error:
                validate(before + after, max_errors=0)
            assert (error.value.code, error.value.byte_offset) == (code, len(before))

        record = prefix.ljust(size_limit - len(suffix), b" ") + suffix
        assert validate(b"[" + record + b"]", max_errors=0).valid
        # Move the boundary to the closing brace, the next quote, and the comma.
        comma_offset = suffix.index(b",")
        for remaining in (len(suffix) - 1, comma_offset + 1, comma_offset):
            record = prefix.ljust(size_limit - remaining, b" ") + suffix
            with pytest.raises(LimitExceededError) as limit:
                validate(b"[" + record + b"]", max_errors=0)
            assert (limit.value.limit_name, limit.value.limit) == ("max_record_bytes", size_limit)


@pytest.mark.parametrize("width", (4, 5))
def test_nested_json_decoded_field_lookup_preserves_order_and_duplicates(width):
    names = ["é" * 65 + str(i) for i in range(width - 1)]
    fields = {f"field_{i}": Annotated[int, Alias(name)] for i, name in enumerate(names)}
    schema = type(
        "SharedPrefix", (ValidationModel,), {"__annotations__": fields | {"items": list[int]}}
    ).compile()
    row = {name: i for i, name in enumerate(names)}
    payload = json.dumps([{"items": [], **dict(reversed(row.items()))}]).encode()
    report, output = lc.json.read(payload).normalize(schema, coerce=True, names='alias')
    assert report.valid and output == [row | {"items": []}]
    assert list(output[0]) == [*names, "items"]

    first = json.dumps(names[0], ensure_ascii=False).encode()
    escaped = json.dumps(names[0]).encode()
    prefix = b"[{" + first + b':0,"items":[],'
    for validate in json_routes(schema).values():
        with pytest.raises(JsonDocumentError) as error:
            validate(prefix + escaped + b":1}]", max_errors=0)
        assert (error.value.code, error.value.byte_offset) == ("duplicate_key", len(prefix))


@pytest.mark.parametrize("alias_width", (32, 33))
def test_nested_json_short_keys_in_unordered_tail_preserve_diagnostics(alias_width):
    alias = "c" + "é" * 15 + "x" * (alias_width - 31)
    short_keys = type(
        "ShortKeys",
        (ValidationModel,),
        {
            "__annotations__": {
                "first": PositiveInt,
                "place": Annotated[PositiveInt, Alias(alias)],
                "count": PositiveInt,
                "last": PositiveInt,
            }
        },
    )
    schema = type("Envelope", (ValidationModel,), {"__annotations__": {"row": short_keys}}).compile()
    plain_key = json.dumps(alias, ensure_ascii=False).encode()
    escaped_key = json.dumps(alias).encode()
    longer_key = json.dumps(alias + "x", ensure_ascii=False).encode()
    prefix = b'[{"row":{"first":1,"last":4,'
    for key in (plain_key, escaped_key):
        report, rows = lc.json.read(prefix + key + b':2,"count":3}}]').normalize(schema, coerce=True, names='alias')
        assert report.valid and rows == [{"row": {"first": 1, alias: 2, "count": 3, "last": 4}}]
        assert rows is not None
        assert list(rows[0]["row"]) == ["first", alias, "count", "last"]

    invalid = prefix + longer_key + b':0,' + plain_key + b':0,"count":0}}]'
    expected = [
        ("lower_bound", ("row", "place")),
        ("lower_bound", ("row", "count")),
        ("extra_field", ("row",)),
    ]
    assert lc.json.read(invalid).normalize(schema, coerce=True, names='alias')[1] is None
    for validate in json_routes(schema).values():
        for cap in (0, 1, 3):
            report = validate(invalid, max_errors=cap)
            assert report.error_count == 3 and report.truncated == (cap < 3)
            assert [(issue.code, issue.path) for issue in report.errors] == expected[:cap]
        assert report.errors[-1].source_name == alias + "x"
        for first_key, repeated in ((plain_key, escaped_key), (escaped_key, plain_key)):
            before = prefix + first_key + b":2,"
            with pytest.raises(JsonDocumentError) as error:
                validate(before + repeated + b':3,"count":0}}]', max_errors=0)
            assert (error.value.code, error.value.byte_offset) == ("duplicate_key", len(before))
        with pytest.raises(JsonDocumentError) as error:
            validate(prefix + b'"c\xff":0}}]', max_errors=0)
        assert (error.value.code, error.value.byte_offset) == ("invalid_utf8", len(prefix) + 2)


@pytest.mark.parametrize(
    ("before", "after"),
    ((b"", b',"middle":2,"last":4'), (b'"last":4,', b',"middle":2')),
)
def test_nested_json_requires_escaping_control_bytes_in_declared_keys(before, after):
    class Item(ValidationModel):
        alias: Annotated[int, Alias("a\x01b")]
        middle: int
        last: int

    class Record(ValidationModel):
        item: Item

    schema = Record.compile()
    payload = b'[{"item":{' + before + br'"a\u0001b":1' + after + b"}}]"
    report, rows = lc.json.read(payload).normalize(schema, coerce=True, names='alias')
    assert report.valid
    assert rows == [{"item": {"a\x01b": 1, "middle": 2, "last": 4}}]
    malformed = payload.replace(br"\u0001", b"\x01")
    for validate in json_routes(schema).values():
        with pytest.raises(JsonDocumentError) as error:
            validate(malformed, max_errors=0)
        assert (error.value.code, error.value.byte_offset) == (
            "invalid_json",
            malformed.index(b"\x01"),
        )


def test_nested_json_member_whitespace_and_invalid_value_offsets():
    schema = JsonItems.compile()
    for validate in json_routes(schema).values():
        for space in (b"", b" ", b"\t", b"\r", b"\n", b" \t\r\n"):
            prefix = b'[{"items":' + space
            assert validate(prefix + b"[1]" + space + b"}]").valid
            with pytest.raises(JsonDocumentError) as error:
                validate(prefix + b"\x0b[1]}]", max_errors=0)
            assert (error.value.code, error.value.byte_offset) == ("invalid_json", len(prefix))


@pytest.mark.parametrize("width", (63, 64, 65, 1025))
def test_nested_json_wide_replay_preserves_field_and_extra_order(width):
    names = [f"field_{i}" for i in range(width - 1)]
    record = type(
        "WideRecord",
        (ValidationModel,),
        {"__annotations__": dict.fromkeys(names, PositiveInt) | {"items": list[int]}},
    )
    schema = record.compile()
    row = {name: 1 for name in reversed(names)}
    row[names[-1]] = 0
    del row[names[0]]
    payload = json.dumps([{"earlier": 0, **row, "items": [], "later": 0}]).encode()
    expected = [
        ("missing_field", (names[0],)),
        ("lower_bound", (names[-1],)),
        ("extra_field", ()),
        ("extra_field", ()),
    ]
    for validate in json_routes(schema).values():
        report = validate(payload, max_errors=3)
        assert report.error_count == len(expected)
        assert [(issue.code, issue.path) for issue in report.errors] == expected[:3]
        assert report.errors[-1].source_name == "earlier"


@pytest.mark.parametrize("arrays", (0, 31, 32, 33, 40))
def test_nested_json_array_spans_are_local_to_each_record(arrays):
    class Record(ValidationModel):
        items: list[list[PositiveInt]] | None
        tail: list[PositiveInt] | None

    schema = Record.compile()
    if arrays == 0:
        row = {"items": None, "tail": None}
        failing = row | {"tail": [0]}
    else:
        row = {"items": [[1]] * (arrays - 2), "tail": [1, 2]}
        failing = row | {"tail": [0]}
    payload = json.dumps([row, row]).encode()
    report, output = lc.json.read(payload).normalize(schema, coerce=True, names='alias')
    assert report.valid and output == [row, row]
    assert payload == json.dumps([row, row]).encode()

    payload = json.dumps([row, failing]).encode()
    for validate in json_routes(schema).values():
        report = validate(payload, max_errors=1)
        assert (report.rows_examined, report.error_count) == (2, 1)
        issue, = report.errors
        assert (issue.row, issue.code, issue.path) == (1, "lower_bound", ("tail", 0))


def test_nested_json_duplicate_after_prefix_and_wide_skipped_object():
    class Child(ValidationModel):
        first: PositiveInt
        second: PositiveInt

    class Record(ValidationModel):
        first: PositiveInt
        child: Child
        last: PositiveInt

    members = b",".join(f'"other_{i}":0'.encode() for i in range(100))
    cases = (
        (br'[{"first":0,"child":{"first":1},"last":1,"\u0066irst":0}]', br'"\u0066irst"'),
        (br'[{"first":0,"child":{"first":1,"unexpected":0,"\u0066irst":2}}]', br'"\u0066irst"'),
        (b'[{"first":0,"child":[{"same":0,' + members + br',"\u0073ame":1}]}]', br'"\u0073ame"'),
    )
    for validate in json_routes(Record.compile()).values():
        for cap in (0, 1):
            for payload, repeated in cases:
                with pytest.raises(JsonDocumentError) as error:
                    validate(payload, max_errors=cap)
                assert (error.value.code, error.value.byte_offset) == (
                    "duplicate_key", payload.index(repeated),
                )


def test_nested_json_distinguishes_value_starters_from_row_limit_syntax():
    schema = JsonItems.compile()
    prefix = b'[{"items":[-1]}, '
    for validate in json_routes(schema).values():
        with pytest.raises(LimitExceededError) as limit:
            validate(prefix + b'{"bad":', max_rows=1, max_errors=0)
        assert (limit.value.limit_name, limit.value.limit) == ("max_rows", 1)
        with pytest.raises(JsonDocumentError) as error:
            validate(prefix + b"x]", max_rows=1, max_errors=0)
        assert (error.value.code, error.value.byte_offset) == ("invalid_json", len(prefix))


def test_nested_json_preserves_escaped_aliases_and_numeric_tokens_on_replay():
    class Item(ValidationModel):
        real: Annotated[float, Alias('r"eal')]
        number: UInt64

    class Record(ValidationModel):
        item: Item
        marker: int

    schema = Record.compile()
    payload = br'[{"marker":1,"item":{"number":18446744073709551615,"r\"eal":-0e0}}]'
    assert lc.json.read(payload).validate(schema).valid
    report, output = lc.json.read(payload).normalize(schema, coerce=True, names='alias')
    assert report.valid and output is not None
    assert list(output[0]) == ["item", "marker"]
    item = output[0]["item"]
    assert list(item) == ['r"eal', "number"]
    assert type(item["number"]) is int and item["number"] == 2**64 - 1
    assert type(item['r"eal']) is float and math.copysign(1.0, item['r"eal']) == -1.0

    strict = lc.json.read(payload.replace(b'-0e0', b'0')).validate(schema)
    issue, = strict.errors
    assert (issue.code, issue.path) == ("type_mismatch", ("item", "real"))


def test_nested_json_uses_whole_extra_keys_for_duplicate_checks():
    schema = JsonItems.compile()
    prefix = "é" * 160
    row = {"items": [], prefix + "a": 0, prefix + "b": 0}
    encoded = json.dumps([row], ensure_ascii=False).encode()
    report = lc.json.read(encoded).validate(schema, options=lc.ValidationOptions(max_errors=1))
    assert report.error_count == 2
    issue, = report.errors
    assert issue.code == "extra_field"
    assert not issue.path_truncated
    assert issue.path == ()
    assert issue.source_name == "é" * 126 + "…"
    assert issue.render_path() == ""

    duplicate = encoded[:-2] + b',' + json.dumps(prefix + "a").encode() + b':0}]'
    with pytest.raises(JsonDocumentError) as error:
        lc.json.read(duplicate).validate(schema, options=lc.ValidationOptions(max_errors=0))
    assert (error.value.code, error.value.byte_offset) == ("duplicate_key", len(encoded) - 1)


def test_nested_json_plain_key_borrowing_preserves_diagnostics():
    schema = JsonItems.compile()
    name = "é" * 80
    plain = json.dumps(name, ensure_ascii=False).encode()
    escaped = json.dumps(name).encode()
    # Put the plain key second so duplicate detection uses the borrowed bytes.
    prefix = b'[{"items":[-1],' + escaped + b':0,'
    duplicate = prefix + plain + b':1}]'
    key_prefix = b'[{"items":[-1],"' + name.encode()
    for validate in json_routes(schema).values():
        for cap in (0, 1):
            with pytest.raises(JsonDocumentError) as error:
                validate(duplicate, max_errors=cap)
            assert (error.value.code, error.value.byte_offset) == ("duplicate_key", len(prefix))
            for suffix, code in (
                (b'\xc3":0}]', "invalid_utf8"),
                (b'\x1f":0}]', "invalid_json"),
                (br'\ud800":0}]', "invalid_key_unicode"),
            ):
                with pytest.raises(JsonDocumentError) as error:
                    validate(key_prefix + suffix, max_errors=cap)
                assert (error.value.code, error.value.byte_offset) == (code, len(key_prefix))


@pytest.mark.parametrize("cap", (0, 1, 100))
@pytest.mark.parametrize("operation, coerce", (("validate", False), ("validate", True), ("normalize", True)))
def test_nested_json_workspace_categories(cap, operation, coerce):
    schema = JsonItems.compile()
    estimate = lc.json.read(b"[]").estimate_workspace(
        schema, operation=operation, coerce=coerce, options=lc.ValidationOptions(max_errors=cap)
    )
    required = estimate.required_bytes
    categories = dict(estimate.categories)
    assert sum(categories.values()) == required
    assert categories["json_member_spans"] > 0
    assert (categories["nested_path"] > 0) == (cap > 0)

    validate = json_routes(schema)[operation, coerce]
    report = validate(b'[{"items":[1]}]', max_errors=cap, max_workspace_bytes=required)
    assert report.valid
    assert report.workspace.managed_bytes == required == sum(bytes_ for _, bytes_ in report.workspace.categories)
    assert dict(report.workspace.categories) == categories
    with pytest.raises(MemoryBudgetError) as error:
        validate(b"malformed", max_errors=cap, max_workspace_bytes=required - 1)
    assert (error.value.required_bytes, error.value.budget_bytes) == (required, required - 1)


@pytest.mark.parametrize("cap", (0, 1))
@pytest.mark.parametrize("operation, coerce", (("validate", False), ("validate", True), ("normalize", True)))
def test_nested_json_key_failures_all_modes(cap, operation, coerce):
    class Item(ValidationModel):
        label: str

    class Record(ValidationModel):
        items: list[Item]

    validate = json_routes(Record.compile())[operation, coerce]
    cases = (
        (br'[{"items":[{"label":"ok","\ud800":1}]}]', "invalid_key_unicode", br'\ud800'),
        (br'[{"items":[],"unknown":{"\ud800":1,"\uD800":2}}]', "invalid_key_unicode", br'\ud800'),
        (br'[{"items":{"\ud800":1}}]', "invalid_key_unicode", br'\ud800'),
        ('[{"items":[],"unknown":{"😀":1,"\\uD83D\\uDE00":2}}]'.encode(), "duplicate_key", br'"\uD83D'),
    )
    for payload, code, offending in cases:
        with pytest.raises(JsonDocumentError) as error:
            validate(payload, max_errors=cap)
        assert (error.value.code, error.value.byte_offset) == (code, payload.index(offending))


@pytest.mark.parametrize("operation, coerce", (("validate", False), ("validate", True), ("normalize", True)))
def test_nested_json_inherited_limits(operation, coerce):
    validate = json_routes(JsonItems.compile())[operation, coerce]

    def reject(payload, name, limit, **options):
        with pytest.raises(LimitExceededError) as error:
            validate(payload, max_errors=0, **options)
        assert (error.value.limit_name, error.value.limit) == (name, limit)

    for prefix in (b'[{"items":[],"unknown":', b'[{"items":{"wrong_shape":'):
        # The second case introduces one more object around the arrays.
        depth = 31 if b"unknown" in prefix else 30
        suffix = b"}]" if b"unknown" in prefix else b"}}]"

        def nested(count):
            return prefix + b"[" * count + b"0" + b"]" * count + suffix

        assert validate(nested(depth), max_errors=0).error_count == 1
        reject(nested(depth + 1), "max_depth", 32)

    string_limit = 262_144
    accepted = b'[{"items":[],"unknown":"' + b"x" * (string_limit - 2) + b'"}]'
    assert validate(accepted, max_errors=0).error_count == 1
    reject(accepted[:-3] + b'x"}]', "max_string_token_bytes", string_limit)

    number_limit = 1024
    number = b'[{"items":[' + b"1" + b"0" * (number_limit - 1) + b']}]'
    assert validate(number, max_errors=1).errors[0].code == "out_of_range"
    reject(number[:-3] + b'0]}]', "max_number_token_bytes", number_limit)

    member_limit = 4096
    members = b",".join(f'"x{i}":0'.encode() for i in range(member_limit - 2))
    accepted = b'[{"items":[],"unknown":{' + members + b"}}]"
    assert validate(accepted, max_errors=0).error_count == 1
    reject(accepted[:-3] + b',"last":0}}]', "max_record_members", member_limit)

    size_limit = 1_048_576
    prefix, suffix = b'{"items":[],"unknown":[', b'0]}'
    content = prefix.ljust(size_limit - len(suffix), b" ") + suffix
    assert len(content) == size_limit
    assert validate(b"[" + content + b"]", max_errors=0).error_count == 1
    reject(b"[" + content[:-3] + b" " + suffix + b"]", "max_record_bytes", size_limit)

    one = b'[{"items":[]}]'
    assert validate(one, max_rows=1).rows_examined == 1
    reject(one[:-1] + b',{"items":[INVALID]}]', "max_rows", 1, max_rows=1)
    with pytest.raises(JsonDocumentError) as error:
        validate(one + b"x", max_rows=1)
    assert error.value.byte_offset == len(one)


@pytest.mark.parametrize("target,members,nonmember", [
    (int, (1, 2), -1), (UInt64, (2**53 + 1, 2**64 - 1), 0),
    (float, (1.5, 2.0), 2.5), (bool, (True,), False),
    (str, ("a", "é"), "b"),
])
def test_nested_json_scalar_membership(target, members, nonmember):
    from typing import Annotated

    leaf = Annotated[target, OneOf(*members)]
    model = type("Membership", (ValidationModel,), {
        "__annotations__": {"selected": leaf, "items": list[leaf]},
    })
    schema = model.compile()
    row = {"selected": members[0], "items": list(members)}
    payload = json.dumps([row]).encode()
    assert lc.json.read(payload).validate(schema).valid
    report, normalized = lc.json.read(payload).normalize(schema, coerce=True, names='alias')
    assert report.valid and normalized == [row]

    bad = json.dumps([{"selected": nonmember, "items": [nonmember]}]).encode()
    report, output = lc.json.read(bad).normalize(schema, coerce=True, names='alias')
    assert output is None
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("not_in_set", ("selected",)), ("not_in_set", ("items", 0)),
    ]


def test_nested_json_report_releases_gil():
    from test_phase_07_oracle import assert_thread_runs_during

    schema = JsonItems.compile()
    large = b'[{"items":[' + b"1," * 300_000 + b"-1,-2]}]"
    report = assert_thread_runs_during(lambda: lc.json.read(large).validate(schema))
    assert report.error_count == 2
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("out_of_range", ("items", 300_000)),
        ("out_of_range", ("items", 300_001)),
    ]


@pytest.mark.skipif(not hasattr(signal, "ITIMER_VIRTUAL"), reason="requires a POSIX CPU timer")
@pytest.mark.parametrize("mode", ("report", "output"))
def test_nested_json_propagates_interrupt_and_releases_staged_state(mode):
    program = """
import signal
import sys
from licanius import ValidationModel

class Record(ValidationModel):
    items: list[int]

def interrupt(signum, frame):
    raise KeyboardInterrupt

schema = Record.compile()
row = b'{"items":[1,2,3]}'
payload = b"[" + (row + b",") * 1_000_000 + row + b"]"
import licanius as lc

def validate(payload, max_errors):
    options = lc.ValidationOptions(max_errors=max_errors)
    reader = lc.json.read(payload)
    if sys.argv[1] == "output":
        return reader.normalize(schema, coerce=True, options=options)
    return reader.validate(schema, options=options)

refs = sys.getrefcount(payload)
signal.signal(signal.SIGVTALRM, interrupt)
signal.setitimer(signal.ITIMER_VIRTUAL, 0.02)
try:
    validate(payload, max_errors=0)
except KeyboardInterrupt:
    pass
else:
    raise AssertionError("native JSON scan finished without propagating KeyboardInterrupt")
finally:
    signal.setitimer(signal.ITIMER_VIRTUAL, 0)
assert sys.getrefcount(payload) == refs
report, output = lc.json.read(b"[" + row + b"]").normalize(schema, coerce=True)
assert report.valid and output == [{"items": [1, 2, 3]}]
"""
    result = subprocess.run(
        [sys.executable, "-c", program, mode], capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_nested_text_reuse_tracks_fields_across_distribution_changes():
    class Item(ValidationModel):
        city: str
        name: str

    class Record(ValidationModel):
        items: list[Item]

    schema = Record.compile()
    unique = [f"head-{i:04d}-tail" for i in range(128)]
    repeated = ["repeated-name"] * 128
    for names in (unique + repeated, repeated + unique):
        items = [{"city": "repeated-city", "name": name} for name in names]
        payload = json.dumps([{"items": items}]).encode()
        report, output = lc.json.read(payload).normalize(schema, coerce=True, names='alias')
        assert report.valid and output == [{"items": items}]
        # Hold all objects alive to observe reuse independently of allocator recycling.
        assert len({id(item["city"]) for item in output[0]["items"]}) < 8


def test_nested_number_cache_respects_token_boundaries_and_record_budget():
    class Record(ValidationModel):
        values: list[PositiveFloat]

    schema = Record.compile()
    prefix = b'{"values":[1.5,1.5,'
    suffix = b'1.5,1.55,1.5e2]}'
    limit = 1_048_576
    exact = prefix.ljust(limit - len(suffix)) + suffix
    report, output = lc.json.read(b'[' + exact + b']').normalize(schema, coerce=True, names='alias')
    assert report.valid and output == [{"values": [1.5, 1.5, 1.5, 1.55, 150.0]}]
    for validate in (
        (
            lambda payload, max_errors: lc.json.read(payload).normalize(
                schema, options=lc.ValidationOptions(max_errors=max_errors), coerce=True
            )
        ),
        (
            lambda payload, max_errors: lc.json.read(payload).validate(
                schema, options=lc.ValidationOptions(max_errors=max_errors)
            )
        ),
    ):
        for remaining in (2, 3, len(suffix) - 1):
            record = prefix.ljust(limit - remaining) + suffix
            with pytest.raises(LimitExceededError) as exceeded:
                validate(b"[" + record + b"]", max_errors=0)
            assert (exceeded.value.limit_name, exceeded.value.limit) == ("max_record_bytes", limit)

        for token, offset in ((b"1.5x", 3), (b"1.5e", 4)):
            with pytest.raises(JsonDocumentError) as malformed:
                validate(b"[" + prefix + token + b"]}]", max_errors=0)
            assert (malformed.value.code, malformed.value.byte_offset) == (
                "invalid_json", 1 + len(prefix) + offset,
            )


def test_nested_number_cache_checks_field_rules_after_slot_collision():
    # The first and ninth scalar fields use the same numeric cache slot.
    fields = {"first": int} | {f"f{i}": int for i in range(7)} | {"last": PositiveInt}
    record = type("CacheRecord", (ValidationModel,), {"__annotations__": fields | {"items": list[int]}})
    schema = record.compile()
    row = dict.fromkeys(fields, 0) | {"items": []}
    payload = json.dumps([row, row], separators=("   ,", ":")).encode()
    for cap in (0, 1, 2):
        report, output = lc.json.read(payload).normalize(
            schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=cap)
        )
        assert output is None and report.error_count == 2
        assert [(issue.row, issue.code, issue.path) for issue in report.errors] == [
            (i, "lower_bound", ("last",)) for i in range(cap)
        ]
