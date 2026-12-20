"""Python-only Phase 0.8 acceptance, also run on wheels without PyArrow."""


from collections import Counter
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from decimal import Decimal, Inexact, InvalidOperation, localcontext
import pickle
from random import Random
from typing import Annotated

import pytest

import licanius as lc
import licanius.arrow as lca


def schema_for(annotation):
    model = type("ExactScalar", (lca.Model,), {"__annotations__": {"value": annotation}})
    return model.compile()


def codes(report):
    return [(issue.row, issue.code, issue.component) for issue in report.errors]


def test_exact_rule_inputs_share_the_native_schema_budget():
    # Include unruled slots in both declaration tables. With 20,000 fields
    # each table fits separately, but the two together exceed 8 MiB.
    def wide(count, exact, scalar=int):
        annotations = {f"field_{i}": int for i in range(count - 2)}
        annotations.update(exact=exact, scalar=scalar)
        return type("Wide", (lca.Model,), {"__annotations__": annotations})

    scalar = Annotated[int, lc.OneOf(1)]
    wide(20_000, date).compile()
    wide(20_000, int, scalar).compile()
    with pytest.raises(lc.SchemaError, match="declarations exceed the schema size limit"):
        wide(20_000, date, scalar).compile()
    with pytest.raises(lc.SchemaError, match="declarations exceed the schema size limit"):
        wide(60_001, Annotated[date, lc.OneOf(lc.Ticks(1))]).compile()


def test_exact_declaration_budget_includes_member_strings():
    # On the supported 64-bit targets the table leaves about 200 KiB.
    # The 4,096 String slots fit, while their 76-digit operands do not.
    annotations = {f"field_{i}": int for i in range(31_000)}

    def compile_with_members(start):
        members = lc.OneOf(*(lc.Coefficient(start + i) for i in range(4096)))
        fields = dict(annotations, amount=Annotated[Decimal, lca.Decimal256(76, 0), members])
        return type("Wide", (lca.Model,), {"__annotations__": fields}).compile()

    compile_with_members(0)
    with pytest.raises(lc.SchemaError, match="declarations exceed the schema size limit"):
        compile_with_members(10**75)


@pytest.mark.parametrize(
    "base, marker, rule",
    [
        (time, lc.Time32("us"), lc.Ge(lc.Ticks(0))),
        (datetime, lc.Timestamp("m"), lc.Ge(lc.Ticks(0))),
        (datetime, lc.Timestamp("s", timezone=""), lc.Ge(lc.Ticks(0))),
        (datetime, lc.Timestamp("s", timezone="x" * 1025), lc.Ge(lc.Ticks(0))),
        (datetime, lc.Timestamp("s", timezone="é" * 513), lc.Ge(lc.Ticks(0))),
        (datetime, lc.Timestamp("s", timezone="bad\0label"), lc.Ge(lc.Ticks(0))),
        (datetime, lc.Timestamp("s", timezone="\ud800"), lc.Ge(lc.Ticks(0))),
        (datetime, lc.Duration("s"), lc.Ge(lc.Ticks(0))),
        (time, lc.Time64("ms"), lc.Ge(lc.Ticks(0))),
        (Decimal, lca.Decimal32(0, 2), lc.Eq(lc.Coefficient(0))),
        (Decimal, lca.Decimal64(True, 2), lc.Eq(lc.Coefficient(0))),
        (Decimal, lca.Decimal128(39, 2), lc.Eq(lc.Coefficient(0))),
        (Decimal, lca.Decimal256(1, 1 << 31), lc.Eq(lc.Coefficient(0))),
        (Decimal, lca.Decimal256(2, 0), lc.Eq(lc.Ticks(0))),
        (Decimal, lca.Decimal256(2, 0), lc.Eq(lc.Coefficient(100))),
        (Decimal, lca.Decimal256(2, 0), lc.MultipleOf(lc.Coefficient(0))),
        (Decimal, lca.Decimal256(2, 0), lc.MultipleOf(lc.Coefficient(-1))),
        (Decimal, lca.Decimal256(2, 0), lc.OneOf(lc.Coefficient(1), lc.Coefficient(True))),
        (Decimal, lca.Decimal32(2, 0), lca.Dictionary(lc.Int8)),
        (Decimal, lca.Decimal32(2, 0), lca.RunEndEncoded(lc.Int32)),
        (Decimal, lca.Decimal32(2, 0), lc.MinLength(0)),
        (int, lc.Timestamp("ns"), lc.Ge(lc.Ticks(0))),
    ],
)
def test_declaration_parameters(base, marker, rule):
    with pytest.raises(lc.SchemaError):
        schema_for(Annotated[base, marker, rule])


