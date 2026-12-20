import json
import struct
from typing import Annotated
from unittest.mock import patch

import licanius as lc
import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from licanius_api import _routes
from order_cases import caps
from report_checks import check_paths
from test_phase_06 import _numeric_oracle

TARGETS = (
    lc.Int8,
    lc.UInt8,
    lc.Int16,
    lc.UInt16,
    lc.Int32,
    lc.UInt32,
    lc.Int64,
    lc.UInt64,
    lc.Float32,
    lc.Float64,
    lc.Bool,
)
DOMAINS = {
    kind: (-(2 ** (bits - 1)), 2 ** (bits - 1) - 1) if signed else (0, 2**bits - 1)
    for kind, bits, signed in zip(
        TARGETS, (8, 8, 16, 16, 32, 32, 64, 64), (True, False) * 4
    )
}
MODELS = {
    kind: type(
        f"Number{index}", (lc.ValidationModel,), {"__annotations__": {"v": kind | None}}
    )
    for index, kind in enumerate(TARGETS)
}


@st.composite
def tokens(draw, target):
    pivots = [0, 1, 2**24, 2**53, 2**63, 2**64, *DOMAINS.get(target, ())]
    integers = st.integers(0, 10**35) | st.tuples(
        st.sampled_from(pivots), st.integers(-1, 1)
    ).map(lambda pair: abs(sum(pair)))
    number = st.tuples(
        st.sampled_from(("", "-")),
        integers,
        st.sampled_from(("", ".0", ".5", ".00000001")),
        st.sampled_from(("", "e0", "E+3", "e-46", "e-324", "e309", "e9999", "e-9999")),
    ).map(lambda parts: f"{parts[0]}{parts[1]}{parts[2]}{parts[3]}")
    return draw(
        number
        | number.map(json.dumps)
        | st.sampled_from(
            [
                "null",
                "true",
                "false",
                '"\\u0031"',
                '"١"',
                '"1_0"',
                '"-0.0"',
                '"-0"',
                '" 1 "',
                *(json.dumps("0" * (length - 1) + "1") for length in (127, 128, 129)),
            ]
        )
    )


@given(target=st.sampled_from(TARGETS), coerce=st.booleans(), data=st.data())
def test_numeric_lexemes(target, coerce, data):
    raw = data.draw(st.lists(tokens(target), min_size=1, max_size=8))
    encoded = ("[" + ",".join('{"v":' + token + "}" for token in raw) + "]").encode()
    outcomes = [
        _numeric_oracle(token, target, DOMAINS.get(target), coerce=coerce)
        for token in raw
    ]
    expected = [(i, ("v",), code, None) for i, (code, _) in enumerate(outcomes) if code]
    for cap in caps(data, len(expected)):
        options = lc.ValidationOptions(max_errors=cap)
        check_paths(
            lc.json.read(encoded).validate(MODELS[target], coerce=coerce, options=options),
            expected,
            len(raw),
            cap,
        )
        report, output = lc.json.read(encoded).normalize(
            MODELS[target], coerce=coerce, options=options
        )
        check_paths(report, expected, len(raw), cap, operation="normalize")
        if expected:
            assert output is None
        else:
            for row, (_, value) in zip(output, outcomes, strict=True):
                assert type(row["v"]) is type(value) and row["v"] == value
                if type(value) is float:
                    assert struct.pack(">d", row["v"]) == struct.pack(">d", value)


class Row(lc.ValidationModel, extra="ignore"):
    v: Annotated[int, lc.Alias("V", accept=("alt",)), lc.Ge(0)]


class DirectLimitRow(lc.ValidationModel):
    v: int


class IgnoreExtrasLimitRow(DirectLimitRow, extra="ignore"):
    pass


@given(
    prefix=st.lists(st.integers(0, 8), max_size=6),
    excess=st.sampled_from(
        (b"n]", b'{"skip":{"a":1,"a":2}}]', b'{"v":"\\z"}]', b"null]")
    ),
    whitespace=st.sampled_from((b"", b" ", b"\r\n\t")),
    coerce=st.booleans(),
)
def test_row_limit_checks_value_starter_before_parsing_an_excess_element(
    prefix, excess, whitespace, coerce
):
    for model, key in ((DirectLimitRow, "v"), (IgnoreExtrasLimitRow, "v"), (Row, "V")):
        document = json.dumps([{key: value} for value in prefix]).encode()[:-1]
        next_element = document + (b"," if prefix else b"") + whitespace
        for operation in ("validate", "normalize"):

            def read(payload, limit, *, model=model, operation=operation):
                reader = lc.json.read(payload, max_rows=limit)
                return getattr(reader, operation)(model, coerce=coerce)

            with (
                patch.object(
                    _routes, "loads_exact", wraps=_routes.loads_exact
                ) as decode,
                pytest.raises(lc.LimitExceededError) as caught,
            ):
                read(next_element + excess, len(prefix))
            decode.assert_not_called()
            assert (caught.value.limit_name, caught.value.limit) == (
                "max_rows",
                len(prefix),
            )

            result = read(document + whitespace + b"]", len(prefix))
            report = result[0] if operation == "normalize" else result
            assert report.valid and report.rows_examined == len(prefix)

            with pytest.raises(lc.JsonDocumentError) as framing:
                read(next_element + b"!]", len(prefix))
            assert framing.value.code == "invalid_json"
            with pytest.raises(lc.JsonDocumentError) as trailing:
                read(document + b"]x", len(prefix))
            assert trailing.value.code == "trailing_input"


CORRUPT = st.sampled_from(
    (
        b'{"V":1,"\\u0056":2}]',
        b'{"V":1,"skip":{"a":1,"\\u0061":2}}]',
        b'{"V":1,"skip":[0,]}]',
        b'{"V":1,"skip":"\\z"}]',
        b'{"V":1}] trailing',
        b'{"V":1.}]',
        b'{"V":01}]',
    )
)


@given(failures=st.integers(1, 12), suffix=CORRUPT, cap=st.integers(0, 1))
@example(failures=2, suffix=b'{"V":1,"\\u0056":2}]', cap=1)
def test_malformed_suffix_outranks_data_findings(failures, suffix, cap):
    payload = b"[" + b'{"V":-1},' * failures + suffix
    options = lc.ValidationOptions(max_errors=cap)
    for method in ("validate", "normalize"):
        with pytest.raises(lc.JsonDocumentError):
            getattr(lc.json.read(payload), method)(Row, options=options)


@given(
    prefix=st.integers(0, 5),
    surrogate=st.sampled_from((b"\\ud800", b"\\udbff", b"\\udc00", b"\\udfff")),
    cap=st.integers(0, 2),
)
def test_unpaired_surrogate_in_declared_text(prefix, surrogate, cap):
    class Text(lc.ValidationModel):
        text: str

    payload = b"[" + b'{"text":"ok"},' * prefix + b'{"text":"a' + surrogate + b'b"}]'
    options = lc.ValidationOptions(max_errors=cap)
    report = lc.json.read(payload).validate(Text, options=options)
    check_paths(report, [(prefix, ("text",), "invalid_unicode", None)], prefix + 1, cap)
