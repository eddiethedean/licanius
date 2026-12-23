"""Wheel smoke tests that do not require an Arrow producer package."""

import licanius as lc
from importlib.metadata import distribution
from pathlib import Path
import re
from typing import Annotated

import pytest


from licanius import (
    Alias,
    Ge,
    Int8,
    Int64,
    UInt8,
    UInt16,
    UInt32,
    UInt64,
    Float32,
    Bool,
    SchemaError,
    ValidationModel,
)


def test_installed_wheel_imports_and_compiles_schema():
    class Sample(ValidationModel):
        reading: Annotated[float, Ge(0.0)]

    compiled = Sample.compile()
    estimate = lc.arrow.read(None).estimate_workspace(compiled, options=lc.ValidationOptions(max_errors=0))

    assert compiled.fields == ("reading",)
    assert estimate.required_bytes > 0
    assert estimate.estimate == "exact_for_matching_declared_schemas"


def test_phase_02_fixed_width_schema_and_python_aliases_compile():
    class Numeric(ValidationModel):
        u8: UInt8
        u16: UInt16
        u32: UInt32
        u64: UInt64
        i8: Int8
        i64: Int64
        f32: Float32
        f64: float
        flag: bool

    compiled = Numeric.compile()
    assert compiled.fields == ("u8", "u16", "u32", "u64", "i8", "i64", "f32", "f64", "flag")
    assert Numeric.compile() is compiled
    assert lc.arrow.read(None).estimate_workspace(compiled).required_bytes > 0


def test_schema_cache_can_be_cleared_without_invalidating_snapshot():
    class Mutable(ValidationModel):
        value: int

    first = Mutable.compile()
    Mutable.__annotations__["value"] = bool
    assert Mutable.compile() is first
    Mutable.clear_schema_cache()
    second = Mutable.compile()
    assert second is not first
    assert first.fields == second.fields == ("value",)

    for schema, accepted, rejected in ((first, 1, True), (second, True, 1)):
        assert lc.records.read_one({"value": accepted}).validate(schema).valid
        issue, = lc.records.read_one({"value": rejected}).validate(schema).errors
        assert (issue.code, issue.path) == ("type_mismatch", ("value",))


def test_column_mapping_compiles_and_rejects_duplicate_external_names():
    class Mapped(ValidationModel):
        account_id: Annotated[int, Alias("Account ID")]

    assert Mapped.compile().fields == ("account_id",)

    class Collision(ValidationModel):
        first: Annotated[int, Alias("same")]
        second: Annotated[bool, Alias("same")]

    with pytest.raises(SchemaError):
        Collision.compile()


def test_python_rows_strict_validation_and_limits():
    from licanius import LimitExceededError

    class Row(ValidationModel):
        count: int
        active: bool

    schema = Row.compile()
    good = {"count": 2, "active": True}
    report = lc.records.read_one(good).validate(schema)
    assert report.valid and report.rows_examined == 1
    invalid = lc.records.read([{"count": True, "active": 1}, {}]).validate(
        schema, options=lc.ValidationOptions(max_errors=10)
    )
    assert invalid.error_count == 4
    assert [issue.code for issue in invalid.errors] == ["type_mismatch", "type_mismatch", "missing_field", "missing_field"]
    assert lc.records.read(iter([good]), max_rows=1).validate(schema).valid
    with pytest.raises(LimitExceededError):
        lc.records.read(iter([good, good]), max_rows=1).validate(schema)


def test_row_coercion_rejects_precision_loss_overflow_and_boolean_substitution():
    from licanius import Float32

    class Row(ValidationModel):
        count: int
        weight: Float32
        active: bool

    report = lc.records.read([{"count": "9223372036854775808", "weight": "0.1", "active": 1}]).validate(
        Row.compile(), coerce=True
    )
    assert [issue.code for issue in report.errors] == ["out_of_range", "precision_loss"]
    report = lc.records.read([{"count": True, "weight": float("inf"), "active": "yes"}]).validate(
        Row.compile(), coerce=True
    )
    assert [issue.code for issue in report.errors] == ["type_mismatch", "non_finite", "invalid_token"]


