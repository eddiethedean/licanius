"""Check CSV scratch at scale and the two frozen filter workloads on installed builds.

Run with a directory for generated files. Then pass that directory to
check_phase_21.cjs installed alongside the candidate npm package. These are
correctness checks, independent of the V6 timing and process sampling runs.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from typing import Annotated

import licanius as lc


class Order(lc.ValidationModel):
    order_id: Annotated[lc.UInt64, lc.Ge(1)]
    quantity: Annotated[lc.UInt8, lc.Range(1, 20)]
    price: Annotated[float, lc.Ge(0)]
    paid: bool
    memo: Annotated[str, lc.MaxLength(36)]
    comment: str | None


FIELDS = ("quantity", "order_id", "price", "paid", "memo", "comment")
HASHES = {
    1009: ("f0c14b55cc8c8f2712cbfdd2ebb714379018117ab0fb4971cc439e3d20ab16a0",
           "3bf3713c442a0f793fa5821372cc1c3d422512acce90d6606426b4c26b755c95"),
    2: ("5ea6d12e3abc60033348500aa74dbddd48831f771dd34509c536bc30694d2c20",
        "4d4a6e1fb0b10da87a367bfc3d642ccaa241367cafd660828ada0a89729c5d8b"),
}


class DigestWriter:
    def __init__(self):
        self.hash = hashlib.sha256()

    def write(self, text):
        self.hash.update(text.encode())


def fixtures(directory):
    # Only the frozen model and fixture definitions are shared with the research workload.
    for stride, (original, accepted) in HASHES.items():
        path = directory / f"stride-{stride}.csv"
        with path.open("w", encoding="utf-8", newline="") as out:
            writer = csv.writer(out)
            writer.writerow(FIELDS)
            sink = DigestWriter()
            rejects = csv.writer(sink)
            rejects.writerow(FIELDS)
            for i in range(1, 1_000_001):
                row = (
                    "oops" if i % stride == 0 else i % 20 + 1, i, f"{i % 491}.{i % 100:02}",
                    "true" if i % 3 else "false", 'priority, "west"\r\n東京' if i % 7 == 0 else "shipment",
                    "" if i % 5 else f"batch-{i % 13}",
                )
                writer.writerow(row)
                if i % stride == 0:
                    rejects.writerow(row)
        yield path, 1_000_000, 1_000_000 // stride, original, accepted, sink.hash.hexdigest()

    header = (",".join(FIELDS) + "\r\n").encode()
    row = b"1,1,1.01,true,shipment,\r\n"
    for count in (100_000, 1_000_000, 5_000_000):
        path = directory / f"scale-{count}.csv"
        expected = hashlib.sha256(header)
        with path.open("wb") as out:
            rejected = header + b"oops,1,1.01,true,shipment,\r\n"
            out.write(rejected)
            for start in range(1, count, 10000):
                block = row * min(10000, count - start)
                out.write(block)
                expected.update(block)
        yield path, count, 1, None, expected.hexdigest(), hashlib.sha256(rejected).hexdigest()


def main(directory):
    directory.mkdir(parents=True, exist_ok=True)
    plan = Order.compile()
    (directory / "order.json").write_bytes(lc.export_contract(plan))
    opts = lc.ValidationOptions(summarize=True)
    sizes = {}
    manifest = []
    for path, count, skipped, original, accepted, rejected in fixtures(directory):
        with path.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        assert original is None or digest == original
        reader = lc.csv.read(path, max_rows=5_000_000)
        report = reader.validate(plan, coerce=True, options=opts)
        normalized, rows = reader.normalize(plan, coerce=True, options=opts, max_output_bytes=2**30)
        assert rows is None
        with reader.open_valid_csv(plan, coerce=True, options=opts) as source:
            assert hashlib.file_digest(source, "sha256").hexdigest() == accepted
            assert source.rows_skipped == skipped
            filtered = source.report
        with reader.open_valid_rows(plan, coerce=True, options=opts) as typed:
            delivered = 0
            for row in typed:
                delivered += 1
                if original is None:
                    assert row["quantity"] == row["order_id"] == 1
            assert delivered == count - skipped and typed.rows_skipped == skipped
            assert typed.blank_rows_skipped == 0
        with reader.open_invalid_csv(plan, coerce=True, options=opts) as invalid:
            assert hashlib.file_digest(invalid, "sha256").hexdigest() == rejected
        with reader.open_invalid_rows(plan, coerce=True, options=opts, include_raw=True) as errors:
            h = hashlib.sha256((",".join(FIELDS) + "\r\n").encode())
            for event in errors:
                assert event.error_count == 1 and event.errors[0].row == event.row_index
                h.update(event.raw_bytes)
            assert h.hexdigest() == rejected
        with reader.open_csv_events(plan, coerce=True, options=opts) as events:
            for i, event in enumerate(events):
                assert event.row_index == i
                if i % 4096 == 0:
                    assert events.progress.rows_examined == i + 1
            assert events.rows_rejected == skipped and events.rows_accepted == count - skipped
            assert events.progress.bytes_processed == path.stat().st_size
        with reader.open_valid_batches(plan, coerce=True, options=opts, batch_rows=512) as batches:
            assert sum(map(len, batches)) == count - skipped
        with lc.csv.open_rows(path, header=True) as strings:
            assert sum(1 for _ in strings) == count
        for op, result in (("validate", report), ("normalize", normalized), ("filter", filtered),
                           ("filter_rows", typed.report), ("invalid_csv", invalid.report),
                           ("invalid_rows", errors.report), ("events", events.report), ("batches", batches.report)):
            assert result.rows_examined == count and result.error_count == skipped
            assert result.errors == report.errors and result.failure_summary == report.failure_summary
            assert all(e.field == "quantity" and e.code == "invalid_token" for e in result.errors)
            size = result.workspace.managed_bytes
            assert sizes.setdefault(op, size) == size
        manifest.append(dict(name=path.name, count=count, skipped=skipped, digest=digest, accepted=accepted, rejected=rejected))
        print(path.name, sizes, flush=True)
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    main(parser.parse_args().directory)