@pytest.mark.parametrize("annotation", [
    time, datetime, timedelta, Decimal, lc.Timestamp, lca.Decimal128,
    Annotated[datetime, lc.Timestamp("ns"), lc.Timestamp("ns")],
    Annotated[date, lc.MultipleOf(lc.Ticks(1))],
    Annotated[lc.Date64, lc.OneOf(lc.Ticks(1))],
    Annotated[lc.Date64, lc.Gt(lc.Ticks(0)), lc.Lt(lc.Ticks(86_400_000))],
    Annotated[lc.Date32, lc.Gt(lc.Ticks((1 << 31) - 1))],
    Annotated[time, lc.Time32("s"), lc.Le(lc.Ticks(86_400))],
    Annotated[timedelta, lc.Duration("ns"), lc.Eq(lc.Ticks(5)), lc.MultipleOf(lc.Ticks(2))],
    Annotated[lc.YearMonthInterval, lc.Ge(lc.YearMonthInterval(0))],
    Annotated[lc.DayTimeInterval, lc.Component("months", lc.Ge(0))],
    Annotated[lc.DayTimeInterval, lc.Component("days", lc.Ge(lc.Ticks(0)))],
    Annotated[lc.DayTimeInterval, lc.Eq(lc.DayTimeInterval(1 << 31, 0))],
    Annotated[lc.YearMonthInterval, lc.Eq(lc.YearMonthInterval(5)),
              lc.Component("months", lc.Eq(6))],
    Annotated[lc.DayTimeInterval, lc.Component("milliseconds", lc.MultipleOf(2)),
              lc.Eq(lc.DayTimeInterval(0, 3))],
    Annotated[lc.MonthDayNanoInterval, lc.Eq(lc.MonthDayNanoInterval(0, 0, -1)),
              lc.Component("nanoseconds", lc.OneOf(0, 1))],
    Annotated[int, lc.Component("months", lc.Ge(0))],
])
def test_unsupported_rules_and_empty_lattice(annotation):
    with pytest.raises(lc.SchemaError):
        schema_for(annotation)


@pytest.mark.parametrize("base, constraint, member_rule, other, admitted, value", [
    (Annotated[Decimal, lca.Decimal128(8, 2)], lc.Eq(lc.Coefficient(120)), lc.OneOf,
     lc.Coefficient(121), lc.Coefficient(120), Decimal("1.20")),
    (date, lc.Range(lc.Ticks(0), lc.Ticks(0)), lc.OneOf,
     lc.Ticks(1), lc.Ticks(0), date(1970, 1, 1)),
    (lc.DayTimeInterval, lc.Eq(lc.DayTimeInterval(0, 0)), lc.OneOf,
     lc.DayTimeInterval(1, 0), lc.DayTimeInterval(0, 0), lc.DayTimeInterval(0, 0)),
    (lc.DayTimeInterval, lc.Component("days", lc.Eq(0)),
     lambda *members: lc.Component("days", lc.OneOf(*members)),
     1, 0, lc.DayTimeInterval(0, 0)),
])
def test_exact_singleton_must_be_in_one_of(base, constraint, member_rule, other, admitted, value):
    accepted = schema_for(Annotated[base, constraint, member_rule(other, admitted)])
    assert lc.records.read_one({'value': value}).validate(accepted).valid
    excludes = member_rule(other)
    for metadata in ((constraint, excludes), (excludes, constraint)):
        with pytest.raises(lc.SchemaError, match="conflicts with OneOf"):
            schema_for(Annotated[base, *metadata])


