"""Phase 0.5 Python record semantics with independent predicates."""

import licanius as lc
from collections import Counter
from enum import Enum, Flag, IntEnum, StrEnum
import random
import re
import socket
from typing import Annotated

import pytest

from licanius import (
    Binary, Bool, Contains, Email, EndsWith, ExactByteLength, ExactLength, Float32, Float64, Ge, Int8, Int16, Int32, Int64, Le, MaxByteLength, MaxLength, MemoryBudgetError, MinByteLength, MinLength, NonEmptyStr, NotBlank, OneOf, Pattern, SchemaError, StartsWith, UInt8, UInt16, UInt32, UInt64, Url, Utf8, Uuid,
)
from licanius.arrow import LargeBinary, LargeUtf8, Model as ValidationModel


def model(annotation):
    return type("Scalar", (ValidationModel,), {"__annotations__": {"value": annotation}}).compile()


def code(schema, value, **options):
    errors = lc.records.read_one({'value': value}).validate(schema, coerce=options.get('coerce', False)).errors
    return errors[0].code if errors else None


def test_equal_text_keys_and_irregular_rows_preserve_diagnostics():
    class Place(ValidationModel):
        name: Annotated[str, MinLength(1)]
        city: Annotated[str, MaxByteLength(128)]

    # Distinct key objects are common after decoding records from JSON.
    name, city = (key.encode().decode() for key in ("name", "city"))
    good = {name: "name", city: "a" * 128}
    rows = [good] * 35
    rows[1] = {name: "", "other": "extra"}
    rows[2] = {city: "a" * 127 + "é", name: ""}
    rows[16] = {name: "ok", city: "a" * 127 + "\ud800"}
    rows[32] = {name: "", city: "💡" * 33}
    report = lc.records.read(rows).validate(Place.compile())
    assert [(e.row, e.code) for e in report.errors] == [
        (1, "min_length"), (1, "missing_field"), (1, "extra_field"),
        (2, "min_length"), (2, "max_byte_length"),
        (16, "invalid_unicode"),
        (32, "min_length"), (32, "max_byte_length"),
    ]
    assert report.error_count == 8


def test_reuse_text_scratch_across_fields_and_bulk_read_boundary():
    class Record(ValidationModel):
        token: Annotated[str, Pattern(r"(?:a|é|💡|\x00)+", mode="full")]
        mailbox: Annotated[str, Email()]

    values = ["", "é" * 63, "💡" * 64, "a" * 65, "\x00", "a!" + "\udfff",
              "é" * 65536, "a" * 65536, "a\n", "é", "💡" * 64 + "\ud800"]
    records, expected = [], []
    for index, token in enumerate(values * 4):
        mailbox = "a@example.com" if index % 2 else "bad"
        records.append({"token": token, "mailbox": mailbox})
        try:
            encoded = token.encode("utf-8")
        except UnicodeEncodeError:
            expected.append((index, "token", "invalid_unicode"))
        else:
            if len(encoded) > 65536:
                expected.append((index, "token", "pattern_input_too_long"))
            elif not re.fullmatch(r"(?:a|é|💡|\x00)+", token):
                expected.append((index, "token", "pattern_mismatch"))
        if mailbox == "bad":
            expected.append((index, "mailbox", "invalid_email"))

    schema = Record.compile()
    for cap in (0, 1, 100):
        budget = (
            lc.records.read([])
            .estimate_workspace(schema, options=lc.ValidationOptions(max_errors=cap, summarize=True))
            .required_bytes
        )
        report = lc.records.read(records).validate(
            schema, options=lc.ValidationOptions(max_workspace_bytes=budget, max_errors=cap, summarize=True)
        )
        assert report.workspace.managed_bytes == budget
        assert report.error_count == len(expected)
        assert [(issue.row, issue.field, issue.code) for issue in report.errors] == expected[:cap]
        assert {(g.field, g.code): g.count for g in report.failure_summary} == Counter(
            (field, code) for _, field, code in expected
        )


