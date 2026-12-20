from typing import Annotated

import licanius as lc


class Line(lc.ValidationModel):
    ordered: Annotated[lc.Int64, lc.Alias("qty.ordered")]
    shipped: lc.Int64 | None
    price: Annotated[lc.Int64, lc.Ge(0)]


class Order(lc.ValidationModel):
    lines: list[Line | None] | None


RULES = (
    lc.ItemPredicate(
        "shipment",
        lc.FieldRef("lines"),
        lc.Compare(lc.FieldRef("shipped"), "<=", lc.FieldRef("ordered")),
    ),
)