@pytest.mark.parametrize("kind, singleton, other, constraints", [
    (lc.YearMonthInterval, lc.YearMonthInterval(5), lc.YearMonthInterval(6), (
        lc.Component("months", lc.Eq(5)),
    )),
    (lc.DayTimeInterval, lc.DayTimeInterval(-1, 2), lc.DayTimeInterval(-1, 3), (
        lc.Component("milliseconds", lc.Range(2, 2)),
        lc.Component("days", lc.Eq(-1)),
    )),
    (lc.MonthDayNanoInterval, lc.MonthDayNanoInterval(-(1 << 31), 0, (1 << 63) - 1),
     lc.MonthDayNanoInterval(-(1 << 31), 1, (1 << 63) - 1), (
        lc.Component("months", lc.Le(-(1 << 31))),
        lc.Component("days", lc.Eq(0)),
        lc.Component("nanoseconds", lc.Ge((1 << 63) - 1)),
    )),
])
def test_whole_interval_rules_exclude_fixed_components(kind, singleton, other, constraints):
    schema = schema_for(Annotated[kind, *constraints, lc.OneOf(other, singleton)])
    assert lc.records.read_one({'value': singleton}).validate(schema).valid
    for rule, label in ((lc.Ne(singleton), "Ne"), (lc.OneOf(other), "OneOf")):
        for metadata in ((*constraints, rule), (rule, *constraints)):
            with pytest.raises(lc.SchemaError, match=f"whole-interval {label} excludes the only tuple"):
                schema_for(Annotated[kind, *metadata])


@pytest.mark.parametrize(("interval", "components"), [
    (lc.DayTimeInterval, [(0, True), (2**31, 0), (2**31, True), (True, 2**31)]),
    (lc.MonthDayNanoInterval, [(0, 0, "x"), (0, 0, 2**63), (2**31, 0, "x"), (False, 0, 2**63)]),
])
def test_interval_component_types_take_precedence_over_overflow(interval, components):
    class Flat(lca.Model):
        value: interval

    class Nested(lca.Model):
        values: list[Flat]

    rows = [{"value": interval(*parts)} for parts in components]
    expected = ["type_mismatch", "out_of_range", "type_mismatch", "type_mismatch"]

    for model, batch in ((Flat, rows), (Nested, [{"values": rows}])):
        schema = model.compile()

        def check(report, cap):
            assert report.error_count == 4
            assert [issue.code for issue in report.errors] == expected[:cap]
            assert all(issue.component is None for issue in report.errors)
            assert [(entry.code, entry.count) for entry in report.failure_summary] == [
                ("out_of_range", 1),
                ("type_mismatch", 3),
            ]
            if model is Nested:
                assert [issue.path for issue in report.errors] == [
                    ("values", index, "value") for index in range(min(cap, len(rows)))
                ]

        for cap in (0, 1, 10):
            check(
                lc.records.read(batch).validate(
                    schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
                ),
                cap,
            )
            report, output = lc.records.read(batch).normalize(
                schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=cap, summarize=True)
            )
            check(report, cap)
            assert output is None


def test_whole_interval_ne_with_unconstrained_component():
    excluded = lc.DayTimeInterval(5, 0)
    schema = schema_for(Annotated[
        lc.DayTimeInterval, lc.Component("days", lc.Eq(5)), lc.Ne(excluded),
    ])
    report = lc.records.read([{'value': excluded}, {'value': lc.DayTimeInterval(5, 1)}]).validate(schema)
    assert codes(report) == [(0, "forbidden_value", None)]


def test_whole_interval_one_of_with_unconstrained_component():
    schema = schema_for(Annotated[
        lc.DayTimeInterval, lc.Component("days", lc.Eq(5)), lc.OneOf(lc.DayTimeInterval(5, 1)),
    ])
    report = lc.records.read([{'value': lc.DayTimeInterval(5, 0)}, {'value': lc.DayTimeInterval(5, 1)}]).validate(schema)
    assert codes(report) == [(0, "not_in_set", None)]