@pytest.mark.parametrize("text_type", [str, Utf8, LargeUtf8])
@pytest.mark.parametrize("ruled", [False, True], ids=["plain", "text-rules"])
def test_unicode_scan_preserves_diagnostics_and_workspace(text_type, ruled):
    annotation = text_type | None
    if ruled:
        annotation = Annotated[
            text_type | None, MinLength(1), MaxByteLength(256),
            StartsWith("t"), Pattern(r"t[\s\S]*x", mode="full"),
        ]
    schema = model(annotation)
    values = [None, "", "tx", "t\x00x", "wrong", "twrong", b"tx"]
    for char in ("a", "é", "中", "💡", "\ud7ff", "\ue000", "\U0010ffff", "\ud800", "\udfff"):
        values.extend("t" + char * length + "x" for length in (1, 31, 63, 64, 65, 129))
    # These strings also fail earlier rule checks if Unicode validity is skipped.
    values.extend(["wrong\ud800", "💡" * 129 + "\udfff"] * 51)

    def expected_code(value):
        if value is None:
            return None
        if type(value) is not str:
            return "type_mismatch"
        try:
            encoded = value.encode("utf-8")
        except UnicodeEncodeError:
            return "invalid_unicode"
        if ruled:
            if not value:
                return "min_length"
            if len(encoded) > 256:
                return "max_byte_length"
            if not value.startswith("t"):
                return "prefix_mismatch"
            if re.fullmatch(r"t[\s\S]*x", value) is None:
                return "pattern_mismatch"
        return None

    expected = [(index, code) for index, value in enumerate(values)
                if (code := expected_code(value)) is not None]
    counts = sorted(Counter(code for _, code in expected).items())
    rows = [{"value": value} for value in values]

    class NoPull:
        def __iter__(self):
            pytest.fail("workspace rejection must precede iteration")

    for cap in (0, 1, 100):
        estimate = lc.records.read([]).estimate_workspace(
            schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
        )
        if not ruled:
            assert dict(estimate.categories).get("text_scratch", 0) == 0
        with pytest.raises(MemoryBudgetError):
            lc.records.read(NoPull()).validate(
                schema,
                options=lc.ValidationOptions(
                    max_errors=cap, summarize=True, max_workspace_bytes=estimate.required_bytes - 1
                ),
            )
        report = lc.records.read(rows).validate(
            schema,
            options=lc.ValidationOptions(
                max_errors=cap, summarize=True, max_workspace_bytes=estimate.required_bytes
            ),
        )
        assert report.workspace.managed_bytes == estimate.required_bytes
        assert report.error_count == len(expected)
        assert report.truncated == (len(expected) > cap)
        assert [(issue.row, issue.field, issue.code) for issue in report.errors] == [
            (index, "value", code) for index, code in expected[:cap]
        ]
        assert [(item.field, item.code, item.count) for item in report.failure_summary] == [
            ("value", code, count) for code, count in counts
        ]

    valid_rows = [row for row in rows if expected_code(row["value"]) is None]
    estimate = lc.records.read([]).estimate_workspace(
        schema, operation="normalize", coerce=True, options=lc.ValidationOptions(max_errors=1, summarize=True)
    )
    with pytest.raises(MemoryBudgetError):
        lc.records.read(valid_rows).normalize(
            schema,
            coerce=True,
            options=lc.ValidationOptions(
                max_errors=1, summarize=True, max_workspace_bytes=estimate.required_bytes - 1
            ),
        )
    report, normalized = lc.records.read(valid_rows).normalize(
        schema,
        coerce=True,
        options=lc.ValidationOptions(max_errors=1, summarize=True, max_workspace_bytes=estimate.required_bytes),
    )
    assert report.valid and normalized == valid_rows and normalized is not valid_rows
    rejected, output = lc.records.read(rows).normalize(schema, coerce=True, options=lc.ValidationOptions(max_errors=1))
    assert rejected.error_count == len(expected) and output is None
    assert all(row["value"] is value for row, value in zip(rows, values, strict=True))


def test_pattern_before_general_rule_preserves_capped_diagnostics_across_rows():
    class Record(lc.ValidationModel):
        text: Annotated[str, Pattern("[a-z]+", mode="full")]
        qty: Annotated[int, lc.MultipleOf(2)]

    schema = Record.compile()
    invalid = {"text": "a" * 2048 + "!", "qty": 3}
    rows = [invalid, *({"text": "ok", "qty": 2} for _ in range(15)), invalid.copy()]
    expected = [
        (index, field, code)
        for index in (0, 16)
        for field, code in (("text", "pattern_mismatch"), ("qty", "not_multiple_of"))
    ]
    single = lc.records.read_one(invalid).validate(schema)
    assert [(e.row, e.field, e.code) for e in single.errors] == expected[:2]
    report = lc.records.read(rows).validate(schema, options=lc.ValidationOptions(max_errors=3))
    assert report.rows_examined == len(rows)
    assert report.error_count == len(expected) and report.truncated
    assert [(e.row, e.field, e.code) for e in report.errors] == expected[:3]


