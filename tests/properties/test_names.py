import json
from typing import Annotated

import licanius as lc
import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from order_cases import caps
from report_checks import check_paths, check_summary


class Restricted(lc.ValidationModel, extra="ignore"):
    quantity: Annotated[int, lc.Alias("qty.main", accept=("Q",)), lc.Ge(0)]
    hide: Annotated[int, lc.Alias("old")]
    last: int


class Flexible(Restricted):
    quantity: Annotated[
        int, lc.Alias("qty.main", accept=("Q",), allow_name=True), lc.Ge(0)
    ]


class Projected(Flexible):
    hide = lc.exclude(if_present="ignore")


class Restored(Projected):
    hide = lc.extend(from_=Restricted)


class RejectingItem(lc.ValidationModel):
    qty: Annotated[int, lc.Alias("qty.main", accept=("Q",))]
    price: Annotated[int, lc.Ge(0)]


class RejectingBasket(lc.ValidationModel):
    items: list[RejectingItem]


@given(
    value=st.one_of(st.integers(-5, 5), st.just("bad")),
    bad_keys=st.lists(st.sampled_from(("qty", "Q", "other")), min_size=1, unique=True),
    cap=st.integers(0, 5),
    coerce=st.booleans(),
)
def test_string_subclass_keys_cannot_shadow_aliases(value, bad_keys, cap, coerce):
    class Key(str):
        armed = False

        def __hash__(self):
            if self.armed:
                pytest.fail("reader hashed a string subclass")
            return str.__hash__(self)

    item = {"qty.main": value, "price": 0, **{Key(key): 0 for key in bad_keys}}
    for key in item:
        if type(key) is Key:
            key.armed = True

    path = ("items", 0)
    expected = []
    if value == "bad":
        expected.append(
            (0, (*path, "qty"), "invalid_token" if coerce else "type_mismatch", None)
        )
    expected.extend((0, path, "invalid_key", None) for _ in bad_keys)
    options = lc.ValidationOptions(max_errors=cap)
    report = lc.records.read_one({"items": [item]}).validate(
        RejectingBasket, coerce=coerce, options=options
    )
    check_paths(report, expected, 1, cap)


@pytest.mark.parametrize(
    ("key", "key_code"),
    [
        (0, "invalid_key"),
        (b"bytes", "invalid_key"),
        ("\ud800", "extra_field"),
    ],
)
@given(
    before=st.integers(0, 4),
    placement=st.sampled_from(("before", "same", "after")),
    forbidden=st.booleans(),
    coerce=st.booleans(),
    summarize=st.booleans(),
    data=st.data(),
)
def test_key_diagnostics_keep_their_object_position(
    key, key_code, before, placement, forbidden, coerce, summarize, data
):
    good = {"qty.main": 1, "price": 0}
    conflict = (
        {"qty": 1, "price": 0} if forbidden else {"qty.main": 1, "Q": 2, "price": 0}
    )
    bad_key = {**good, key: 3}
    conflict_code = "forbidden_name" if forbidden else "duplicate_field"
    if placement == "before":
        items = [bad_key, conflict]
        expected = [
            (0, ("items", before), key_code, None),
            (0, ("items", before + 1, "qty"), conflict_code, None),
        ]
    else:
        items = [{key: 3, **conflict}] if placement == "same" else [conflict, bad_key]
        key_item = before if placement == "same" else before + 1
        expected = [
            (0, ("items", before, "qty"), conflict_code, None),
            (0, ("items", key_item), key_code, None),
        ]
    row = {"items": [good] * before + items}
    short = data.draw(st.integers(0, 1), label="cap")
    for operation in ("validate", "normalize"):
        reports = []
        for cap in (short, 3):
            options = lc.ValidationOptions(max_errors=cap, summarize=summarize)
            result = getattr(lc.records.read(iter([row])), operation)(
                RejectingBasket, coerce=coerce, options=options
            )
            if operation == "normalize":
                report, output = result
                assert output is None
            else:
                report = result
            check_paths(
                report, expected, 1, cap, summarize=summarize, operation=operation
            )
            reports.append(report)
        assert reports[0].errors == reports[1].errors[:short]
        key_issue = next(issue for issue in reports[1].errors if issue.code == key_code)
        assert key_issue.source_name is None
        assert key_issue.path_truncated is (key_code == "extra_field")
        if summarize:
            check_summary(reports[1], [(0, conflict_code), (None, key_code)])


@st.composite
def item_with_extra_keys(draw):
    names = draw(st.lists(st.sampled_from(("qty.main", "Q", "qty")), unique=True))
    extras = draw(
        st.lists(
            st.sampled_from(("unknown", "unknown.two", "🌱" * 90)),
            min_size=1,
            unique=True,
        )
    )
    price = draw(st.integers(-1, 1))
    order = draw(st.permutations([*names, *extras, "price"]))
    return {key: price if key == "price" else 1 for key in order}