def test_row_coercion_uses_stable_source_error_codes_and_token_grammar():
    class Row(ValidationModel):
        count: int
        active: bool
        ratio: float

    report = lc.records.read(
        [
            {"count": 1.5, "active": 2, "ratio": "++1"},
            {"count": float("nan"), "active": "true", "ratio": "1e999"},
        ]
    ).validate(Row.compile(), coerce=True)
    assert [issue.code for issue in report.errors] == [
        "precision_loss", "out_of_range", "invalid_token", "non_finite", "non_finite"
    ]


def test_row_extra_key_display_is_bounded_and_surrogate_safe():
    class Row(ValidationModel):
        value: int

    long_key = "x" * 1000
    report = lc.records.read_one({'value': 1, long_key: None, 'bad\ud800': None}).validate(Row.compile())
    assert report.error_count == 2
    assert report.errors[0].code == "extra_field"
    assert len(report.errors[0].source_name.encode("utf-8")) <= 256
    assert report.errors[1].code == "extra_field"
    assert "�" in report.errors[1].source_name


def test_row_iterator_releases_previous_values_and_preserves_producer_cause():
    import gc
    import weakref

    from licanius import ProducerError

    class Value:
        pass

    class Row(ValidationModel):
        value: int

    reference = None

    def rows():
        nonlocal reference
        item = Value()
        reference = weakref.ref(item)
        yield {"value": item}
        del item
        gc.collect()
        assert reference() is None
        raise LookupError("producer detail")

    with pytest.raises(ProducerError) as error:
        lc.records.read(rows()).validate(Row.compile())
    assert isinstance(error.value.__cause__, LookupError)


def test_invalid_row_options_are_rejected_before_iteration():
    from licanius import InvalidOptionError

    class Source:
        called = False

        def __iter__(self):
            self.called = True
            raise AssertionError("must not iterate")

    source = Source()

    class Row(ValidationModel):
        value: int

    with pytest.raises(InvalidOptionError):
        lc.records.read(source).validate(Row.compile(), options=lc.ValidationOptions(max_errors=-1))
    assert not source.called

@pytest.mark.parametrize("cap", [0, 1, 2, 3, 4, 5, 20])
def test_compact_row_error_names_keep_global_prefix_and_budget(cap):
    class Row(ValidationModel):
        x: UInt8
        y: Bool

    schema = Row.compile()
    rows = [{'long-' + 'x' * 1000: 1, 'x': 256, 'extra': 1}, {'y': False, 1: None}, {'x': 1, 'y': True, 'last': 1}]
    expected = [('x', 'out_of_range'), ('y', 'missing_field'), (None, 'extra_field'), ('extra', 'extra_field'), ('x', 'missing_field'), (None, 'invalid_key'), ('last', 'extra_field')]
    estimate = lc.records.read([]).estimate_workspace(schema, options=lc.ValidationOptions(max_errors=cap))
    report = lc.records.read(rows).validate(
        schema, options=lc.ValidationOptions(max_errors=cap, max_workspace_bytes=estimate.required_bytes)
    )
    assert report.error_count == len(expected)
    assert report.workspace.managed_bytes == estimate.required_bytes
    for actual, (name, code) in zip(report.errors, expected[:cap]):
        assert actual.code == code
        if code == 'extra_field' and name is None:
            assert actual.source_name.startswith('long-') and len(actual.source_name.encode()) <= 256
        else:
            assert (actual.source_name if code == "extra_field" else actual.field) == name
    assert len(report.errors) == min(cap, len(expected))