def test_prepared_row_rules_preserve_mixed_diagnostics_budgets_and_identity():
    class Record(ValidationModel):
        count: Annotated[UInt8, Ge(1), Le(8)]
        level: Annotated[UInt8, OneOf(2, 4)] | None
        name: Annotated[str, Pattern("ok", mode="full")]
        blob: bytes

    schema = Record.compile()
    names = ("blob", "name", "level", "count")
    raw = [bytes([value]) for value in (65, 66, 67)]
    rows = [
        {(" " + key)[1:]: value for key, value in zip(names, values, strict=True)}
        for values in ((raw[0], "ok", None, 7), (raw[1], "ok", "4", "7"), (raw[2], "bad", 3, 0))
    ]
    strict_errors = [(1, "count", "type_mismatch"), (1, "level", "type_mismatch")]
    tail_errors = [
        (2, "count", "lower_bound"), (2, "level", "not_in_set"), (2, "name", "pattern_mismatch"),
    ]

    class NoPull:
        def __iter__(self):
            pytest.fail("workspace rejection must precede iteration")

    for cap in (0, 1, 100):
        for coerce in (False, True):
            expected = tail_errors if coerce else strict_errors + tail_errors
            options = {"max_errors": cap, "summarize": True, "coerce": coerce}
            plan = lc.records.read([]).estimate_workspace(
                schema, coerce=coerce, options=lc.ValidationOptions(max_errors=cap, summarize=True)
            )
            with pytest.raises(MemoryBudgetError):
                lc.records.read(NoPull()).validate(
                    schema,
                    coerce=options["coerce"],
                    options=lc.ValidationOptions(
                        max_workspace_bytes=plan.required_bytes - 1,
                        max_errors=options["max_errors"],
                        summarize=options["summarize"],
                    ),
                )
            report = lc.records.read(iter(rows)).validate(
                schema,
                coerce=options["coerce"],
                options=lc.ValidationOptions(
                    max_workspace_bytes=plan.required_bytes,
                    max_errors=options["max_errors"],
                    summarize=options["summarize"],
                ),
            )
            assert report.workspace.managed_bytes == plan.required_bytes
            assert report.error_count == len(expected)
            assert report.truncated == (len(expected) > cap)
            assert [(issue.row, issue.field, issue.code) for issue in report.errors] == expected[:cap]
            counts = Counter((field, code) for _, field, code in expected)
            assert {(group.field, group.code): group.count for group in report.failure_summary} == counts

    options = {"max_errors": 1, "summarize": True}
    plan = lc.records.read([]).estimate_workspace(
        schema,
        operation="normalize",
        coerce=True,
        options=lc.ValidationOptions(max_errors=options["max_errors"], summarize=options["summarize"]),
    )
    source = rows[:2]
    with pytest.raises(MemoryBudgetError):
        lc.records.read(source).normalize(
            schema,
            coerce=True,
            options=lc.ValidationOptions(
                max_workspace_bytes=plan.required_bytes - 1,
                max_errors=options["max_errors"],
                summarize=options["summarize"],
            ),
        )
    report, output = lc.records.read(source).normalize(
        schema,
        coerce=True,
        options=lc.ValidationOptions(
            max_workspace_bytes=plan.required_bytes,
            max_errors=options["max_errors"],
            summarize=options["summarize"],
        ),
    )
    assert report.valid and report.workspace.managed_bytes == plan.required_bytes
    assert output[0] == source[0] and output[0] is not source[0]
    assert output[1]["count"] == 7 and output[1]["level"] == 4
    assert output[1]["name"] is source[1]["name"] and output[1]["blob"] is raw[1]
    assert source[1]["count"] == "7" and source[1]["level"] == "4"
    report, output = lc.records.read(rows).normalize(
        schema,
        coerce=True,
        options=lc.ValidationOptions(max_errors=options["max_errors"], summarize=options["summarize"]),
    )
    assert report.error_count == len(tail_errors) and output is None


