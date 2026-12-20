import json
import resource
from time import perf_counter
from typing import Annotated

import licanius as lc

class Product(lc.ValidationModel):
    sku: lc.Int64
    quantity: Annotated[lc.Int64, lc.Ge(1)]

class Order(lc.ValidationModel):
    order_id: lc.Int64
    products: list[Product]

n = 1_000_000
items = [{"sku": i, "quantity": 1} for i in range(4)]
row = {"order_id": 1, "products": items}
reader = lc.records([row] * n)
schema = Order.compile()

allowance = 64 + 1252 * n
def rejected(budget=None):
    kwargs = {} if budget is None else {"max_output_bytes": budget}
    try:
        reader.normalize(schema, **kwargs)
    except lc.LimitExceededError as error:
        assert error.limit_name == "max_output_bytes"
        assert error.limit == (lc.DEFAULT_MAX_OUTPUT_BYTES if budget is None else budget)
    else:
        raise AssertionError(f"Output ceiling {budget} was accepted")

started = perf_counter()
rejected()
default_seconds = perf_counter() - started
started = perf_counter()
rejected(allowance - 1)
one_short_seconds = perf_counter() - started
started = perf_counter()
report, output = reader.normalize(schema, max_output_bytes=allowance)
exact_seconds = perf_counter() - started
assert report.valid and report.rows_examined == n and len(output) == n
assert output[0] == row and output[-1] == row
assert output[0] is not output[-1] and output[0] is not row
assert output[0]["products"] is not output[-1]["products"]
assert output[0]["products"][0] is not items[0]
output[0]["products"][0]["quantity"] = 5
assert output[-1] == row and items[0]["quantity"] == 1
print(json.dumps({
    "rows": n, "default_ceiling_bytes": lc.DEFAULT_MAX_OUTPUT_BYTES, "exact_output_charge": allowance,
    "managed_workspace_bytes": report.workspace.managed_bytes,
    "default_ceiling_reject_seconds": default_seconds, "one_byte_short_reject_seconds": one_short_seconds,
    "exact_fit_seconds": exact_seconds, "process_lifetime_peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if __import__("sys").platform == "darwin" else 1024),
    "source_row_and_products_shared": True, "sampled_output_independence": True,
}, indent=2))
