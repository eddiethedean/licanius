"""CSV V6 import extensions. Use the same installed builds and files as run_phase_21_node.py.

python benchmarks/run_phase_21_import.py DATA RESULTS prepare
python benchmarks/run_phase_21_import.py DATA RESULTS run

Only prepare generates data. Checks, timing and memory each run in fresh processes.
The JSON oracle contains no values derived from a Licanius CSV read.
"""

import csv
import gc
import hashlib
import io
import json
import resource
import select
import subprocess
import sys
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated

import licanius as lc
import psutil
from check_phase_21 import FIELDS, HASHES
from run_phase_21 import CASES, DIALECT, OPTIONS, N, digest
from run_phase_21_node import spread

HERE = Path(__file__).resolve()
BATCH = 512
POLL = 4096
PREFIX = 65536
SMALL = ("preview", "sniff")
WORK = [
    (f"stride-{stride}", [method])
    for stride in (1009, 2)
    for method in ("events", "invalid_rows", "invalid_csv")
] + [
    ("plain-valid", ["plain", "poll"]),
    ("plain-valid", ["located"]),
    ("plain-valid", ["batches"]),
    ("stride-1009", ["batches"]),
    ("plain-valid", ["positional"]),
    ("quoted-valid", ["positional"]),
    ("alternate", ["positional"]),
    ("vendor", ["formats"]),
    ("plain-valid", ["preview"]),
    ("plain-valid", ["sniff"]),
]


class Vendor(lc.ValidationModel):
    id: int
    paid: bool
    price: Annotated[Decimal, lc.Decimal(precision=12, scale=2)]
    issued: date
    posted: Annotated[datetime, lc.Timestamp("ms", timezone="UTC")]
    label: str | None


VENDOR = dict(
    **lc.csv.TSV,
    allow_utf8_bom=True,
    comment="#",
    skip_rows=1,
    skip_rows_after_header=1,
    skip_blank_lines=True,
    header_trim=True,
    header_map={"External": "id"},
    trim="both",
    column_null_tokens={"label": ["NA"]},
    column_formats={
        "paid": {"true_values": ["Y"], "false_values": ["N"]},
        "price": {"decimal_point": ",", "thousands": "."},
        "issued": {"pattern": "DD/MM/YYYY"},
        "posted": {"pattern": "MM/DD/YYYY HH:mm:ss.SSSZ"},
    },
)