def test_date_calendar_and_representations():
    # Apply a one-value rule using the stdlib ordinal as an independent
    # check on the native Gregorian arithmetic.
    dates = (date.min, date(1900, 3, 1), date(1969, 12, 31), date(1970, 1, 1),
             date(2000, 2, 29), date.max)
    for value in dates:
        days = value.toordinal() - 719163
        for dtype, factor in ((date, 1), (lc.Date32, 1), (lc.Date64, 86_400_000)):
            schema = schema_for(Annotated[dtype, lc.Eq(lc.Ticks(days * factor))])
            assert lc.records.read_one({'value': value}).validate(schema).valid
            assert codes(lc.records.read_one({'value': datetime.combine(value, time())}).validate(schema)) == [
                (0, "type_mismatch", None),
            ]
    with pytest.raises(ValueError):
        date(1900, 2, 29)


@pytest.mark.parametrize("annotation, constructor, state", [
    (date, date, bytes.fromhex("00000101")),  # year zero
    (lc.Date64, date, bytes.fromhex("27100101")),  # year 10000
    (date, date, bytes.fromhex("07e80100")),  # day zero
    (date, date, bytes.fromhex("076c021d")),  # 1900-02-29
    (Annotated[datetime, lc.Timestamp("s")], datetime,
     bytes.fromhex("07e8021e000000000000")),  # 2024-02-30
    (Annotated[datetime, lc.Timestamp("s")], datetime,
     bytes.fromhex("07e80101180000000000")),  # hour 24
    (Annotated[time, lc.Time32("s")], time, bytes.fromhex("014600000000")),  # minute 70
    (Annotated[time, lc.Time64("ns")], time, bytes.fromhex("00003c000000")),  # second 60
    (Annotated[time, lc.Time32("s")], time, bytes.fromhex("0000000f4241")),  # 1000001 µs
])
def test_temporal_components_from_serialized_state(annotation, constructor, state):
    try:
        value = constructor(state)
    except (TypeError, ValueError):
        pytest.skip("interpreter rejects this malformed serialized state")
    row = {"value": value}
    schema = schema_for(annotation)
    expected = [(0, "out_of_range", None)]
    assert codes(lc.records.read_one(row).validate(schema)) == expected
    report, output = lc.records.read([row]).normalize(schema, coerce=True, names='alias')
    assert codes(report) == expected and output is None


class ExplodingZone(tzinfo):
    def utcoffset(self, dt):
        pytest.fail("tzinfo callback was invoked")

    def dst(self, dt):
        pytest.fail("tzinfo callback was invoked")


def test_temporal_strict_unit_zone_and_overflow_policy():
    epoch = datetime(1970, 1, 1)
    prior = epoch - timedelta(microseconds=1)
    nano = schema_for(Annotated[datetime, lc.Timestamp("ns"), lc.Eq(lc.Ticks(-1000))])
    assert lc.records.read_one({"value": prior}).validate(nano).valid
    assert codes(
        lc.records.read(
            [
                {"value": datetime.min},
                {"value": datetime.max},
                {"value": prior.replace(tzinfo=ExplodingZone())},
                {"value": prior.replace(fold=1)},
            ]
        ).validate(nano)
    ) == [
        (0, "out_of_range", None),
        (1, "out_of_range", None),
        (2, "type_mismatch", None),
        (3, "type_mismatch", None),
    ]
    utc = schema_for(Annotated[datetime, lc.Timestamp("ns", timezone="UTC")])
    assert lc.records.read_one({'value': prior.replace(tzinfo=timezone.utc)}).validate(utc).valid
    assert codes(lc.records.read_one({'value': prior}).validate(utc)) == [(0, "type_mismatch", None)]

    for unit, expected in (("s", "precision_loss"), ("ms", "precision_loss"), ("us", None), ("ns", None)):
        marker = lc.Time32(unit) if unit in ("s", "ms") else lc.Time64(unit)
        for representation, declaration, value in (
            (time, marker, time(23, 59, 59, 999999)),
            (datetime, lc.Timestamp(unit), prior),
            (timedelta, lc.Duration(unit), timedelta(microseconds=-1)),
        ):
            schema = schema_for(Annotated[representation, declaration])
            report = lc.records.read_one({'value': value}).validate(schema, coerce=True)
            assert codes(report) == ([] if expected is None else [(0, expected, None)])
            assert codes(lc.records.read([{'value': '0'}, {'value': 0}]).validate(schema, coerce=True)) == [
                (0, "invalid_token" if representation is datetime else "type_mismatch", None),
                (1, "type_mismatch", None),
            ]
    duration = schema_for(Annotated[timedelta, lc.Duration("us"), lc.MultipleOf(lc.Ticks(5))])
    assert lc.records.read([{'value': timedelta(microseconds=i)} for i in (-5, 0, 5)]).validate(duration).valid
    assert codes(lc.records.read_one({'value': timedelta(microseconds=-6)}).validate(duration)) == [
        (0, "not_multiple_of", None),
    ]
    assert codes(lc.records.read_one({'value': timedelta.max}).validate(duration)) == [(0, "out_of_range", None)]
    clock = schema_for(Annotated[time, lc.Time64("ns")])
    for value in (time(tzinfo=ExplodingZone()), time(fold=1)):
        assert codes(lc.records.read_one({'value': value}).validate(clock)) == [(0, "type_mismatch", None)]


