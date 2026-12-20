import sys
from typing import Annotated
import licanius as lc

class Item(lc.ValidationModel):
    qty: Annotated[lc.Int64, lc.Ge(1)]

class Order(lc.ValidationModel):
    items: list[Item]
    tail: Annotated[lc.Int64, lc.Ge(1)]

schema = Order.compile()
for label, data in (
    ("ordered", b'[{"items":[{"qty":1}],"tail":1}]'),
    ("out-of-order", b'[{"tail":1,"items":[{"qty":1}]}]'),
):
    for operation, coerce in (("validate",False),("normalize",False),("normalize",True)):
        print(f"CASE {label} {operation} coerce={coerce}", file=sys.stderr, flush=True)
        report = getattr(lc.json(data), operation)(schema, coerce=coerce)
        if operation == "normalize":
            report, output = report
            assert output == [{"items":[{"qty":1}],"tail":1}]
        assert report.valid