def save(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


def line(h, values):
    h.update(
        (json.dumps(values, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    )


def encode(h, row):
    assert tuple(map(type, row.values())) == (int, int, float, bool, str, str)
    line(
        h,
        [
            str(row["order_id"]),
            row["quantity"],
            format(row["price"], ".2f"),
            row["paid"],
            row["memo"],
            row["comment"],
        ],
    )


def prefix(root):
    with (root / "plain-valid.csv").open("rb") as f:
        return f.read(PREFIX)


def prepare(root, out):
    out.mkdir(exist_ok=True, parents=True)
    manifest = json.loads((root / "fixtures.json").read_text())
    for name, item in manifest.items():
        assert digest(root / name) == item["sha256"]
    (out / "vendor.json").write_bytes(lc.export_contract(Vendor.compile()))
    expected = {}
    for name in dict.fromkeys(name for name, _ in WORK if name != "vendor"):
        path = root / (name + ".csv")
        stride = int(name.split("-")[1]) if name.startswith("stride") else 0
        item = expected[name] = dict(manifest[path.name])
        if stride or name in CASES:
            assert item["sha256"] == (HASHES[stride][0] if stride else CASES[name])
        text, typed, events, failed, raw = (hashlib.sha256() for _ in range(5))
        sink = io.StringIO(newline="")
        writer = csv.writer(sink)
        header = b",".join(s.encode() for s in FIELDS) + b"\r\n"
        offset = len(header)
        raw.update(header)
        with path.open(encoding="utf8", newline="") as f:
            rows = csv.reader(
                f, strict=True, **(DIALECT if name == "alternate" else {})
            )
            assert next(rows) == list(FIELDS)
            for i, row in enumerate(rows, 1):
                qty, oid, price, paid, memo, comment = row
                assert int(oid) == i
                if not stride:
                    line(text, row)
                if not stride and name != "plain-valid":
                    continue
                rejected = bool(stride and i % stride == 0)
                if rejected:
                    assert qty == "oops"
                else:
                    line(typed, [oid, int(qty), price, paid == "true", memo, comment])
                writer.writerow(row)
                block = sink.getvalue().encode()
                sink.seek(0)
                sink.truncate()
                mark = [i - 1, offset, offset + len(block), rejected]
                line(events, mark)
                if rejected:
                    if "firstBytes" not in item:
                        item["firstBytes"] = len(header) + len(block)
                    raw.update(block)
                    line(failed, mark)
                offset += len(block)
        assert i == N
        if not stride:
            item["positional"] = text.hexdigest()
        if stride or name == "plain-valid":
            assert offset == item["bytes"]
            item.update(typed=typed.hexdigest(), events=events.hexdigest())
        if stride:
            item.update(rejected=raw.hexdigest(), locations=failed.hexdigest())
        print(name, "oracle ready", flush=True)

    vendor = out / "vendor.tsv"
    h = hashlib.sha256()
    with vendor.open("wb") as f:
        f.write(
            b'\xef\xbb\xbf# supplier\r\n"version\n1"\r\n External \tpaid\tprice\tissued\tposted\tlabel\r\n'
        )
        f.write(b"units\r\n# batch\r\n\r\n")
        for i in range(1, N + 1):
            flag = "Y" if i % 2 else "N"
            label = '"NA"' if i % 3 else " NA "
            f.write(
                f"{i}\t {flag} \t1.234,50\t01/02/2024\t01/02/2024 12:30:00.123Z\t{label}\r\n".encode()
            )
            line(
                h,
                [
                    str(i),
                    bool(i % 2),
                    "123450",
                    "19754",
                    "1704198600123",
                    "NA" if i % 3 else None,
                ],
            )
    expected["vendor"] = {
        "sha256": digest(vendor),
        "bytes": vendor.stat().st_size,
        "typed": h.hexdigest(),
        "contract": digest(out / "vendor.json"),
    }
    sample = prefix(root)
    records = sample.splitlines(keepends=True)
    ends, offset = [], len(records[0])
    for i, b in enumerate(records[1:101]):
        ends.append([i, offset, offset + len(b)])
        offset += len(b)
    h = hashlib.sha256()
    line(
        h,
        [
            list(FIELDS),
            list(csv.reader(b.decode() for b in records[1:101])),
            ends,
            False,
        ],
    )
    suggest = hashlib.sha256()
    line(suggest, [",", sample.count(b"\n"), [","], None, None, False])
    expected["prefix"] = {
        "bytes": len(sample),
        "sha256": hashlib.sha256(sample).hexdigest(),
        "preview": h.hexdigest(),
        "sniff": suggest.hexdigest(),
    }
    save(out / "oracle.json", expected)


def once(path, model, method, fixture, sample, expected, check):
    if method in SMALL:
        loops = 1 if check else 100
        start = time.perf_counter_ns()
        for _ in range(loops):
            result = (
                lc.csv.preview(sample, rows=100, header=True)
                if method == "preview"
                else lc.csv.sniff(sample)
            )
        seconds = (time.perf_counter_ns() - start) / 1e9 / loops
        value = {"seconds": seconds, "loops": loops}
        if check:
            h = hashlib.sha256()
            line(
                h,
                [result.header, result.rows, result.locations, result.eof]
                if method == "preview"
                else [
                    result.delimiter,
                    result.records,
                    result.candidates,
                    result.quotechar,
                    result.escapechar,
                    result.inconclusive,
                ],
            )
            value["sha256"] = h.hexdigest()
            assert value["sha256"] == expected["prefix"][method]
        return value

    item = expected[fixture]
    stride = int(fixture.split("-")[1]) if fixture.startswith("stride-") else 0
    skipped = N // stride if stride else 0
    dialect = (
        VENDOR if method == "formats" else DIALECT if fixture == "alternate" else {}
    )
    args = {"coerce": True, "options": OPTIONS}
    h, markers, raw = (hashlib.sha256() for _ in range(3))
    header = b"quantity,order_id,price,paid,memo,comment\r\n"
    if method in ("events", "invalid_rows"):
        raw.update(header)
    first = count = delivered = polls = 0
    buf = bytearray(65536)
    start = time.perf_counter_ns()
    if method == "positional":
        stream = lc.csv.open_rows(path, header=True, **dialect)
    else:
        reader = lc.csv.read(path, **dialect)
        if method == "invalid_csv":
            stream = reader.open_invalid_csv(model, **args)
        elif method == "invalid_rows":
            stream = reader.open_invalid_rows(model, include_raw=True, **args)
        elif method == "events":
            stream = reader.open_csv_events(model, include_raw=True, **args)
        elif method == "batches":
            stream = reader.open_valid_batches(model, batch_rows=BATCH, **args)
        else:
            stream = reader.open_valid_rows(
                model, include_source_position=method == "located", **args
            )

    with stream:
        if method == "invalid_csv":
            while count < item["firstBytes"]:
                part = stream.read(item["firstBytes"] - count)
                assert part
                count += len(part)
                if check:
                    raw.update(part)
            first = time.perf_counter_ns()
            while n := stream.readinto(buf):
                count += n
                if check:
                    raw.update(memoryview(buf)[:n])
        else:
            for value in stream:
                if not first:
                    first = time.perf_counter_ns()
                count += 1
                if method == "batches":
                    delivered += len(value)
                    if check:
                        assert 0 < len(value) <= BATCH
                        for row in value:
                            encode(h, row)
                if method == "poll" and count % POLL == 0:
                    snapshot = stream.progress
                    polls += 1
                    assert snapshot.rows_examined == count
                if not check:
                    continue
                if method in ("events", "invalid_rows", "located"):
                    failed = value.kind == "rejected"
                    line(markers, [value.row_index, value.start, value.end, failed])
                    if method != "located":
                        raw.update(value.raw_bytes)
                        assert value.end - value.start == len(value.raw_bytes)
                    if failed:
                        assert (
                            value.error_count == len(value.errors) == 1
                            and not value.truncated
                        )
                        assert (
                            value.errors[0].row == value.row_index
                            and value.errors[0].code == "invalid_token"
                        )
                    else:
                        encode(h, value.row)
                elif method == "formats":
                    line(
                        h,
                        [
                            str(value["id"]),
                            value["paid"],
                            str(int(value["price"] * 100)),
                            str((value["issued"] - date(1970, 1, 1)).days),
                            str(round(value["posted"].timestamp() * 1000)),
                            value["label"],
                        ],
                    )
                elif method == "positional":
                    line(h, value)
                elif method != "batches":
                    encode(h, value)
        report = None if method == "positional" else stream.report
        progress = stream.progress
    end = time.perf_counter_ns()
    assert first and progress.bytes_processed == item["bytes"]
    assert progress.rows_examined == N + (3 if method == "formats" else 0)
    assert progress.rows_rejected == skipped and progress.rows_accepted == N - skipped
    if method == "formats":
        assert (
            progress.comments_skipped,
            progress.rows_skipped_after_header,
            progress.blank_rows_skipped,
        ) == (1, 1, 1)
    if method != "positional":
        assert report is not None
        assert (
            report.rows_examined == progress.rows_examined
            and report.error_count == skipped
        )
        assert len(report.errors) == min(100, skipped)
        assert report.truncated == (skipped > 100)
        assert [(e.row, e.field, e.code) for e in report.errors] == [
            (i * stride - 1, "quantity", "invalid_token")
            for i in range(1, min(100, skipped) + 1)
        ]
        assert [(g.field, g.code, g.count) for g in report.failure_summary] == (
            [("quantity", "invalid_token", skipped)] if skipped else []
        )
    if method == "batches":
        assert delivered == N - skipped and count == (delivered + BATCH - 1) // BATCH
    elif method == "invalid_rows":
        assert count == skipped
    elif method != "invalid_csv":
        assert count == N
    result = {
        "seconds": (end - start) / 1e9,
        "first": (first - start) / 1e9,
        "count": count,
        "rejected": skipped,
        "polls": polls,
        "bytes": progress.bytes_processed,
        "examined": progress.rows_examined,
        "managedBytes": report.workspace.managed_bytes if report else None,
    }
    if check:
        if method not in ("invalid_csv", "invalid_rows"):
            result["sha256"] = h.hexdigest()
            assert (
                h.hexdigest()
                == item["positional" if method == "positional" else "typed"]
            )
        if method in ("events", "located", "invalid_rows"):
            result["locations"] = markers.hexdigest()
            assert (
                markers.hexdigest()
                == item["locations" if method == "invalid_rows" else "events"]
            )
        if method in ("events", "invalid_csv", "invalid_rows"):
            result["raw"] = raw.hexdigest()
            assert (
                raw.hexdigest() == item["sha256" if method == "events" else "rejected"]
            )
    return result


def worker(root, out, mode, name, names, process):
    expected = json.loads((out / "oracle.json").read_text())
    path = out / "vendor.tsv" if name == "vendor" else root / (name + ".csv")
    contract = out / "vendor.json" if name == "vendor" else root / "order.json"
    model = lc.load_contract(contract.read_bytes())
    sample = prefix(root)
    methods = names.split(",")

    def call(method):
        return once(path, model, method, name, sample, expected, mode == "check")

    if mode == "rss":
        gc.collect()
        print("ready", flush=True)
        input()
        result = call(methods[0])
        result["highWaterBytes"] = resource.getrusage(
            resource.RUSAGE_SELF
        ).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
        print(json.dumps(result), flush=True)
        input()
    elif mode == "check":
        print(json.dumps({m: call(m) for m in methods}))
    else:
        runs = []
        for i in range(6):
            order = methods if (int(process) + i) % 2 == 0 else methods[::-1]
            gc.collect()
            runs.append({m: call(m) for m in order})
        print(json.dumps({"warmup": runs[0], "samples": runs[1:]}))


def memory(command):
    with subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    ) as child:
        assert child.stdout.readline().strip() == "ready"
        observer = psutil.Process(child.pid)
        peak = baseline = observer.memory_info().rss
        print("run", file=child.stdin, flush=True)
        count = 0
        while not select.select([child.stdout], [], [], 0.001)[0]:
            peak = max(peak, observer.memory_info().rss)
            count += 1
        peak = max(peak, observer.memory_info().rss)
        result = json.loads(child.stdout.readline())
        print("end", file=child.stdin, flush=True)
        assert child.wait() == 0 and count > 0
    return dict(
        result,
        baselineBytes=baseline,
        sampledPeakBytes=peak,
        deltaBytes=peak - baseline,
        samples=count,
    )


def summarize(record):
    samples = [s for trial in record["timings"] for s in trial["samples"]]
    assert len(samples) == 15 and len(record["rss"]) == 3
    result = {}
    for m, check in record["checks"].items():
        for sample in (
            samples + [t["warmup"] for t in record["timings"]] + record["rss"]
        ):
            for field in (
                "count",
                "bytes",
                "examined",
                "rejected",
                "managedBytes",
                "polls",
            ):
                assert check.get(field) == sample[m].get(field), (m, field)
        fields = ["seconds"] if m in SMALL else ["seconds", "first"]
        result[m] = {field: spread([s[m][field] for s in samples]) for field in fields}
        result[m]["memory"] = {
            k: spread([r[m][k] for r in record["rss"]])
            for k in (
                "sampledPeakBytes",
                "baselineBytes",
                "deltaBytes",
                "highWaterBytes",
            )
        }
    if "poll" in record["checks"]:
        result["poll_over_plain"] = spread(
            [s["poll"]["seconds"] / s["plain"]["seconds"] for s in samples]
        )
    return result


def run(root, out, mode):
    expected = json.loads((out / "oracle.json").read_text())
    assert digest(out / "vendor.tsv") == expected["vendor"]["sha256"]
    assert digest(out / "vendor.json") == expected["vendor"]["contract"]
    assert hashlib.sha256(prefix(root)).hexdigest() == expected["prefix"]["sha256"]
    for name in {n for n, _ in WORK} - {"vendor"}:
        assert digest(root / (name + ".csv")) == expected[name]["sha256"]

    commands = {
        "python": [sys.executable, str(HERE)],
        "node": ["node", "--expose-gc", str(HERE.with_suffix(".cjs"))],
    }
    for name, methods in WORK:
        key = "-".join([*methods, name])
        verified = {}
        for lang, cmd in commands.items():
            path = out / f"{lang}-{key}.json"

            def command(action, subset=methods, trial=0, cmd=cmd, name=name):
                return [
                    *cmd,
                    str(root),
                    str(out),
                    action,
                    name,
                    ",".join(subset),
                    str(trial),
                ]

            if mode == "resume" and path.exists():
                record = json.loads(path.read_text())
            else:
                checks = json.loads(subprocess.check_output(command("check")))
                print(time.strftime("%H:%M:%S"), lang, key, "verified", flush=True)
                record = {"checks": checks, "timings": [], "rss": []}
                save(path, record)
            verified[lang] = {
                m: {
                    k: v
                    for k, v in c.items()
                    if k not in ("seconds", "first", "managedBytes")
                }
                for m, c in record["checks"].items()
            }
            if mode == "verify":
                continue
            for i in range(len(record["timings"]), 3):
                record["timings"].append(
                    json.loads(subprocess.check_output(command("time", methods, i)))
                )
                save(path, record)
            for i in range(len(record["rss"]), 3):
                order = methods if i % 2 else methods[::-1]
                record["rss"].append({m: memory(command("rss", [m])) for m in order})
                save(path, record)
            record["summary"] = summarize(record)
            save(path, record)
            print(
                time.strftime("%H:%M:%S"),
                lang,
                key,
                {
                    m: round(record["summary"][m]["seconds"]["median"], 6)
                    for m in methods
                },
                flush=True,
            )
        assert verified["python"] == verified["node"], verified


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions are required")
    data, results, action, *args = sys.argv[1:]
    data, results = Path(data).resolve(), Path(results).resolve()
    if action == "prepare":
        prepare(data, results)
    elif action in ("run", "resume", "verify"):
        run(data, results, action)
    else:
        worker(data, results, action, *args)
