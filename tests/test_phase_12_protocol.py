"""Provider-boundary checks for the combined candidate build."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated

import licanius as lc
import pytest
from licanius._adapter_protocol import (
    ADAPTER_PROTOCOL,
    Adapter,
    Unsupported,
    incompatible_adapter,
)
from licanius._compiler import describe_model
from licanius._dataset import lower_dataset_rules
from licanius._predicates import lower_predicates


class Exact(lc.ValidationModel):
    value: Annotated[lc.UInt64, lc.Column("u.64"), lc.Eq(2**53 + 1)]
    cost: Annotated[Decimal, lc.Decimal128(20, -2), lc.Ge(lc.Coefficient(2))]
    time: Annotated[datetime, lc.Timestamp("ns", "Europe/London")]


class Reused(lc.ValidationModel):
    item: Annotated[int, lc.Column("key.name")]


class Nested(lc.ValidationModel):
    first: Reused
    second: Reused
    first_value: int


def test_description_preserves_exact_declarations():
    desc = describe_model(Exact, lc.ValidationModel)
    assert desc.names == ("value", "cost", "time")
    assert desc.fields[0] == ("u.64", "UInt64", False, None, None, (("eq", "9007199254740993"),))
    assert desc.exact_rules[1][0] == "d:20,-2,128"
    assert desc.exact_rules[2][0] == "tsn:Europe/London"
    Exact.compile()


def test_nested_reuse_and_order():
    preds = lower_predicates((
        lc.RowPredicate(
            "matching",
            lc.Compare(lc.FieldRef("second", "key.name"), "==", lc.FieldRef("first_value")),
        ),
    ))
    description = describe_model(Nested, lc.ValidationModel, preds)
    assert description.names == ("first", "second", "first_value")
    tree = description.nested_tree
    assert tree is not None
    assert tree[1][0][1][2] is tree[1][1][1][2]
    assert tree[1][0][1][2][1][0][0] == "key.name"
    assert description.predicates[0][0] == "matching"
    before = description.predicates[0][3]
    preds[0][3].clear()
    assert len(before) == 1 and description.predicates[0][3] == before


def test_dataset_rule_order():
    rules = lower_dataset_rules((
        lc.SequenceStep("stride", lc.FieldRef("first_value"), step=2**53 + 1),
        lc.Monotonic("sequence", lc.FieldRef("first_value")),
    ))
    class Series(lc.ValidationModel):
        first_value: int

    desc = describe_model(Series, lc.ValidationModel, dataset_rules=rules)
    rules.reverse()
    assert [rule[1] for rule in desc.dataset_rules] == ["stride", "sequence"]
    assert desc.dataset_rules[0][6] == 2**53 + 1


def test_validation_only_provider_and_version():
    desc = describe_model(Exact, lc.ValidationModel)
    calls = []

    def prepare(schema, options):
        calls.append((schema, dict(options)))
        return Unsupported("exact_temporal")

    adapter = Adapter("json", ADAPTER_PROTOCOL, prepare)
    assert adapter.coerce is None and adapter.check_schema is None
    assert incompatible_adapter(adapter, "json") is None
    assert adapter.validate(desc, {"coerce": False}) == Unsupported("exact_temporal")
    assert calls == [(desc, {"coerce": False})]

    incompatible = Adapter("json", ADAPTER_PROTOCOL + 1, prepare)
    assert incompatible_adapter(incompatible, "json") is not None
    assert incompatible_adapter(adapter, "records") is not None
    assert len(calls) == 1


def test_checker_is_replaceable_without_format_state():
    desc = describe_model(Exact, lc.ValidationModel)
    def check(schema):
        assert schema is desc

    from licanius._adapter_protocol import SchemaChecker

    checker: SchemaChecker = check
    assert checker(desc) is None
    with pytest.raises(AttributeError):
        desc.names = ("changed",)