@pytest.mark.parametrize("scale", [-(1 << 31), -129, -2, 0, 2, 3, 128, (1 << 31) - 1])
def test_decimal_quantum_and_precision_ignore_context(scale):
    schema = schema_for(Annotated[Decimal, lca.Decimal256(2, scale), lc.MultipleOf(lc.Coefficient(3))])
    with localcontext() as context:
        context.prec = 1
        context.Emax = 1
        context.Emin = -1
        context.traps[InvalidOperation] = context.traps[Inexact] = True
        rows = [{"value": value} for value in (
            Decimal((0, (1, 2), -scale)), Decimal((1, (9, 9), -scale)),
            Decimal((1, (0,), -scale)), Decimal((0, (1, 1), -scale)),
            Decimal((0, (1, 0, 0), -scale)), Decimal((0, (1,), -scale + 1)),
            Decimal("NaN"), Decimal("sNaN"), Decimal("-Infinity"),
            Decimal((0, (7,) * 20_000, -scale)),
        )]
        assert codes(lc.records.read(rows).validate(schema, coerce=True)) == [
            (3, "not_multiple_of", None), (4, "out_of_range", None), (5, "type_mismatch", None),
            (6, "non_finite", None), (7, "non_finite", None), (8, "non_finite", None),
            (9, "out_of_range", None),
        ]


def test_component_precedence_path_summary_and_pickle():
    class Period(lca.Model):
        value: Annotated[
            lc.DayTimeInterval, lc.Component("milliseconds", lc.Ge(0)), lc.Component("days", lc.Ge(0)),
        ]

    rows = [{"value": lc.DayTimeInterval(*parts)} for parts in ((-1, 0), (0, -1), (-1, -1))]
    expected = [(0, "lower_bound", "days"), (1, "lower_bound", "milliseconds"),
                (2, "lower_bound", "days")]
    schema = Period.compile()
    for cap in (0, 1, 100, 200):
        report = lc.records.read(iter(rows)).validate(
            schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
        )
        assert report.error_count == 3 and codes(report) == expected[:cap]
        assert [(count.code, count.count) for count in report.failure_summary] == [("lower_bound", 3)]
        plan = lc.records.read([]).estimate_workspace(
            schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
        )
        assert (
            report.workspace.managed_bytes
            == plan.required_bytes
            == sum(dict(report.workspace.categories).values())
        )
        assert pickle.loads(pickle.dumps(report)) == report

    class Calendar(lca.Model):
        periods: list[Period]

    issue, = lc.records.read_one({'periods': [rows[1]]}).validate(Calendar.compile()).errors
    assert (issue.path, issue.component) == (("periods", 0, "value"), "milliseconds")
    assert pickle.loads(pickle.dumps(issue)) == issue

    whole = schema_for(Annotated[
        lc.DayTimeInterval, lc.Eq(lc.DayTimeInterval(0, 86_399_999)), lc.Component("days", lc.Le(0)),
    ])
    assert lc.records.read_one({'value': lc.DayTimeInterval(0, 86399999)}).validate(whole).valid
    assert codes(lc.records.read_one({'value': lc.DayTimeInterval(1, -1)}).validate(whole)) == [
        (0, "not_equal", None),
    ]


