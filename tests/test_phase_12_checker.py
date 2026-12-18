"""Exercise the installed checker without optional providers or their sources."""

from concurrent.futures import ThreadPoolExecutor
from typing import Annotated

import licanius as lc
import pytest
from licanius_api._compiler import describe_model
from licanius_api._dataset import lower_dataset_rules
from licanius_records._provider import check_schema_description


def test_checker_accepts_ordered_fields_without_traversal():
    class Order(lc.ValidationModel):
        qty: lc.Int64

    dataset = lower_dataset_rules((lc.SequenceStep("arrow_order", lc.FieldRef("qty")),))
    desc = describe_model(Order, lc.ValidationModel, dataset_rules=dataset)
    assert check_schema_description(desc.fields, desc.storage, dataset_rules=dataset) is None
    invalid = lower_dataset_rules((lc.SequenceStep("missing", lc.FieldRef("unknown")),))
    with pytest.raises(ValueError, match="unknown dataset field"):
        check_schema_description(desc.fields, desc.storage, dataset_rules=invalid)


def test_checker_rejects_inconsistent_nested_declaration():
    fields = [("leaf", "Int64", False, None, None, ())]
    with pytest.raises(ValueError, match="unknown compiled field"):
        check_schema_description(
            fields, nested_tree=("struct", (("value", ("nullable", False, ("scalar", 1))),)),
        )


def test_checker_is_reusable_after_repeated_failures():
    class Label(lc.ValidationModel):
        value: Annotated[str, lc.Pattern("[a-z]+")]

    description = describe_model(Label, lc.ValidationModel)
    rules = [dict(rule) if rule is not None else None for rule in description.scalar_rules]
    invalid_rules = [{"pattern": ("(", False)}]

    def check(_):
        assert check_schema_description(description.fields, scalar_rules=rules) is None
        with pytest.raises(ValueError):
            check_schema_description(description.fields, scalar_rules=invalid_rules)
        assert check_schema_description(description.fields, scalar_rules=rules) is None

    with ThreadPoolExecutor(max_workers=4) as executor:
        assert tuple(executor.map(check, range(32))) == (None,) * 32
