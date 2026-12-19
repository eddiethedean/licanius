#!/usr/bin/env python3
"""Paired end-to-end benchmarks of installed Licanius Python record APIs."""

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
from datetime import date, datetime, timedelta, timezone
from decimal import Context, Decimal, Inexact
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter_ns
from typing import Annotated


CAP = 100
VERSIONS = ("0.8.0", "0.8.1", "0.9.0")
CASES = (
    ("typed-ledger", 100_000, "valid", "report"),
    ("typed-ledger", 1_000_000, "valid", "report"),
    ("typed-ledger", 1_000_000, "sparse", "report"),
    ("typed-ledger", 100_000, "valid", "normalize"),
    ("numeric-text", 100_000, "valid", "report"),
    ("numeric-text", 100_000, "valid", "normalize"),
    ("host-parser-ledger", 100_000, "valid", "normalize"),
    ("rich-text-ledger", 100_000, "valid", "report"),
    ("rich-text-ledger", 100_000, "valid", "normalize"),
    ("rich-text-ledger", 100_000, "sparse", "report"),
    ("rich-text-ledger", 100_000, "sparse", "normalize"),
    ("rich-text-nested", 100_000, "mixed", "normalize"),
    ("rich-text-day", 100_000, "valid", "report"),
    ("rich-text-day", 100_000, "valid", "normalize"),
    ("rich-text-posted", 100_000, "valid", "report"),
    ("rich-text-posted", 100_000, "valid", "normalize"),
    ("rich-text-amount", 100_000, "valid", "report"),
    ("rich-text-amount", 100_000, "valid", "normalize"),
)
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
DAY = date(2024, 2, 1)
CENT = Decimal("0.01")
DECIMAL_CONTEXT = Context(prec=76, traps=[Inexact])
COEFFICIENT_BASE = 10**75


def payload(i, fields, text, bad=False):
    """Generate from integer/date expectations, independently of Licanius."""
    values = {}
    for field in fields:
        if field == "day":
            value = DAY + timedelta(days=i % 28)
            values[field] = ("1900-02-29" if bad else value.isoformat()) if text else value
        elif field == "posted":
            value = EPOCH + timedelta(microseconds=i if text or not bad else -1)
            values[field] = (
                "1970-01-01T00:00:00.000000001Z" if bad else value.isoformat().replace("+00:00", "Z")
            ) if text else value
        elif field == "amount":
            coefficient = COEFFICIENT_BASE + 5 * i + int(bad)
            value = Decimal(f"{coefficient}e-2")
            values[field] = format(value, "f") + "00" if text else value
    return values


def parse_host(rows, schema):
    """Valid-fixture application parser with an independently checked output."""
    normalized = [
        {
            "day": date.fromisoformat(row["day"]),
            "posted": datetime.fromisoformat(row["posted"]).astimezone(timezone.utc),
            "amount": Decimal(row["amount"]).quantize(CENT, context=DECIMAL_CONTEXT),
        }
        for row in rows
    ]
    return legacy(schema).validate_rows(normalized, max_errors=CAP), normalized