def test_routes_preflight_and_normalization_is_atomic():
    class Ledger(lca.Model):
        posted: Annotated[date, lc.Alias("posted at")]
        amount: Annotated[Decimal, lca.Decimal32(5, 2)]
        count: int

    class Untouched:
        def __iter__(self):
            pytest.fail("source iterated before preflight")

    schema = Ledger.compile()
    class ArrowOnly(lca.Model):
        value: Annotated[datetime, lc.Timestamp("s", timezone="+00:00")]

    for exact in (schema, ArrowOnly.compile()):
        assert lc.json.read(b'[]').validate(exact).valid
        assert isinstance(lc.json.read(b"[]").estimate_workspace(exact), lc.WorkspaceEstimate)
    arrow_only = ArrowOnly.compile()
    report, output = lc.json.read(b'[]').normalize(arrow_only, coerce=True, names='alias')
    assert report.valid and output == []
    report, output = lc.json.read(b'[{"value":"2026-12-20T12:00:00Z"}]').normalize(arrow_only, coerce=True)
    assert output is None and report.errors[0].code == "type_mismatch"
    assert lc.json.read(b'[]').normalize(schema, coerce=True, names='alias')[1] == []
    assert lc.records.read(Untouched()).validate(arrow_only).unsupported.feature == "record_timestamp_timezone"
    report, output = lc.records.read([]).normalize(arrow_only, coerce=True, names='alias')
    assert report.status == "unsupported" and output is None
    plan = lc.records.read([]).estimate_workspace(schema, operation='normalize', coerce=True)
    with pytest.raises(lc.MemoryBudgetError) as short:
        lc.records.read([]).normalize(
            schema,
            coerce=True,
            names="alias",
            options=lc.ValidationOptions(max_workspace_bytes=plan.required_bytes - 1),
        )
    assert short.value.required_bytes == plan.required_bytes
    first = {"posted at": date(2020, 1, 1), "amount": Decimal("1.20"), "count": "4"}
    rows = [first, {**first, "count": 4}]
    report, output = lc.records.read(rows).normalize(
        schema,
        coerce=True,
        names="alias",
        options=lc.ValidationOptions(max_workspace_bytes=plan.required_bytes),
    )
    assert report.valid and output[0]["count"] == 4
    assert output[0]["posted at"] == first["posted at"]
    assert output[0]["amount"] == first["amount"]
    assert output[1] == rows[1] and output[1] is not rows[1] and first["count"] == "4"
    report, output = lc.records.read([first, {**first, "amount": Decimal("1.2")}]).normalize(
        schema, coerce=True, names="alias"
    )
    assert output is None and codes(report) == [(1, "type_mismatch", None)]


def test_wide_scalar_row_uses_single_byte_finding_slots():
    fields = {f"col_{i}": int for i in range(128)}
    model = type("WideLegacyRow", (lca.Model,), {"__annotations__": fields})
    schema = model.compile()
    row = dict.fromkeys(fields, 0)
    row["col_50"] = "invalid"
    del row["col_100"]
    estimate = lc.records.read([]).estimate_workspace(
        schema, options=lc.ValidationOptions(max_errors=2, summarize=True)
    )
    report = lc.records.read([row]).validate(
        schema,
        options=lc.ValidationOptions(max_errors=2, summarize=True, max_workspace_bytes=estimate.required_bytes),
    )
    assert dict(report.workspace.categories)["row_field_slots"] == len(fields)
    assert report.workspace.managed_bytes == estimate.required_bytes
    assert [(error.field, error.code) for error in report.errors] == [
        ("col_50", "type_mismatch"), ("col_100", "missing_field"),
    ]


def decimal_value(coefficient, scale):
    digits = tuple(map(int, str(abs(coefficient))))
    return Decimal((int(coefficient < 0), digits, -scale))


