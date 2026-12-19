"""Provider-boundary checks for the combined candidate build."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated

import licanius as lc
import licanius_arrow as lca
import pytest
from licanius_api._adapter_protocol import (
    ADAPTER_PROTOCOL,
    Adapter,
    Unsupported,
    incompatible_adapter,
)
from licanius_api._compiler import describe_model
from licanius_api._dataset import lower_dataset_rules
from licanius_api._predicates import lower_predicates


class Exact(lca.Model):
    value: Annotated[lc.UInt64, lc.Alias("u.64"), lc.Eq(2**53 + 1)]
    cost: Annotated[Decimal, lca.Decimal128(20, -2), lc.Ge(lc.Coefficient(2))]
    time: Annotated[datetime, lc.Timestamp("ns", "Europe/London")]


class Reused(lca.Model):
    item: Annotated[int, lc.Alias("key.name")]


class Nested(lca.Model):
    first: Reused
    second: Reused
    first_value: int