@pytest.mark.parametrize("annotation", [str, Utf8, LargeUtf8, bytes, Binary, LargeBinary])
def test_exact_row_types_and_no_implicit_conversion(annotation):
    class Text(str):
        pass

    class Bytes(bytes):
        pass

    schema = model(annotation)
    text = annotation in (str, Utf8, LargeUtf8)
    good = "e\u0301💡\x00" if text else b"\x00\xff"
    wrong = [Text("hello"), Bytes(b"hello"), memoryview(b"x"), bytearray(1), 1]
    wrong.append(b"text" if text else "bytes")
    for coerce in [False, True]:
        assert code(schema, good, coerce=coerce) is None
        assert all(code(schema, value, coerce=coerce) == "type_mismatch" for value in wrong)
    if text:
        assert code(schema, "first\ud800last", coerce=True) == "invalid_unicode"
    rows = [{"value": good}]
    report, normalized = lc.records.read(rows).normalize(schema, coerce=True)
    assert report.valid and normalized == rows and normalized is not rows
    assert code(schema, None) == "null_not_allowed"
    assert code(model(annotation | None), None) is None


WHITESPACE = frozenset(map(chr, [
    9, 10, 11, 12, 13, 32, 0x85, 0xA0, 0x1680, *range(0x2000, 0x200B),
    0x2028, 0x2029, 0x202F, 0x205F, 0x3000,
]))


def independent_text(value):
    if value is None:
        return "null_not_allowed"
    utf8 = value.encode()
    if not 1 <= len(value) <= 12:
        return "min_length" if not value else "max_length"
    if not 2 <= len(utf8) <= 16:
        return "min_byte_length" if len(utf8) < 2 else "max_byte_length"
    if not set(value) - WHITESPACE:
        return "blank"
    if not value.startswith("é"):
        return "prefix_mismatch"
    if not value.endswith("!"):
        return "suffix_mismatch"
    if "éa" not in value:
        return "substring_missing"
    if not re.fullmatch(r"é[aé]+!", value):
        return "pattern_mismatch"
    return None


def test_unicode_composition_and_prefix_against_python_oracle():
    declaration = (
        MinLength(1), MaxLength(12), MinByteLength(2), MaxByteLength(16),
        NotBlank(), StartsWith("é"), EndsWith("!"), Contains("éa"),
        Pattern(r"é[aé]+!", mode="full"),
    )
    rng = random.Random(50501)
    values = [None, "", " ", "\u2029", "éa!", "e\u0301a!", "éa💡!", "éa\x00!",
              "é💡!", "éaa", "ééa!", "é" * 9, "a" * 13]
    values.extend("".join(rng.choices("éa💡! \u0301", k=rng.randrange(20))) for _ in range(300))
    expected = [(index, error) for index, value in enumerate(values) if (error := independent_text(value))]
    rows = [{"value": value} for value in values]
    for rules in (declaration, declaration[::-1]):
        schema = model(Annotated[str, *rules])
        for cap in [0, 1, 100, 1000]:
            report = lc.records.read(rows).validate(schema, options=lc.ValidationOptions(max_errors=cap, summarize=True))
            assert [(issue.row, issue.code) for issue in report.errors] == expected[:cap]
            assert report.error_count == len(expected)
            assert report.truncated == (cap < len(expected))
            assert sum(group.count for group in report.failure_summary) == len(expected)


def test_length_units_whitespace_and_empty_literals():
    assert code(model(NonEmptyStr), " ") is None
    assert code(model(NonEmptyStr), "") == "min_length"
    assert code(model(Annotated[bytes, ExactLength(2)]), b"\xff\x00") is None
    assert code(model(Annotated[str, ExactLength(1), ExactByteLength(4)]), "💡") is None
    assert code(model(Annotated[str, ExactLength(1)]), "e\u0301") == "max_length"
    blank = model(Annotated[LargeUtf8, NotBlank()])
    assert all(code(blank, ch) == "blank" for ch in WHITESPACE)
    assert all(code(blank, ch) is None for ch in ["\u200b", "\ufeff", "\x1c", "\u0301"])
    empty = model(Annotated[str, StartsWith(""), EndsWith(""), Contains("")])
    assert code(empty, "") is None
    overlap = model(Annotated[str, Contains("ababaca")])
    assert code(overlap, "xababababaca") is None
    assert code(overlap, "xabababababa") == "substring_missing"


