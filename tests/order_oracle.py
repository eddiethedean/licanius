"""Independent expectations shared by the seeded and property suites."""


def order_oracle(rows):
    expected = []
    for row, order in enumerate(rows):
        for index, item in enumerate(order["lines"] or []):
            if item is None:
                continue
            path = ("lines", index)
            if item["shipped"] is not None and item["shipped"] > item["qty.ordered"]:
                expected.append((row, path, "predicate_failed", "shipment"))
            if item["price"] < 0:
                expected.append((row, (*path, "price"), "lower_bound", None))
    return expected