def setup_case(lc, case):
    import licanius_arrow as lca

    route, count, density, operation = case
    numeric = route == "numeric-text"
    nested = route == "rich-text-nested"
    typed = route == "typed-ledger"
    external = route == "host-parser-ledger"

    if numeric:
        annotations = {"order_id": lc.UInt64, "units": lc.UInt16, "active": lc.Bool}
        def fixture(i):
            return {"order_id": str(2**53 + 1 + i), "units": "42", "active": "true"}
        def expected(i):
            return {"order_id": 2**53 + 1 + i, "units": 42, "active": True}
    else:
        annotations = {
            "day": date,
            "posted": Annotated[datetime, lc.Timestamp("ns", timezone="UTC"), lc.Ge(lc.Ticks(0))],
            "amount": Annotated[Decimal, lca.Decimal256(76, 2), lc.MultipleOf(lc.Coefficient(5))],
        }
        scalar = route.removeprefix("rich-text-")
        if scalar in annotations:
            annotations = {scalar: annotations[scalar]}
        fields = list(annotations)

        def fixture(i):
            text = not typed and (not nested or i % 10 == 0)
            entry = payload(i, fields, text, bad=density == "sparse" and i % 1000 == 999)
            return {"entries": [entry], "id": i} if nested else entry

        def expected(i):
            entry = payload(i, fields, False)
            return {"entries": [entry], "id": i} if nested else entry

    model = type("Entry", (lca.Model,), {"__annotations__": annotations})
    if nested:
        model = type("Ledger", (lca.Model,), {"__annotations__": {"entries": list[model], "id": lc.UInt64}})
    schema = model.compile()
    rows = [fixture(i) for i in range(count)]

    expected_codes = []
    if density == "sparse":
        expected_codes = ([("posted", "lower_bound"), ("amount", "not_multiple_of")] if typed else
                          [("day", "invalid_token"), ("posted", "precision_loss"), ("amount", "not_multiple_of")])
    findings = count // 1000 * len(expected_codes)
    prefix = [(i, field, code) for i in range(999, count, 1000) for field, code in expected_codes][:CAP]
    returns_rows = operation == "normalize"
    if external:
        call = lambda: parse_host(rows, schema)
    elif returns_rows:
        call = lambda: legacy(schema).coerce_rows(rows, max_errors=CAP)
    else:
        call = lambda: legacy(schema).validate_rows(rows, max_errors=CAP, coerce=not typed)

    def check(result, *, all_values=False):
        report, normalized = result if returns_rows else (result, None)
        assert report.rows_examined == count and report.error_count == findings
        assert report.valid == (findings == 0) and report.truncated == (findings > CAP)
        assert [(item.row, item.field, item.code) for item in report.errors] == prefix
        assert report.failure_summary is None
        if returns_rows and not findings:
            assert len(normalized) == count
            if typed:
                assert normalized is rows
            else:
                indices = range(count) if all_values else (0, count // 2, count - 2, count - 1)
                for i in indices:
                    want = expected(i)
                    assert normalized[i] == want
                    if not numeric:
                        record = normalized[i]["entries"][0] if nested else normalized[i]
                        if "amount" in record:
                            assert type(record["amount"]) is Decimal and record["amount"].as_tuple().exponent == -2
                        if "posted" in record:
                            assert type(record["posted"]) is datetime and record["posted"].tzinfo is timezone.utc
                        if "day" in record:
                            assert type(record["day"]) is date
                    if nested:
                        assert (normalized[i] is rows[i]) == (i % 10 != 0)
        else:
            assert normalized is None
        return report.managed_bytes, len(normalized) if normalized is not None else 0

    return call, check


def run_worker(installed, round_index, repeats):
    import licanius as lc
    import licanius_arrow as lca

    assert version("licanius") == installed
    assert Path(lc.__file__).is_relative_to(Path(os.environ["PYTHONPATH"]))

    class Probe(lca.Model):
        day: date
        posted: Annotated[datetime, lc.Timestamp("ns", timezone="UTC")]
        amount: Annotated[Decimal, lca.Decimal256(76, 2)]

    probe_schema = Probe.compile()
    probe_report = legacy(probe_schema).validate_rows([payload(0, ("day", "posted", "amount"), True)], coerce=True)
    assert probe_report.valid == (installed == "0.9.0")
    if installed != "0.9.0":
        assert [entry.code for entry in probe_report.errors] == ["type_mismatch"] * 3

    selected = CASES[round_index * 6:] + CASES[:round_index * 6]
    result = {}
    for case in selected:
        route, count, density, operation = case
        key = f"{route}:{count}:{density}:{operation}"
        if route.startswith("rich-text") and installed != "0.9.0":
            result[key] = {"status": "unsupported", "probe_codes": [e.code for e in probe_report.errors]}
            continue
        call, check = setup_case(lc, case)
        capacity, returned = check(call(), all_values=True)
        assert check(call()) == (capacity, returned)
        times = []
        for _ in range(repeats):
            start = perf_counter_ns()
            output = call()
            times.append(perf_counter_ns() - start)
            assert check(output) == (capacity, returned)
            del output
        result[key] = {
            "status": "measured",
            "elapsed_ns": times,
            "managed_bytes": capacity,
            "retained_rows": returned,
            "source_rows": count,
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--worker", nargs=2, metavar=("VERSION", "ROUND"))
    parser.add_argument("wheels", nargs="*", type=Path)
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(run_worker(args.worker[0], int(args.worker[1]), args.repeats)))
        return
    if args.output is None or len(args.wheels) != len(VERSIONS) or min(args.rounds, args.repeats) < 1:
        parser.error("give --output and paths to the 0.8.0, 0.8.1 and 0.9.0 wheels in that order")
    metadata = {
        "platform": platform.platform(), "python": sys.version, "error_cap": CAP,
        "rounds": args.rounds, "timed_calls_per_case_each_process": args.repeats,
        "wheel_installations": {},
    }
    with tempfile.TemporaryDirectory(prefix="licanius-records-") as directory:
        installations = {}
        for ver, wheel in zip(VERSIONS, args.wheels, strict=True):
            assert wheel.name.startswith(f"licanius-{ver}-")
            install = Path(directory) / ver
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "--quiet", "--no-cache-dir", "--no-index",
                 "--no-deps", "--target", str(install), str(wheel.resolve())], check=True,
            )
            installations[ver] = install
            metadata["wheel_installations"][ver] = {
                "filename": wheel.name, "sha256": sha256(wheel.read_bytes()).hexdigest(),
            }
        trials = {ver: [] for ver in VERSIONS}
        order = []
        for round_index in range(args.rounds):
            rotation = round_index % len(VERSIONS)
            sequence = VERSIONS[rotation:] + VERSIONS[:rotation]
            order.append(sequence)
            for ver in sequence:
                print(f"round {round_index + 1}/{args.rounds}, {ver}", file=sys.stderr, flush=True)
                output = subprocess.check_output(
                    [sys.executable, __file__, "--worker", ver, str(round_index), "--repeats", str(args.repeats)],
                    env=os.environ | {"PYTHONPATH": str(installations[ver]), "PYTHONHASHSEED": "0"},
                )
                trials[ver].append(json.loads(output))
    summary = {}
    for ver, runs in trials.items():
        for name in runs[0]:
            samples = [result[name] for result in runs]
            row = {key: value for key, value in samples[0].items() if key != "elapsed_ns"}
            if row["status"] == "measured":
                medians = [median(result["elapsed_ns"]) for result in samples]
                row.update(median_ns=median(medians), min_process_median_ns=min(medians),
                           max_process_median_ns=max(medians))
            summary.setdefault(name, {})[ver] = row
    args.output.write_text(json.dumps({"metadata": metadata, "process_order": order,
                                       "summary": summary, "raw": trials}, indent=2) + "\n")


if __name__ == "__main__":
    main()