@pytest.mark.parametrize("layout,maximum", [
    (lca.Decimal32, 9), (lca.Decimal64, 18), (lca.Decimal128, 38), (lca.Decimal256, 76),
])
@pytest.mark.parametrize("scale", [-(1 << 31), -1, 0, 1, 2, 6, 7, (1 << 31) - 1])
@pytest.mark.parametrize("step", [None, 5])
def test_decimal_row_predicates_match_integer_oracle(layout, maximum, scale, step):
    class DecimalSubclass(Decimal):
        pass

    rng = Random(8101)
    for precision in (1, rng.randrange(2, maximum), maximum):
        limit = 10**precision
        rules = () if step is None else (lc.MultipleOf(lc.Coefficient(step)),)
        schema = schema_for(Annotated[Decimal, layout(precision, scale), *rules])
        coefficients = [
            0, 1, -1, 5, -5, 10, -10, limit - 1, 1 - limit, limit, -limit,
            *(rng.randrange(-limit, limit) for _ in range(13)),
            *([limit, -limit] * 55),
        ]
        values = [decimal_value(coefficient, scale) for coefficient in coefficients]
        expected = [
            (i, "out_of_range" if abs(c) >= limit else "not_multiple_of", None)
            for i, c in enumerate(coefficients)
            if abs(c) >= limit or step is not None and c % step != 0
        ]
        zeros_and_invalid = [
            (Decimal((1, (0,), -scale)), None),
            (DecimalSubclass(0), "type_mismatch"),
            (decimal_value(limit, scale + 1), "type_mismatch"),
            (Decimal((0, (9,) * 20_000, -scale)), "out_of_range"),
            (Decimal("NaN"), "non_finite"),
            (Decimal("-sNaN"), "non_finite"),
            (Decimal("Infinity"), "non_finite"),
            (None, "null_not_allowed"),
        ]
        expected.extend(
            (len(values) + i, code, None)
            for i, (_, code) in enumerate(zeros_and_invalid) if code is not None
        )
        values.extend(value for value, _ in zeros_and_invalid)
        rows = [{"value": value} for value in values]
        summary = Counter(code for _, code, _ in expected)
        with localcontext() as context:
            context.prec = 1
            context.Emax = 1
            context.Emin = -1
            context.traps[InvalidOperation] = context.traps[Inexact] = True
            flags = context.flags.copy()
            for cap in (0, 1, 100, len(expected) + 1):
                for summarize in (False, True):
                    report = lc.records.read(iter(rows)).validate(
                        schema, options=lc.ValidationOptions(max_errors=cap, summarize=summarize)
                    )
                    assert report.rows_examined == len(rows)
                    assert report.error_count == len(expected)
                    assert report.truncated == (cap < len(expected))
                    assert codes(report) == expected[:cap]
                    if summarize:
                        assert {entry.code: entry.count for entry in report.failure_summary} == summary
                    else:
                        assert report.failure_summary is None
            assert context.flags == flags
        assert all(row["value"] is value for row, value in zip(rows, values, strict=True))


@pytest.mark.parametrize("layout", [lca.Decimal32, lca.Decimal64, lca.Decimal128, lca.Decimal256])
def test_decimal_fallback_preserves_rule_order(layout):
    c = lc.Coefficient
    marker = layout(6, 2)
    predicates = (
        ((lc.MultipleOf(c(3)),), 5, "not_multiple_of"),
        ((lc.Ge(c(0)),), -5, "lower_bound"),
        ((lc.MultipleOf(c(5)), lc.Ge(c(10))), -6, "lower_bound"),
        ((lc.MultipleOf(c(5)), lc.Le(c(20))), 21, "upper_bound"),
        ((lc.MultipleOf(c(5)), lc.Eq(c(10))), 11, "not_equal"),
        ((lc.MultipleOf(c(5)), lc.Ne(c(10))), 10, "forbidden_value"),
        ((lc.MultipleOf(c(5)), lc.OneOf(c(10), c(20))), 11, "not_multiple_of"),
        ((lc.MultipleOf(c(5)), lc.OneOf(c(10), c(20))), 15, "not_in_set"),
    )
    for rules, coefficient, code in predicates:
        schema = schema_for(Annotated[Decimal, marker, *rules])
        assert codes(lc.records.read_one({'value': decimal_value(coefficient, 2)}).validate(schema)) == [(0, code, None)]


