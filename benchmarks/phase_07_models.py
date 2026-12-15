"""Licanius declarations used by the Phase 0.7 benchmark workers."""

from typing import Annotated

from licanius import Column, Ge, MaxLength, MinLength, PositiveFloat, PositiveInt, UInt64, ValidationModel


class Address(ValidationModel):
    street: str
    city: str
    postal_code: Annotated[str, Column("postalCode")]


class Product(ValidationModel):
    name: Annotated[str, MinLength(1)]
    price: PositiveFloat
    quantity: PositiveInt


class Order(ValidationModel):
    id: UInt64
    shipping_address: Address
    billing_address: Address | None
    products: Annotated[list[Product], MinLength(1)]
    tags: list[str]
    quantities: list[list[Annotated[int, Ge(0)]]]


class Quantity(ValidationModel):
    quantity: PositiveInt


class QuantityOrder(ValidationModel):
    products: Annotated[list[Quantity], MinLength(1)]


class Compact(ValidationModel):
    items: list[PositiveInt]


class JsonSiblingItem(ValidationModel):
    label: str


class JsonSiblingOrder(ValidationModel):
    items: list[JsonSiblingItem]


class JsonBadLists(ValidationModel):
    items: Annotated[list[Annotated[list[PositiveInt], MaxLength(1)]], MaxLength(1)]


class Flat(ValidationModel):
    id: UInt64
    quantity: PositiveInt


def compact_schema(depth):
    annotation = PositiveInt
    for _ in range(depth):
        annotation = list[annotation]
    return type(
        "CompactDepth", (ValidationModel,), {"__annotations__": {"items": annotation}}
    )