@given(
    baskets=st.lists(
        st.lists(item_with_extra_keys(), min_size=1, max_size=4), min_size=1, max_size=3
    ),
    coerce=st.booleans(),
    data=st.data(),
)
def test_nested_rejected_names_and_extras_match_every_sampled_prefix(
    baskets, coerce, data
):
    rows = [{"items": items} for items in baskets]
    expected = []
    for row, items in enumerate(baskets):
        for index, item in enumerate(items):
            path = ("items", index)
            if "qty" in item:
                expected.append((row, (*path, "qty"), "forbidden_name", None))
            elif "qty.main" in item and "Q" in item:
                expected.append((row, (*path, "qty"), "duplicate_field", None))
            elif "qty.main" not in item and "Q" not in item:
                expected.append((row, (*path, "qty"), "missing_field", None))
            if item["price"] < 0:
                expected.append((row, (*path, "price"), "lower_bound", None))
            for name in item:
                if name not in {"qty", "qty.main", "Q", "price"}:
                    expected.append((row, path, "extra_field", None))
    short = data.draw(st.integers(0, len(expected)), label="cap")
    full = len(expected) + 1
    payload = json.dumps(rows).encode()
    for make_reader in (lambda: lc.records.read(iter(rows)), lambda: lc.json.read(payload)):
        for operation in ("validate", "normalize"):
            prefixes = []
            for cap in (short, full):
                options = lc.ValidationOptions(max_errors=cap)
                result = getattr(make_reader(), operation)(
                    RejectingBasket, coerce=coerce, options=options
                )
                if operation == "normalize":
                    report, output = result
                    assert output is None
                else:
                    report = result
                check_paths(report, expected, len(baskets), cap, operation=operation)
                prefixes.append(report.errors)
            assert prefixes[0] == prefixes[1][:short]


@given(
    model=st.sampled_from((Restricted, Flexible, Projected, Restored)),
    spellings=st.lists(
        st.sampled_from(("qty.main", "Q", "quantity", "unknown")), unique=True
    ),
    value=st.integers(-2, 2),
    data=st.data(),
)
@example(model=Restricted, spellings=["qty.main", "quantity"], value=-1, data=None)
@example(model=Restored, spellings=["Q", "qty.main"], value=-1, data=None)
def test_alias_conflict_and_inherited_order(model, spellings, value, data):
    row = {"last": 3, "old": 2} | dict.fromkeys(spellings, value)
    accepted = {"qty.main", "Q"} | ({"quantity"} if model is not Restricted else set())
    matches = accepted.intersection(spellings)
    if model is Restricted and "quantity" in spellings:
        code = "forbidden_name"
    elif len(matches) > 1:
        code = "duplicate_field"
    elif not matches:
        code = "missing_field"
    else:
        code = "lower_bound" if value < 0 else None
    expected = [(0, ("quantity",), code, None)] if code else []
    for cap in caps(data, len(expected)) if data is not None else (0, 1, 2):
        for reader in (lc.records.read([row]), lc.json.read(json.dumps([row]).encode())):
            options = lc.ValidationOptions(max_errors=cap)
            check_paths(reader.validate(model, options=options), expected, 1, cap)
            report, output = reader.normalize(model, names="alias", options=options)
            check_paths(report, expected, 1, cap, operation="normalize")
            if code:
                assert output is None
            else:
                fields = {"qty.main": value, "old": 2, "last": 3}
                if model is Projected:
                    del fields["old"]
                assert list(output[0].items()) == list(fields.items())
                assert lc.records.read(output).validate(model).valid


@given(length=st.integers(300, 450), prefix=st.sampled_from(("é", "🌱", "a.\n")))
def test_long_source_names_remain_bounded(length, prefix):
    name = prefix * length
    secret = 193845773188325

    class Row(lc.ValidationModel):
        value: int

    for reader in (
        lc.records.read([{"value": 1, name: secret}]),
        lc.json.read(json.dumps([{"value": 1, name: secret}]).encode()),
    ):
        report = reader.validate(Row)
        check_paths(report, [(0, (), "extra_field", None)], 1, 100)
        issue = report.errors[0]
        assert len(issue.source_name.encode()) <= 256
        assert len(issue.message.encode()) <= 1024
        assert str(secret) not in issue.message


@given(name=st.sampled_from(("qty.main", "Q", "quantity", "old", "hide")))
def test_inherited_spelling_collision_is_preflight(name):
    class Collision(Projected):
        other: Annotated[int, lc.Alias(name)]

    def source():
        raise AssertionError("invalid schema consumed source")
        yield

    with pytest.raises(lc.SchemaError):
        lc.records.read(source()).validate(Collision)