def test_decimal_shortcuts_nested_report_coercion_and_budgets():
    class Entry(lca.Model):
        amount: Annotated[Decimal, lca.Decimal256(76, 2), lc.MultipleOf(lc.Coefficient(5))]
        tax: Annotated[Decimal, lca.Decimal128(38, 2)] | None

    class Journal(lca.Model):
        entries: list[Entry]
        count: int

    schema = Journal.compile()
    amount = decimal_value(10**75, 2)
    good_entry = {"amount": amount, "tax": None}
    good = {"entries": [good_entry], "count": "4"}
    bad = {"entries": [
        {"amount": decimal_value(-(10**75 + 1), 2), "tax": decimal_value(10**38, 2)},
        {"tax": None, "unexpected": 1},
    ], "count": "5"}
    report = lc.records.read(iter((good, bad))).validate(
        schema, coerce=True, options=lc.ValidationOptions(summarize=True)
    )
    assert [(issue.row, issue.path, issue.code) for issue in report.errors] == [
        (1, ("entries", 0, "amount"), "not_multiple_of"),
        (1, ("entries", 0, "tax"), "out_of_range"),
        (1, ("entries", 1, "amount"), "missing_field"),
        (1, ("entries", 1), "extra_field"),
    ]
    assert report.errors[-1].source_name == "unexpected"
    report, normalized = lc.records.read([good]).normalize(schema, coerce=True, names='alias')
    assert report.valid and normalized == [{"entries": [good_entry], "count": 4}]
    assert normalized[0]["entries"] == good["entries"] and normalized[0]["entries"] is not good["entries"]
    assert good_entry["amount"] is amount and good["count"] == "4"
    report, normalized = lc.records.read([good, bad]).normalize(schema, coerce=True, names='alias')
    assert report.error_count == 4 and normalized is None

    class Uniterated:
        def __iter__(self):
            pytest.fail("workspace preflight must run before iteration")

    for coerce, valid in ((False, {**good, "count": 4}), (True, good)):
        budget = (
            lc.records.read([])
            .estimate_workspace(schema, coerce=coerce, options=lc.ValidationOptions(summarize=True))
            .required_bytes
        )
        report = lc.records.read(iter((valid,))).validate(
            schema, coerce=coerce, options=lc.ValidationOptions(max_workspace_bytes=budget, summarize=True)
        )
        assert report.valid and report.workspace.managed_bytes == budget
        with pytest.raises(lc.MemoryBudgetError):
            lc.records.read(Uniterated()).validate(
                schema,
                coerce=coerce,
                options=lc.ValidationOptions(max_workspace_bytes=budget - 1, summarize=True),
            )
    budget = (
        lc.records.read([])
        .estimate_workspace(
            schema, operation="normalize", coerce=True, options=lc.ValidationOptions(summarize=True)
        )
        .required_bytes
    )
    report, normalized = lc.records.read([good]).normalize(
        schema,
        coerce=True,
        names="alias",
        options=lc.ValidationOptions(max_workspace_bytes=budget, summarize=True),
    )
    assert report.valid and report.workspace.managed_bytes == budget and normalized is not None
    with pytest.raises(lc.MemoryBudgetError):
        lc.records.read([good]).normalize(
            schema,
            coerce=True,
            names="alias",
            options=lc.ValidationOptions(max_workspace_bytes=budget - 1, summarize=True),
        )


@pytest.mark.parametrize("layout", [lca.Decimal32, lca.Decimal64, lca.Decimal128, lca.Decimal256])
def test_decimal_nonnegative_includes_both_signed_zeros(layout):
    schema = schema_for(Annotated[Decimal, layout(2, 2), lc.Ge(lc.Coefficient(0))])
    rows = [{"value": Decimal(value)} for value in ("0.00", "-0.00", "-0.05", "0.05")]
    assert codes(lc.records.read(rows).validate(schema)) == [(2, "lower_bound", None)]