def test_precompiled_scalar_plan_preserves_key_identity_and_primary_codes():
    from licanius import Gt, Lt, Float32, UInt8

    class Row(ValidationModel):
        identifier: Annotated[UInt8, Gt(0), Lt(10)]
        reading: Annotated[Float32, Gt(-0.0), Lt(2.0)]
        active: bool

    schema = Row.compile()
    bad = lc.records.read(
        [
            {"identifier": 256, "reading": 0.1, "active": 1},
            {"identifier": 0, "reading": -0.0, "active": False},
            {"identifier": 10, "reading": float("inf"), "active": True},
        ]
    ).validate(schema)
    assert [issue.code for issue in bad.errors] == [
        'out_of_range', 'precision_loss', 'type_mismatch', 'lower_bound', 'lower_bound',
        'upper_bound', 'non_finite',
    ]
    # Runtime-created equal keys are deliberately distinct from the annotation keys.
    keys = tuple(''.join((k[:2], k[2:])) for k in ('identifier', 'reading', 'active'))
    ordered = dict(zip(keys, ('3', '1.5', 'true')))
    reversed_row = dict(reversed(list(ordered.items())))
    canonical = {'identifier': 3, 'reading': 1.5, 'active': True}
    report, output = lc.records.read([ordered, reversed_row, canonical]).normalize(schema, coerce=True, names='alias')
    assert report.valid and output == [canonical, canonical, canonical]
    assert output[2] == canonical and output[2] is not canonical
    for changed in output:
        assert list(changed) == ["identifier", "reading", "active"]  # model order
    assert all(type(value) is str for source in (ordered, reversed_row) for value in source.values())
    literal = {'identifier': '3', 'reading': '1.5', 'active': 'true'}
    report, output = lc.records.read([literal]).normalize(schema, coerce=True, names='alias')
    assert report.valid and output == [canonical]


def test_adaptive_wide_key_identity_switches_without_changing_row_errors():
    names = tuple(f"wide_field_{i}" for i in range(16))
    model = type("WideKeys", (ValidationModel,), {"__annotations__": {name: UInt8 for name in names}})
    schema = model.compile()
    # Alternate shared schema names with independently constructed equal keys.
    # Each block is longer than the adaptive probe interval.
    rows = []
    expected = []
    for index in range(520):
        shared = (index // 130) % 2 == 0
        keys = names if shared else tuple(''.join((name[:5], name[5:])) for name in names)
        row = dict.fromkeys(reversed(keys), 1)
        if index in (127, 128, 255, 256, 383, 384, 519):
            row[names[0]] = 256
            del row[names[-1]]
            row['extra'] = 1
            expected.extend(((index, names[0], 'out_of_range'), (index, names[-1], 'missing_field'), (index, 'extra', 'extra_field')))
        rows.append(row)
    for cap in (0, 1, 100):
        estimate = lc.records.read([]).estimate_workspace(schema, options=lc.ValidationOptions(max_errors=cap))
        report = lc.records.read(rows).validate(
            schema, options=lc.ValidationOptions(max_errors=cap, max_workspace_bytes=estimate.required_bytes)
        )
        assert report.workspace.managed_bytes == estimate.required_bytes
        assert report.error_count == len(expected)
        assert [
            (e.row, e.source_name if e.code == "extra_field" else e.field, e.code) for e in report.errors
        ] == expected[:cap]


@pytest.mark.parametrize("location", ["source", "installed"])
def test_third_party_notice_inventory_links_resolve(location):
    filename = "THIRD-PARTY-NOTICES.md"
    if location == "installed":
        package = distribution("licanius")
        entry, = (entry for entry in package.files if entry.name == filename)
        inventory = package.locate_file(entry)
    else:
        inventory = Path(__file__).resolve().parents[1] / "LICENSES" / filename

    targets = re.findall(r"\]\(([^)]+)\)", inventory.read_text(encoding="utf-8"))
    assert targets
    assert all(target.startswith("third_party/") for target in targets)
    missing = [target for target in targets if not (inventory.parent / target).is_file()]
    assert not missing