@pytest.mark.parametrize("annotation", [
    Annotated[bytes, MaxByteLength(10)], Annotated[int, NotBlank()],
    Annotated[str, MinLength(True)], Annotated[str, MinLength(-1)],
    Annotated[str, MaxLength(2**63)], Annotated[str, ExactLength(2), MaxLength(1)],
    Annotated[str, ExactLength(3), ExactByteLength(2)],
    Annotated[str, ExactLength(1), ExactByteLength(5)],
    Annotated[str, NotBlank(), MaxByteLength(0)], Annotated[str, Email(), Url()],
    Annotated[str, Contains("a"), Contains("b")], Annotated[str, Contains("💡" * 1025)],
    Annotated[str, Pattern("a", mode="match")], Annotated[str, Pattern(r"(?=a)")],
    Annotated[str, Pattern(r"(a)\1")], Annotated[str, Pattern(r"(?-u:.)")],
    Annotated[str, Pattern("a{999999}")], Annotated[str, Pattern("(" * 70 + "a" + ")" * 70)],
    Annotated[str, Pattern("x" * 4097)], Annotated[bytes, Contains("a")],
    Annotated[str, OneOf("allowed", "allowed")], Annotated[Float64, OneOf(-0.0, 0.0)],
    Annotated[Float32, OneOf(0.1)], Annotated[Float64, OneOf(1)],
    Annotated[UInt8, OneOf(256)], Annotated[UInt8, OneOf(True)],
    Annotated[bool, OneOf(1)], Annotated[str, OneOf("\udc00")],
    Annotated[bytes, OneOf(b"x" * 4097)], Annotated[int, OneOf()],
    Annotated[int, OneOf(*range(4097))],
])
def test_schema_rejections_are_bounded(annotation):
    with pytest.raises(SchemaError) as exc:
        model(annotation)
    assert len(str(exc.value).encode()) <= 1024


@pytest.mark.parametrize(("expr", "mode", "value", "valid"), [
    ("a|bc", "full", "bc", True), ("a|bc", "full", "ab", False),
    ("a|bc", "search", "zabc", True), ("a", "full", "a\n", False),
    ("(?m)^a$", "full", "a\nb", False), ("(?m)^a$", "search", "z\na\nz", True),
    (r"\b\p{Greek}+\b", "search", "x αβ z", True),
    (r"\b\p{Greek}+\b", "search", "xαβz", False),
    (r"\p{Greek}+", "full", "αβ", True), ("", "search", "é", True),
    ("", "full", "é", False), ("", "full", "", True),
    ("(?x)a # comment", "full", "a", True), ("(?s:.)", "full", "\n", True),
    ("[a&&b]", "search", "", False), (r"\x00", "search", "é\x00a", True),
    (r"a.*?a", "full", "aaaaa", True),
])
def test_regex_dialect(expr, mode, value, valid):
    schema = model(Annotated[str, Pattern(expr, mode=mode)])
    assert (code(schema, value) is None) == valid


def test_regex_matcher_limit_uses_final_nfa_size():
    schema = model(Annotated[str, Pattern(r"a{32768}", mode="full")])
    assert code(schema, "a" * 32768) is None
    with pytest.raises(SchemaError, match="compiled regular expression exceeds its size limit"):
        model(Annotated[str, Pattern(r"a{50000}", mode="full")])


def test_optional_regex_tables_preserve_aggregate_schema_admission():
    allowed = tuple("a" * 3898 + f"{i:02d}" for i in range(64))
    member = Annotated[str, Pattern(r"a+[0-9]{2}", mode="full"), OneOf(*allowed)]
    plain = Annotated[str, Pattern(r"[a-z][a-z0-9_]*", mode="full")]

    def compile_schema(size):
        annotations = {**{f"member{i}": member for i in range(size)},
                       **{f"plain{i}": plain for i in range(128)}}
        return type("LargeSchema", (ValidationModel,), {"__annotations__": annotations}).compile()

    schema = compile_schema(32)
    from licanius_records._provider import _plan

    native = _plan(schema._wire('direct').description, None)
    assert 7 * 1024**2 < native.prepared_scalar_bytes <= 8 * 1024**2
    with pytest.raises(SchemaError, match="schema size limit"):
        compile_schema(34)


