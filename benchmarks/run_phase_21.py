"""Python CSV V6 file workflows. Run with an installed release build.

python benchmarks/run_phase_21.py /tmp/csv-v6 prepare
python benchmarks/run_phase_21.py /tmp/csv-v6 run
python benchmarks/run_phase_21.py /tmp/csv-v6 summary > csv-v6.json

Use a fresh scratch directory. Timings, verification and RSS use separate
processes. Only file definitions are shared with the research fixtures.
"""

import csv
import gc
import hashlib
import json
import resource
import statistics
import subprocess
import sys
import time
from functools import partial
from pathlib import Path

import licanius as lc
from check_phase_21 import FIELDS, HASHES, Order
from csv_validation.workloads import write_fixture

HERE = Path(__file__).resolve()
N = 1_000_000
OPTIONS = lc.ValidationOptions(max_errors=100, summarize=True)
CASES = {
    "plain-valid": "d2350d646a59ff3cf82707e3c7db5a28fb2cf530bdfb22d7fbc970b6cae29855",
    "quoted-sparse": "895c0c3a75199c2041d87bbb9817149b5bf58596be375c924da4fe91ace5e42c",
    "dense-invalid": "ec4ac324ea20eafc41eff5887d81fe4f5105103593c0c0f5265483cff61f1ddd",
    "quoted-valid": "031aa9f44ce7debe23279b6d5190df5a5fcca5d752322612e9837e03c20b121d",
    "late-invalid": "38c2f17acf554636fbf79487f5fe5e2c4ee007b2a007ba29b71c1f6510c93370",
}
DIALECT = {"delimiter": "|", "quotechar": "'", "escapechar": "\\", "doublequote": False}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def prepare(directory):
    directory.mkdir(exist_ok=True, parents=True)
    for case, expected in CASES.items():
        path = directory / f"{case}.csv"
        write_fixture(path, case, N)
        assert digest(path) == expected, case
        print(case, path.stat().st_size, flush=True)
    for stride, (original, accepted) in HASHES.items():
        path = directory / f"stride-{stride}.csv"
        golden = directory / f"accepted-{stride}.csv"
        with (
            path.open("w", newline="", encoding="utf-8") as f,
            golden.open("w", newline="", encoding="utf-8") as g,
        ):
            source, reference = csv.writer(f), csv.writer(g)
            for writer in (source, reference):
                writer.writerow(FIELDS)
            for i in range(1, N + 1):
                row = (
                    "oops" if i % stride == 0 else i % 20 + 1,
                    i,
                    f"{i % 491}.{i % 100:02}",
                    "true" if i % 3 else "false",
                    'priority, "west"\r\n東京' if i % 7 == 0 else "shipment",
                    "" if i % 5 else f"batch-{i % 13}",
                )
                source.writerow(row)
                if i % stride:
                    reference.writerow(row)
        assert digest(path) == original and digest(golden) == accepted
        print(path.name, path.stat().st_size, flush=True)
    with (directory / "alternate.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, **DIALECT)
        writer.writerow(FIELDS)
        for i in range(1, N + 1):
            writer.writerow(
                (
                    i % 20 + 1,
                    i,
                    f"{i % 491}.{i % 100:02}",
                    "true",
                    "priority|O'Brien\r\n東京" if i % 7 == 0 else "shipment",
                    "",
                )
            )
    manifest = {
        p.name: {"bytes": p.stat().st_size, "sha256": digest(p)}
        for p in directory.glob("*.csv")
    }
    (directory / "fixtures.json").write_text(json.dumps(manifest, indent=2))


def file_call(path, op, method, model):
    dialect = DIALECT if path.stem == "alternate" else {}
    if method == "native":
        reader = lc.csv.read(path, chunk_bytes=65536, **dialect)
        return check(reader, op, model)
    with path.open("r", encoding="utf-8", newline="", buffering=65536) as f:
        if method == "reader":
            rows = csv.reader(f, strict=True, **dialect)
            next(rows)
            return None, sum(1 for _ in rows)
        rows = csv.DictReader(f, strict=True, **dialect)
        if method == "dict":
            return None, sum(1 for _ in rows)
        return check(lc.records.read(rows), op, model)


def check(reader, op, model):
    if op == "normalize":
        return reader.normalize(
            model, coerce=True, options=OPTIONS, max_output_bytes=2**30
        )
    return reader.validate(model, coerce=True, options=OPTIONS), None


def verify_report(report, case):
    groups = []
    details = []
    if case == "dense-invalid":
        groups = [
            ("quantity", "out_of_range", N),
            ("price", "lower_bound", N),
            ("paid", "invalid_token", N),
        ]
        details = [(i, field, code) for i in range(34) for field, code, _ in groups][
            :100
        ]
    elif case in ("quoted-sparse", "late-invalid"):
        stride = 1009 if case == "quoted-sparse" else N
        groups = [("quantity", "invalid_token", N // stride)]
        details = [
            (i - 1, "quantity", "invalid_token") for i in range(stride, N + 1, stride)
        ][:100]
    assert report.rows_examined == N and report.error_count == sum(g[2] for g in groups)
    assert report.valid == (not groups) and report.truncated == (
        report.error_count > 100
    )
    assert [(e.row, e.field, e.code) for e in report.errors] == details
    assert [(s.field, s.code, s.count) for s in report.failure_summary] == groups


def verify_file(path, op, model):
    report, result = file_call(path, op, "native", model)
    other, ref = file_call(path, op, "records", model)
    verify_report(report, path.stem)
    for key in (
        "operation",
        "stage",
        "status",
        "rows_examined",
        "error_count",
        "truncated",
        "errors",
        "failure_summary",
    ):
        assert getattr(other, key) == getattr(report, key), key
    charge = 0
    if op == "normalize" and report.valid:
        assert len(result) == len(ref) == N
        fixed = 64 + 8 + sum(48 + len(k) for k in model.fields) + 4 * 32 + 2 * 64
        charge = 64 + N * fixed
        for i, (row, reference) in enumerate(zip(result, ref, strict=True), 1):
            assert tuple(row) == tuple(reference) == model.fields
            assert row == reference and tuple(map(type, row.values())) == tuple(
                map(type, reference.values())
            )
            assert tuple(map(type, row.values())) == (int, int, float, bool, str, str)
            assert row["order_id"] == i and row["quantity"] == i % 20 + 1
            assert (
                row["price"] == float(f"{i % 491}.{i % 100:02}")
                and row["paid"]
                and row["comment"] == ""
            )
            assert row["memo"] == (
                'priority, "west"\r\n東京'
                if path.stem == "quoted-valid" and i % 7 == 0
                else "shipment"
            )
            charge += len(row["memo"].encode())
    else:
        assert result is ref is None
    return {
        "errors": report.error_count,
        "retained": len(report.errors),
        "output_charge": charge,
        "native": report.workspace.categories,
        "records": other.workspace.categories,
    }


def file_worker(path, op, methods, process):
    model = Order.compile()
    samples = []
    for index in range(6):
        pair = {}
        for method in methods if (index + process) % 2 else methods[::-1]:
            gc.collect()
            start = time.perf_counter_ns()
            report, out = file_call(path, op, method, model)
            pair[method] = (time.perf_counter_ns() - start) / 1e9
            if report is None:
                assert out == N
            else:
                verify_report(report, path.stem)
                if op == "normalize" and report.valid:
                    assert len(out) == N and out[-1]["order_id"] == N
                else:
                    assert out is None
            del report, out
        samples.append(pair)
    return {"warmup": samples[0], "samples": samples[1:]}


def worker(directory, *args):
    result = subprocess.check_output(
        [sys.executable, str(HERE), str(directory), *map(str, args)], text=True
    )
    return json.loads(result)


def save(directory, name, value):
    (directory / f"{name}.json").write_text(json.dumps(value, indent=2))
    print(time.strftime("%H:%M:%S"), name, flush=True)


def frame_call(path, method, model):
    import numpy as np
    import pandas as pd
    import pyarrow as pa

    assert pd.__version__ == "2.3.3" and pa.__version__ == "23.0.1"
    fmt = {"engine": "c", "dtype": pd.ArrowDtype(pa.string()), "na_filter": False}
    if method == "native":
        with lc.csv.read(path, chunk_bytes=65536).open_valid_csv(
            model, coerce=True, options=OPTIONS
        ) as stream:
            frame = pd.read_csv(stream, **fmt)
            r = stream.report
            return (
                frame,
                (r.rows_examined, r.error_count, stream.rows_skipped),
                r.workspace.categories,
            )

    whole = pd.read_csv(path, **fmt)
    keep = np.ones(len(whole), dtype=bool)
    capacity = 8192
    opts = lc.ValidationOptions(max_errors=capacity * len(FIELDS), summarize=True)
    sources = dict.fromkeys(("quantity", "order_id", "price", "paid"), lc.Utf8)

    def readers():
        if method == "arrow":
            table = pa.Table.from_pandas(whole, preserve_index=False).select(
                model.fields
            )
            for batch in table.to_batches(max_chunksize=capacity):
                yield batch.num_rows, lc.arrow.read(batch, text_sources=sources)
        else:
            for start in range(0, len(whole), capacity):
                frame = whole.iloc[start : start + capacity]
                columns = frame.to_dict("list")
                keys = tuple(columns)
                yield (
                    len(frame),
                    lc.records.read(
                        dict(zip(keys, row, strict=True))
                        for row in zip(*columns.values(), strict=True)
                    ),
                )

    offset = errors = peak = 0
    for count, reader in readers():
        report = reader.validate(model, options=opts, coerce=True)
        assert report.rows_examined == count and not report.truncated
        keep[offset : offset + count][
            np.fromiter((e.row for e in report.errors), dtype=np.intp)
        ] = False
        offset += count
        errors += report.error_count
        if report.workspace.managed_bytes > peak:
            peak = report.workspace.managed_bytes
            categories = report.workspace.categories
    result = whole.loc[keep]
    result.index = pd.RangeIndex(len(result))
    return result, (offset, errors, len(whole) - len(result)), categories


def timed_frame(path, method, model, verify=False):
    import pandas as pd
    import pyarrow as pa

    start = time.perf_counter_ns()
    frame, counts, categories = frame_call(path, method, model)
    seconds = (time.perf_counter_ns() - start) / 1e9
    stride = int(path.stem.split("-")[1])
    assert counts == (N, N // stride, N // stride) and len(frame) == N - N // stride
    if verify:
        golden = pd.read_csv(
            path.with_name(f"accepted-{stride}.csv"),
            engine="c",
            dtype=pd.ArrowDtype(pa.string()),
            na_filter=False,
        )
        pd.testing.assert_frame_equal(frame, golden, check_exact=True)
    return seconds, frame, categories


def load_frame(path, method):
    """Diagnostic only. No filtering or validation included."""
    import pandas as pd
    import pyarrow as pa

    stride = int(path.stem.split("-")[1])
    if method == "accepted":
        path = path.with_name(f"accepted-{stride}.csv")
    start = time.perf_counter_ns()
    frame = pd.read_csv(
        path, engine="c", dtype=pd.ArrowDtype(pa.string()), na_filter=False
    )
    seconds = (time.perf_counter_ns() - start) / 1e9
    assert len(frame) == (N if method == "whole" else N - N // stride)
    return seconds, frame


def stream_run(path, model, verify=False, *, slow=False):
    dialect = DIALECT if path.stem == "alternate" else {}
    checksum = hashlib.sha256()
    start = time.perf_counter_ns()
    with lc.csv.read(path, **dialect).open_valid_rows(
        model, coerce=True, options=OPTIONS
    ) as stream:
        first = next(stream)
        latency = time.perf_counter_ns() - start
        if verify:
            from itertools import chain

            count = 0
            for count, row in enumerate(chain((first,), stream), 1):
                if slow and count % 8192 == 0:
                    time.sleep(0.001)
                assert tuple(row) == model.fields
                assert tuple(map(type, row.values())) == (
                    int,
                    int,
                    float,
                    bool,
                    str,
                    str,
                )
                checksum.update(repr(tuple(row.values())).encode())
        elif slow:
            count = 1
            for count, row in enumerate(stream, 2):
                if count % 8192 == 0:
                    time.sleep(0.001)
        else:
            count = 1 + sum(1 for _ in stream)
        report, skipped = stream.report, stream.rows_skipped
    seconds = (time.perf_counter_ns() - start) / 1e9
    verify_report(report, path.stem)
    assert count == N - skipped and skipped == report.error_count
    if verify:
        expected = hashlib.sha256()
        for i in range(1, N + 1):
            if path.stem == "quoted-sparse" and i % 1009 == 0:
                continue
            memo = "shipment"
            if i % 7 == 0 and path.stem != "plain-valid":
                memo = (
                    "priority|O'Brien\r\n東京"
                    if dialect
                    else 'priority, "west"\r\n東京'
                )
            expected.update(
                repr(
                    (i, i % 20 + 1, float(f"{i % 491}.{i % 100:02}"), True, memo, "")
                ).encode()
            )
        assert checksum.digest() == expected.digest()
    return (
        seconds,
        latency / 1e9,
        report.workspace.categories,
        checksum.hexdigest() if verify else None,
    )


def byte_stream(path, model, verify=False):
    stride = int(path.stem.split("-")[1])
    # The first row in both pinned files is accepted and contains no quotes.
    prefix = b"quantity,order_id,price,paid,memo,comment\r\n2,1,1.01,true,shipment,\r\n"
    checksum = hashlib.sha256()
    window = bytearray(65536)
    start = time.perf_counter_ns()
    with lc.csv.read(path).open_valid_csv(
        model, coerce=True, options=OPTIONS
    ) as stream:
        head = bytearray()
        while len(head) < len(prefix):
            chunk = stream.read(len(prefix) - len(head))
            assert chunk, "unexpected EOF before first accepted row"
            head.extend(chunk)
        latency = time.perf_counter_ns() - start
        assert head == prefix
        checksum.update(head)
        length = len(head)
        while n := stream.readinto(window):
            length += n
            if verify:
                checksum.update(memoryview(window)[:n])
        report, skipped = stream.report, stream.rows_skipped
    seconds = (time.perf_counter_ns() - start) / 1e9
    assert report.rows_examined == N and report.error_count == skipped == N // stride
    assert length == path.with_name(f"accepted-{stride}.csv").stat().st_size
    if verify:
        assert checksum.hexdigest() == HASHES[stride][1]
        assert [(s.field, s.code, s.count) for s in report.failure_summary] == [
            ("quantity", "invalid_token", skipped)
        ]
    return (
        seconds,
        latency / 1e9,
        report.workspace.categories,
        checksum.hexdigest() if verify else None,
    )


def load_peer(path, method, model):
    import pyarrow as pa

    if method == "pyarrow":
        import pyarrow.csv as pacsv

        table = pacsv.read_csv(
            path,
            # PyArrow 23.0.1 loses the embedded LF at offset 18 MiB in
            # quoted-sparse with default blocks. Check every cell before timing.
            read_options=pacsv.ReadOptions(
                use_threads=False,
                block_size=(4 if path.stem == "quoted-sparse" else 1) * 2**20,
            ),
            parse_options=pacsv.ParseOptions(newlines_in_values=True),
            convert_options=pacsv.ConvertOptions(
                column_types=dict.fromkeys(FIELDS, pa.string()),
                strings_can_be_null=False,
            ),
        )
    else:
        import polars as pl

        table = pl.read_csv(
            path, infer_schema=False, missing_utf8_is_empty_string=True, n_threads=1
        ).to_arrow()
        # The same model declares ordinary UTF-8 strings, including memo and
        # comment. Include the Polars offset-width conversion inside timing.
        table = table.cast(pa.schema([(k, pa.string()) for k in FIELDS]))
    return table.select(model.fields)


def peer_call(path, method, model, verify=False):
    sources = dict.fromkeys(("quantity", "order_id", "price", "paid"), lc.Utf8)
    start = time.perf_counter_ns()
    if method == "native":
        report, _ = file_call(path, "validate", method, model)
    else:
        table = load_peer(path, method, model)
        report = lc.arrow.read(table, text_sources=sources).validate(
            model, coerce=True, options=OPTIONS
        )
    seconds = (time.perf_counter_ns() - start) / 1e9
    verify_report(report, path.stem)
    if verify and method != "native":
        reference, _ = file_call(path, "validate", "records", model)
        assert (
            report.errors == reference.errors
            and report.failure_summary == reference.failure_summary
        )
        # Confirm the parsers agree even on ignored differences like CRLF
        # versus LF within quoted notes and empty versus null comments.
        with path.open(encoding="utf-8", newline="") as handle:
            raw = csv.DictReader(handle, strict=True)
            for batch in table.to_batches(max_chunksize=8192):
                for row in batch.to_pylist():
                    assert row == next(raw)
            assert next(raw, None) is None
    return seconds, report.workspace.categories


def auxiliary(path, op, method, mode, process):
    if op == "peer":
        if "polars" in method:
            import polars as pl

            assert pl.__version__ == "1.39.3"
        if method != "native":
            import pyarrow.csv

            assert pyarrow.__version__ == "23.0.1"
    if op in ("pandas", "load"):
        import pandas as pd
        import pyarrow as pa

        assert pd.__version__ == "2.3.3" and pa.__version__ == "23.0.1"

    model = Order.compile()
    stream = byte_stream if op == "bytes" else stream_run
    if op == "slow":
        stream = partial(stream_run, slow=True)
    if mode == "check":
        if op == "peer":
            return {
                "workspace": peer_call(path, method, model, verify=True)[1],
                "exact": True,
            }
        if op == "pandas":
            _, frame, categories = timed_frame(path, method, model, verify=True)
            return {
                "rows": len(frame),
                "frame_bytes": int(frame.memory_usage(index=True, deep=True).sum()),
                "workspace": categories,
                "exact": True,
            }
        return {"digest": stream(path, model, verify=True)[3]}
    if mode == "rss":
        gc.collect()
        print("ready", flush=True)
        input()
        if op == "pandas":
            _, output, categories = timed_frame(path, method, model)
        elif op == "load":
            _, output = load_frame(path, method)
            categories = []
        elif op == "peer":
            _, categories = peer_call(path, method, model)
        elif op in ("typed", "bytes", "slow"):
            _, _, categories, _ = stream(path, model)
        else:
            report, output = file_call(path, op, method, model)
            if report is None:
                assert output == N
                categories = []
            else:
                verify_report(report, path.stem)
                categories = report.workspace.categories
        high = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        print(
            json.dumps(
                {
                    "workspace": categories,
                    "hwm_bytes": high if sys.platform == "darwin" else high * 1024,
                }
            ),
            flush=True,
        )
        input()  # Retain result until the parent takes its last sample.
        return
    samples = []
    methods = method.split(",")
    for i in range(6):
        sample = {}
        for name in methods if (process + i) % 2 else methods[::-1]:
            gc.collect()
            if op == "peer":
                sample[name], _ = peer_call(path, name, model)
            elif op == "pandas":
                sample[name], frame, _ = timed_frame(path, name, model)
                del frame
            elif op == "load":
                sample[name], frame = load_frame(path, name)
                del frame
            else:
                sample[name], sample["first"], _, _ = stream(path, model)
        samples.append(sample)
    return {"warmup": samples[0], "samples": samples[1:]}


def memory(directory, op, case, method):
    import select

    import psutil

    cmd = [
        sys.executable,
        str(HERE),
        str(directory),
        "aux",
        op,
        case,
        method,
        "rss",
        "0",
    ]
    with subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    ) as p:
        assert p.stdout.readline().strip() == "ready"
        observer = psutil.Process(p.pid)
        peak = baseline = observer.memory_info().rss
        p.stdin.write("start\n")
        p.stdin.flush()
        count = 0
        while not select.select([p.stdout], [], [], 0.001)[0]:
            peak = max(peak, observer.memory_info().rss)
            count += 1
        peak = max(peak, observer.memory_info().rss)
        stats = json.loads(p.stdout.readline())
        p.stdin.write("end\n")
        p.stdin.flush()
        assert p.wait() == 0
    return dict(
        stats,
        baseline_bytes=baseline,
        sampled_peak_bytes=peak,
        delta_bytes=peak - baseline,
        samples=count,
    )


SOURCES = ["plain-valid", "quoted-valid", "alternate"]
FILTERS = ["stride-1009", "stride-2"]
FILES = [
    (
        "validate",
        ["plain-valid", "quoted-sparse", "dense-invalid"],
        ["native", "records"],
    ),
    (
        "normalize",
        ["plain-valid", "quoted-valid", "late-invalid"],
        ["native", "records"],
    ),
    ("validate", ["alternate"], ["native", "records"]),
    ("parse", SOURCES, ["reader", "dict"]),
]
EXTRA = [
    ("bytes", FILTERS, ["native"]),
    ("typed", [*SOURCES, "quoted-sparse"], ["native"]),
    ("pandas", FILTERS, ["native", "arrow", "records"]),
    ("peer", ["plain-valid", "quoted-sparse"], ["native", "pyarrow", "polars"]),
]
SUPPLEMENT = [
    ("load", FILTERS, ["whole", "accepted"]),
    ("slow", ["alternate"], ["native"]),
]


def run_times(directory, suite):
    for op, cases, methods in suite:
        for case in cases:
            name = f"{op}-{case}"
            if op in ("validate", "normalize"):
                save(directory, name + "-check", worker(directory, "verify", op, case))
            elif op not in ("parse", "load"):
                for method in methods:
                    checked = worker(directory, "aux", op, case, method, "check", 0)
                    if op == "slow":
                        reference = directory / f"typed-{case}-native-check.json"
                        assert checked == json.loads(reference.read_text())
                    save(directory, f"{name}-{method}-check", checked)
            for i in range(3):
                group = ",".join(methods)
                if op in ("parse", "validate", "normalize"):
                    sample = worker(directory, "time", op, case, group, i)
                else:
                    sample = worker(directory, "aux", op, case, group, "time", i)
                save(directory, f"{name}-{i}", sample)


def run_memory(directory, suite):
    for op, cases, methods in suite:
        for case in cases:
            results = []
            for i in range(3):
                order = methods if i % 2 else methods[::-1]
                results.append({m: memory(directory, op, case, m) for m in order})
            save(directory, f"rss-{op}-{case}", results)


def distribution(values):
    ordered = sorted(values)
    return {
        "min": ordered[0],
        "median": statistics.median(ordered),
        "max": ordered[-1],
        "p90": ordered[(9 * len(values) - 1) // 10] if len(values) >= 10 else None,
    }


def summarize(directory):
    raw = {p.stem: json.loads(p.read_text()) for p in sorted(directory.glob("*.json"))}
    cases = {}
    for key in raw:
        if not key.endswith("-0"):
            continue
        name = key[:-2]
        samples = [s for i in range(3) for s in raw[f"{name}-{i}"]["samples"]]
        assert len(samples) == 15
        times = {m: distribution([s[m] for s in samples]) for m in samples[0]}
        memory_runs = raw[f"rss-{name}"]
        rss = {
            m: {
                k: statistics.median(r[m][k] for r in memory_runs)
                for k in (
                    "baseline_bytes",
                    "sampled_peak_bytes",
                    "delta_bytes",
                    "hwm_bytes",
                )
            }
            for m in memory_runs[0]
        }
        item = cases[name] = {"seconds": times, "rss": rss}
        if "records" in times:
            item["paired_records_over_native"] = distribution(
                [r["records"] / r["native"] for r in samples]
            )
        if "arrow" in times:
            item["paired_native_over_arrow"] = distribution(
                [r["native"] / r["arrow"] for r in samples]
            )
            item["peak_reduction"] = {
                k: 1 - rss["native"][k] / rss["arrow"][k]
                for k in ("sampled_peak_bytes", "hwm_bytes")
            }
        if "pyarrow" in times:
            for method in ("pyarrow", "polars"):
                item[f"paired_{method}_over_native"] = distribution(
                    [r[method] / r["native"] for r in samples]
                )
    assert set(cases) == {
        f"{op}-{case}" for op, names, _ in FILES + EXTRA + SUPPLEMENT for case in names
    }
    return {"summary": cases, "raw": raw}


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit(
            "The benchmark requires Python assertions for correctness checks."
        )
    directory, action, *args = sys.argv[1:]
    directory = Path(directory)
    if action == "prepare":
        prepare(directory)
    elif action in ("run", "files", "extra", "memory", "supplement"):
        if action in ("run", "files"):
            run_times(directory, FILES)
        if action in ("run", "extra"):
            run_times(directory, EXTRA)
        if action in ("run", "memory"):
            run_memory(directory, FILES + EXTRA)
        if action in ("run", "supplement"):
            run_times(directory, SUPPLEMENT)
            run_memory(directory, SUPPLEMENT)
    elif action == "summary":
        print(json.dumps(summarize(directory), indent=2))
    elif action == "aux":
        op, case, method, mode, index = args
        result = auxiliary(directory / f"{case}.csv", op, method, mode, int(index))
        if mode != "rss":
            print(json.dumps(result))
    elif action == "verify":
        op, case = args
        print(json.dumps(verify_file(directory / f"{case}.csv", op, Order.compile())))
    elif action == "time":
        op, case, methods, index = args
        print(
            json.dumps(
                file_worker(
                    directory / f"{case}.csv", op, methods.split(","), int(index)
                )
            )
        )
