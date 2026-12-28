"""Check both installed readers on seeded Arrow producer output, including slices.

Run from the npm project with the matching Python environment. No producer
buffers are edited. Python independently decodes both normalized results.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import subprocess
from tempfile import TemporaryDirectory
from typing import Annotated

import licanius as lc
import licanius.arrow as arrow
import pyarrow as pa


class Order(lc.ValidationModel):
    order_id: Annotated[lc.UInt64, lc.Ge(1)]


FAILURES = {"bad": "invalid_token", "0": "lower_bound", "18446744073709551616": "out_of_range"}
LAYOUTS = [(lc.Utf8, pa.string()), (arrow.LargeUtf8, pa.large_string()), (arrow.Utf8View, pa.string_view())]


def check_output(table, expected):
    assert table.column_names == ["order_id"]
    assert table.column(0).type == pa.uint64()
    assert table.column(0).to_pylist() == expected


def run(seed, count, directory):
    rng = Random(seed)
    plan = Order.compile()
    contract = lc.export_contract(plan)
    (directory / "order.json").write_bytes(contract)
    cases = []
    digest = sha256(contract)
    for i in range(count):
        layout, dtype = LAYOUTS[i % len(LAYOUTS)]
        size = rng.randint(1, 96)
        values = [str(rng.choice([10**12-1, 10**12, 2**53+1, 2**64-1, rng.randrange(1, 2**64)]))
                  for _ in range(size)]
        if i % 2:
            for j in rng.sample(range(size), rng.randint(1, size)):
                values[j] = rng.choice(tuple(FAILURES))
        expected = [[j, FAILURES[text]] for j, text in enumerate(values) if text in FAILURES]
        cap = rng.choice((0, 1, 2, 100))
        offset = rng.randint(1, 12)
        array = pa.array(["1"] * offset + values + ["2"], dtype).slice(offset, size)
        batch = pa.record_batch({"order_id": array})
        cut = rng.randrange(size + 1)
        batches = [batch.slice(0, cut), batch.slice(0, 0), batch.slice(cut)]
        table = pa.Table.from_batches(batches)
        path = directory / f"{i}.arrow"
        with pa.ipc.new_stream(str(path), table.schema) as stream:
            stream.write_table(table)
        digest.update(path.read_bytes())
        sources = {"order_id": layout}
        options = lc.ValidationOptions(max_errors=cap)
        for source in (batch, table):
            reader = arrow.read(source, text_sources=sources, max_batches=3)
            report, output = reader.normalize(plan, coerce=True, options=options)
            assert report.rows_examined == size and report.error_count == len(expected)
            assert report.truncated == (len(expected) > cap)
            assert [[e.row, e.code] for e in report.errors] == expected[:cap]
            if expected:
                assert output is None
            else:
                check_output(output, list(map(int, values)))
            assert array.to_pylist() == values
        cases.append(dict(layout=("Utf8", "LargeUtf8", "Utf8View")[i % 3], cap=cap, size=size,
                          count=len(expected), errors=expected[:cap],
                          output=None if expected else list(map(int, values))))
    metadata = [{k: v for k, v in case.items() if k != "output"} for case in cases]
    (directory / "cases.json").write_text(json.dumps(metadata))
    subprocess.run(["node", Path(__file__).parent / "node/phase17_roundtrip.cjs", directory], check=True)
    for i, case in enumerate(cases):
        if case["output"] is not None:
            with pa.ipc.open_stream(str(directory / f"{i}.out")) as reader:
                check_output(reader.read_all(), case["output"])
    print(json.dumps(dict(seed=seed, cases=count, success=sum(c["count"] == 0 for c in cases),
                          contract_and_streams_sha256=digest.hexdigest())))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=170017)
    parser.add_argument("--cases", type=int, default=600)
    args = parser.parse_args()
    if args.cases <= 0:
        parser.error("cases must be positive")
    with TemporaryDirectory() as tmp:
        run(args.seed, args.cases, Path(tmp))