def test_regex_resource_boundary_precedence_and_preflight():
    schema = model(Annotated[str, Pattern(r"(a+)+z", mode="full")])
    assert code(schema, "a" * 65534 + "z") is None
    assert code(schema, "a" * 65535 + "z") is None
    assert code(schema, "a" * 65536 + "z") == "pattern_input_too_long"
    assert code(schema, "a" * 65536) == "pattern_mismatch"
    assert code(schema, "é" * 32768 + "\ud800") == "invalid_unicode"
    assert code(model(Annotated[str, MaxLength(5), Pattern("x")]), "a" * 65537) == "max_length"
    assert code(model(Annotated[str, Pattern("a" * 4096, mode="full")]), "a" * 4096) is None

    class NoPull:
        def __iter__(self):
            pytest.fail("workspace rejection must precede iteration")

    for operation, coerce in (("validate", False), ("normalize", True)):
        plan = lc.records.read([]).estimate_workspace(
            schema,
            operation=operation,
            coerce=coerce,
            options=lc.ValidationOptions(max_errors=1, summarize=True),
        )
        assert dict(plan.categories)["text_scratch"] >= 65536
        if operation == "validate":
            with pytest.raises(MemoryBudgetError):
                lc.records.read(NoPull()).validate(
                    schema,
                    options=lc.ValidationOptions(
                        max_errors=1, summarize=True, max_workspace_bytes=plan.required_bytes - 1
                    ),
                )
            report = lc.records.read([{"value": "az"}]).validate(
                schema,
                options=lc.ValidationOptions(
                    max_errors=1, summarize=True, max_workspace_bytes=plan.required_bytes
                ),
            )
            assert report.valid and report.workspace.managed_bytes == plan.required_bytes
        else:
            rows = [{"value": "az"}]
            with pytest.raises(MemoryBudgetError):
                lc.records.read(rows).normalize(
                    schema,
                    coerce=True,
                    options=lc.ValidationOptions(
                        max_errors=1, summarize=True, max_workspace_bytes=plan.required_bytes - 1
                    ),
                )
            assert (
                lc.records.read(rows).normalize(
                    schema,
                    coerce=True,
                    options=lc.ValidationOptions(
                        max_errors=1, summarize=True, max_workspace_bytes=plan.required_bytes
                    ),
                )[1]
                == rows
            )


class State(StrEnum):
    ACTIVE = "active"
    ALIAS = "active"
    READY = "ready"

    @classmethod
    def _missing_(cls, value):
        pytest.fail("validation should never construct an enum")


class Number(IntEnum):
    ONE = 1
    TWO = 2


def test_enum_snapshot_numeric_precedence_and_value_sharing():
    class Mixed(ValidationModel):
        number: Annotated[UInt8, Ge(1), OneOf.from_enum(Number)]
        text: Annotated[str, OneOf.from_enum(State), OneOf("ready", "active")]
        raw: Annotated[bytes, OneOf(b"a", b"b")]

    schema = Mixed.compile()
    text = "".join(["ac", "tive"])
    raw = bytes([97])
    row = {"number": "1", "text": text, "raw": raw}
    report, output = lc.records.read([row]).normalize(schema, coerce=True)
    assert report.valid and output[0] == {"number": 1, "text": "active", "raw": b"a"}
    assert output[0]["text"] is text and output[0]["raw"] is raw
    invalid = {"number": "0", "text": State.ACTIVE, "raw": b"bad"}
    report, output = lc.records.read([row, invalid]).normalize(
        schema, coerce=True, options=lc.ValidationOptions(summarize=True)
    )
    assert output is None and row["number"] == "1"
    assert [error.code for error in report.errors] == ["lower_bound", "type_mismatch", "not_in_set"]
    assert code(model(Annotated[UInt8, OneOf.from_enum(Number)]), Number.ONE) == "type_mismatch"

    class Bits(Flag):
        ONE = 1

    class Empty(Enum):
        pass

    for enum_type in (Bits, Empty, str):
        with pytest.raises(SchemaError):
            model(Annotated[UInt8, OneOf.from_enum(enum_type)])


def test_enum_members_can_store_values_in_slots():
    class Slotted(Enum):
        __slots__ = ("_value_",)
        FIRST = 1
        ALIAS = 1
        SECOND = 2

        @property
        def value(self):
            pytest.fail("compilation should read the stored value")

    schema = model(Annotated[int, OneOf.from_enum(Slotted)])
    assert code(schema, 1) is None
    assert code(schema, 2) is None
    assert code(schema, 3) == "not_in_set"


@pytest.mark.parametrize(("annotation", "members", "candidate"), [
    *[(kind, (0, 2), (0, 1, 2)) for kind in (UInt8, UInt16, UInt32, UInt64, Int8, Int16, Int32, Int64)],
    (Float32, (-0.0, 0.5), (0.0, 0.25, 0.5)), (Float64, (-0.0, 0.5), (0.0, 0.25, 0.5)),
    (Bool, (False,), (False, True)), (str, ("", "é"), ("", "e\u0301", "é")),
    (bytes, (b"", b"\xff"), (b"", b"\x00", b"\xff")),
])
def test_membership_matches_independent_linear_lookup(annotation, members, candidate):
    schema = model(Annotated[annotation, OneOf(*members)])
    for value in candidate:
        assert (code(schema, value) is None) == any(value == member for member in members)


@pytest.mark.parametrize(("rule", "accepted", "rejected", "expected"), [
    (Email(), ["a.b+tag@EXAMPLE.com", "Joe!@a-b.co", "x" * 64 + "@x.co"],
     ["x" * 65 + "@x.co", "a..b@x.co", "é@x.co", "a@localhost", "a@-x.co",
      "a@x.99", "a@x.co.", '"a"@x.co', "a@[127.0.0.1]", "a@x.co\n"], "invalid_email"),
    (Url(), ["HTTP://localhost", "https://127.0.0.1:65535/p%20a?x=/??#q?",
             "https://X.Org:00080?#", "https://x/" + "a" * (8192 - 10)],
     ["https://127.00.0.1", "https://256.0.0.1", "https://x:65536", "https://x:0",
      "https://x:000000", "https://[::1]", "https://a@x", "https://é.fr",
      "https://x/%zz", "https://x/%0", "https://x/a#b#c", "https://x/\\",
      "https://x/" + "a" * (8193 - 10), "//x", "file://x"], "invalid_url"),
    (Uuid(), ["00000000-0000-0000-0000-000000000000", "FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF"],
     ["0" * 32, "{00000000-0000-0000-0000-000000000000}",
      "G0000000-0000-0000-0000-000000000000", "00000000-0000-0000-0000-000000000000\n"], "invalid_uuid"),
])
def test_offline_format_corpus(rule, accepted, rejected, expected, monkeypatch):
    def forbid_network(*args, **kwargs):
        pytest.fail("format validation must run offline")

    monkeypatch.setattr(socket, "getaddrinfo", forbid_network)
    monkeypatch.setattr(socket, "socket", forbid_network)
    schema = model(Annotated[str | None, rule])
    assert code(schema, None) is None
    for value in accepted:
        rows = [{"value": value}]
        report, normalized = lc.records.read(rows).normalize(schema, coerce=True)
        assert report.valid and normalized == rows and normalized is not rows
    assert all(code(schema, value) == expected for value in [*rejected, ""])
    with pytest.raises(Exception) as caught:
        lc.records.read_one({'value': 'hidden-input-value'}).validate(schema).raise_for_errors()
    assert "hidden-input-value" not in str(caught.value)


def test_membership_payload_limits_and_aggregate_rule_admission():
    members = tuple(f"{i:02d}" + "x" * 4094 for i in range(64))
    sized = model(Annotated[str, OneOf(*members)])
    assert code(sized, members[-1]) is None
    with pytest.raises(SchemaError, match="payload limit"):
        model(Annotated[str, OneOf(*members, "y")])

    rule = StartsWith("x" * 4096)
    # Reusing the same object still counts each declaration before deduplication.
    assert code(model(Annotated[str, *((rule,) * 2000)]), "x" * 4096) is None
    with pytest.raises(SchemaError, match="size limit"):
        model(Annotated[str, *((rule,) * 2050)])


def test_wide_schema_charges_the_full_native_declaration_table():
    annotations = {f"field_{i}": int for i in range(60_000)}
    annotations["ruled"] = Annotated[int, OneOf(1)]
    wide = type("Wide", (ValidationModel,), {"__annotations__": annotations})
    with pytest.raises(SchemaError, match="scalar rule declarations exceed the schema size limit"):
        wide.compile()
