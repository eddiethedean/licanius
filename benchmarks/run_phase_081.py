#!/usr/bin/env python3
"""Pair installed 0.8.1 experimental wheels against published 0.8.0."""
try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
try:
    from benchmarks.benchmark_wheels import prepared_rule_bytes
except ImportError:  # Run as a script from the benchmarks directory.
    from benchmark_wheels import prepared_rule_bytes
import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import resource
import selectors
import statistics
import subprocess
import sys
import tempfile
from time import perf_counter_ns
from typing import Annotated

from benchmark_wheels import digest_file, snapshot_licanius, use_verified_installation
import run_phase_07 as phase07
import run_phase_08 as phase08

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "docs/releases/0.8.0-pypi-manifest.json"
WIDTHS = {32: 9, 64: 18, 128: 38, 256: 76}
RULES = ("domain", "zero", "five", "bounds", "membership", "combined")
PYTHON_CONTROLS = {
    f"{case.workload}:{case.rows}:{case.variant}": case
    for case in (
        phase07.Case("flat", 100_000, "sparse"),
        phase07.Case("python_scan", 100_000),
        phase07.Case("python_scan", 10_000, "all_invalid", max_errors=0),
    )
}
ARROW_CONTROLS = tuple(
    case for case in phase08.fixtures()
    if case != "timestamp-count-pyarrow" and not case.startswith("compile-")
)
DIGITS = bytes.maketrans(b"0123456789", bytes(range(10)))
CAP = 100


def fixtures():
    for magnitude in ("everyday", "wide"):
        for density in ("valid", "sparse"):
            yield f"python-ledger:{magnitude}:{density}"
    for width in WIDTHS:
        for rule in RULES:
            for density in ("valid", "sparse"):
                yield f"python-decimal{width}:{rule}:{density}"
    yield from PYTHON_CONTROLS
    yield from ARROW_CONTROLS


def cents(coefficient):
    digits = str(abs(coefficient)).encode("ascii").translate(DIGITS)
    return Decimal((int(coefficient < 0), tuple(digits), -2))


def check_report(name, report, expected, names, cap):
    phase08.require(phase08.public_result(report) == expected, name)
    count = expected[1]
    phase08.require(report.valid == (count == 0), f"{name} overall result")
    phase08.require(report.truncated == (count > cap), f"{name} truncation")
    phase08.require(report.failure_summary is None, f"{name} summary")
    for issue in report.errors:
        phase08.require(issue.field == names[issue.field_index], f"{name} field name")
        phase08.require(not issue.path_truncated, f"{name} truncated path")


def python_case(name, count):
    import licanius as lc
    import licanius_arrow as lca

    kind, variant, density = name.split(":")
    sparse = density == "sparse"
    if kind == "python-ledger":
        class Entry(lca.Model):
            posted: Annotated[datetime, lc.Timestamp("us", timezone="UTC"), lc.Ge(lc.Ticks(0))]
            amount: Annotated[Decimal, lca.Decimal256(76, 2), lc.MultipleOf(lc.Coefficient(5))]

        schema = Entry.compile()
        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        base = 10**75 if variant == "wide" else 125
        rows = []
        for i in range(count):
            bad = sparse and i % 1000 == 999
            rows.append({
                "posted": epoch + timedelta(microseconds=-1 if bad else i),
                "amount": cents(base + 5 * i + int(bad)),
            })
        failing_fields = ((0, "lower_bound"), (1, "not_multiple_of"))
    else:
        width = int(kind.removeprefix("python-decimal"))
        precision = WIDTHS[width]
        decimal_type = getattr(lc, f"Decimal{width}")(precision, 2)
        base = 10**(precision - 1)
        coef = lc.Coefficient
        bounds = (lc.Ge(coef(base)), lc.Le(coef(base + 100)))
        five = lc.MultipleOf(coef(5))
        constraints, replace, code = {
            "domain": ((), lambda c: 10**precision, "out_of_range"),
            "zero": ((lc.Ge(coef(0)),), lambda c: -c, "lower_bound"),
            "five": ((five,), lambda c: c + 1, "not_multiple_of"),
            "bounds": (bounds, lambda c: base + 101, "upper_bound"),
            "membership": (
                (lc.OneOf(*(coef(base + 5 * i) for i in range(20))),),
                lambda c: c + 1, "not_in_set",
            ),
            "combined": ((*bounds, five), lambda c: c + 1, "not_multiple_of"),
        }[variant]
        annotation = Annotated[Decimal, decimal_type, *constraints]
        model = type("Amount", (lc.ValidationModel,), {"__annotations__": {"amount": annotation}})
        schema = model.compile()
        rows = []
        for i in range(count):
            coefficient = base + 5 * (i % 20)
            if sparse and i % 1000 == 999:
                coefficient = replace(coefficient)
            rows.append({"amount": cents(coefficient)})
        failing_fields = ((0, code),)

    names = ("posted", "amount") if kind == "python-ledger" else ("amount",)
    count_bad = count // 1000 if sparse else 0
    expected = (count, count_bad * len(failing_fields), [
        [i, field, code, [], None]
        for i in range(999, min(count, 1000 * CAP), 1000)
        for field, code in failing_fields
    ][:CAP] if sparse else [])
    estimate = legacy(schema).estimate_workspace(mode="rows", max_errors=CAP)
    example = rows[0]
    memory = {
        "workspace_estimate_bytes": estimate.required_bytes,
        "workspace_estimate_categories": dict(estimate.categories),
        "compiled_rule_bytes": prepared_rule_bytes(schema),
        # Every dictionary and value is constructed separately. Keys are shared.
        "input_list_bytes": sys.getsizeof(rows),
        "first_dictionary_and_values_bytes": sys.getsizeof(example)
        + sum(sys.getsizeof(value) for value in example.values()),
    }

    def call():
        return legacy(schema).validate_rows(rows, max_errors=CAP)

    def check(report):
        check_report(name, report, expected, names, CAP)

    return call, check, expected, memory


def prepare(name, ledger_rows):
    if name in PYTHON_CONTROLS:
        case = PYTHON_CONTROLS[name]
        with tempfile.TemporaryDirectory(prefix="licanius-081-fixture-") as directory:
            path = None
            if case.workload == "python_scan":
                path = Path(directory) / "input.json"
                phase07.write_payload(path, case)
            call, _, _, _, fixture_hash, _ = phase07.prepare(case, "native_rows", path)
        from phase_07_models import Flat, Order

        model = Flat if case.workload == "flat" else Order
        names = tuple(model.__annotations__)
        count, prefix = phase07.expected_findings(case)
        expected = (case.rows, count, [
            [row, names.index(path[0]), code, [] if model is Flat else list(path), None]
            for row, path, code in prefix
        ])
        memory = {"fixture_sha256": fixture_hash}
        phase08.record_workspace(memory, model.compile(), "rows", case.max_errors)
        return call, lambda report: check_report(name, report, expected, names, case.max_errors), expected, memory
    if name.startswith("python-"):
        count = ledger_rows if name.startswith("python-ledger:") else 100_000
        return python_case(name, count)
    memory = {}
    call, expected, input_bytes = phase08.prepare_case(name, workspace=memory)
    memory["logical_input_bytes"] = input_bytes
    if name.startswith("P-"):
        names = ("employee_id", "age", "salary")
    elif name in ("nested-arrow-100K", "nested-json-500K"):
        from phase_07_models import Order

        names = tuple(Order.__annotations__)
    elif name == "ledger-nested":
        names = ("entries",)
    elif name.startswith("ledger-"):
        names = ("posted", "amount")
    else:
        names = ("value",)
    return call, lambda report: check_report(name, report, expected, names, CAP), expected, memory


def require_capacity_total(context, workspace):
    phase08.require(
        workspace["managed_bytes"] == sum(workspace["capacities"].values()),
        f"{context} managed bytes differ from the itemized capacity total",
    )


def report_workspace(context, report):
    capacities = dict(report.capacities)
    phase08.require(len(capacities) == len(report.capacities), f"{context} duplicate capacity category")
    workspace = {
        "managed_bytes": report.managed_bytes,
        "capacities": capacities,
        "effective_workers": report.effective_workers,
    }
    require_capacity_total(context, workspace)
    return workspace


def check_workspace(name, build, observed, published):
    require_capacity_total(f"{name} {build}", observed)
    for key in (
        "workspace_estimate_bytes", "workspace_estimate_categories", "capacities", "effective_workers",
    ):
        phase08.require(observed[key] == published[key], f"{name} {build} {key}")
    phase08.require(
        observed["managed_bytes"] <= published["managed_bytes"],
        f"{name} {build} managed reservation",
    )


def worker(name, repetitions, ledger_rows, package):
    with use_verified_installation(package):
        call, check, expected, memory = prepare(name, ledger_rows)
        print("ready", flush=True)
        if sys.stdin.readline().strip() != "start":
            raise RuntimeError("RSS sampler did not signal readiness")
        report = call()
        print("measured", flush=True)
        if sys.stdin.readline().strip() != "continue":
            raise RuntimeError("RSS sampler did not acknowledge the report")
        check(report)
        highwater = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        first_workspace = report_workspace(f"{name} first call", report)
        memory.update(
            first_workspace,
            python_report_bytes=sys.getsizeof(report) + sys.getsizeof(report.errors)
            + sum(sys.getsizeof(issue) for issue in report.errors),
            process_highwater_bytes=highwater if sys.platform == "darwin" else highwater * 1024,
        )
        del report
        warmups, samples = [], []
        for phase, destination, times in (
            ("warmup", warmups, 2 if repetitions else 0),
            ("timed", samples, repetitions),
        ):
            for index in range(times):
                start = perf_counter_ns()
                report = call()
                destination.append(perf_counter_ns() - start)
                check(report)
                context = f"{name} {phase} call {index + 1}"
                observed = report_workspace(context, report)
                phase08.require(observed == first_workspace, f"{context} workspace differs from first call")
                del report
        print(json.dumps({
            "expected": expected, "memory": memory, "warmup_ns": warmups, "samples_ns": samples,
            "version": version("licanius"),
        }), flush=True)


def run_worker(case, package, repetitions, ledger_rows):
    import psutil

    command = [sys.executable, str(Path(__file__).resolve()), "--worker", case,
               "--package-path", str(package), "--reps", str(repetitions),
               "--ledger-rows", str(ledger_rows)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
        if child.stdout.readline().strip() != "ready":
            raise RuntimeError(f"{case}: worker failed during fixture setup")
        process = psutil.Process(child.pid)
        baseline = peak = process.memory_info().rss
        child.stdin.write("start\n")
        child.stdin.flush()
        with selectors.DefaultSelector() as selector:
            selector.register(child.stdout, selectors.EVENT_READ)
            while not selector.select(timeout=0.001):
                peak = max(peak, process.memory_info().rss)
        if child.stdout.readline().strip() != "measured":
            raise RuntimeError(f"{case}: worker failed during RSS pass")
        peak = max(peak, process.memory_info().rss)
        child.stdin.write("continue\n")
        child.stdin.flush()
        result = child.stdout.readline()
        if child.wait() != 0:
            raise RuntimeError(f"{case}: worker failed during report verification or timing")
    run = json.loads(result)
    run["memory"].update(
        rss_before_bytes=baseline, rss_sampled_peak_bytes=peak, rss_sampled_delta_bytes=peak - baseline,
    )
    return run


def summarize(runs, count):
    samples = [value for run in runs for value in run["samples_ns"]]
    medians = [statistics.median(run["samples_ns"]) for run in runs]
    median = statistics.median(medians)
    return {
        "median_ns": median, "min_ns": min(samples), "max_ns": max(samples),
        "p90_ns": statistics.quantiles(samples, n=10, method="inclusive")[8],
        "process_medians_ns": medians, "rows_per_second": count * 1e9 / median,
    }


def run(args):
    builds = {"published": args.published, "candidate": args.candidate}
    if args.control:
        builds["control"] = args.control
    with tempfile.TemporaryDirectory(prefix="licanius-081-benchmark-") as directory:
        snapshots = {name: Path(directory) / name / "site" for name in builds}
        artifacts = {}
        for name, (wheel, site) in builds.items():
            snapshots[name].parent.mkdir()
            artifacts[name] = snapshot_licanius(sys.executable, wheel, snapshots[name], site=site)
        published = artifacts["published"]
        hashes = json.loads(MANIFEST.read_text())["files"]
        phase08.require(hashes.get(published["filename"]) == published["sha256"], "published 0.8.0 wheel")
        evidence = {
            "complete": False, "protocol": "phase-0.8.1-v3", "source": args.revision,
            "runner_sha256": digest_file(Path(__file__)), "lock_sha256": digest_file(ROOT / "Cargo.lock"),
            "command": sys.argv, "artifacts": artifacts, "platform": platform.platform(),
            "python": sys.version, "machine": args.machine, "load_start": os.getloadavg(),
            "build": args.build, "rounds": args.rounds, "reps": args.reps, "offset": args.offset,
            "ledger_rows": args.ledger_rows,
            "dependencies": {name: version(name) for name in ("numpy", "pyarrow", "psutil")},
            "cases": {},
        }

        def save():
            pending = args.output.with_suffix(args.output.suffix + ".tmp")
            pending.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
            pending.replace(args.output)

        for index, case in enumerate(args.case or fixtures()):
            order = []
            results = {name: [] for name in builds}
            for pair in range(args.rounds):
                names = list(builds)
                if (args.offset + index + pair) % 2:
                    names.reverse()
                order.append(names)
                for name in names:
                    results[name].append(run_worker(case, snapshots[name], args.reps, args.ledger_rows))
            expected = results["published"][0]["expected"]
            for runs in results.values():
                phase08.require(all(run["expected"] == expected for run in runs), f"{case} fixture parity")
            oracle_memory = results["published"][0]["memory"]
            row = {"order": order, "runs": results}
            for name, runs in results.items():
                for sample in runs:
                    check_workspace(case, name, sample["memory"], oracle_memory)
                if args.reps:
                    row[name] = summarize(runs, expected[0])
            if args.reps:
                row["paired_changes"] = {
                    name: [
                        candidate / reference - 1
                        for candidate, reference in zip(
                            row["candidate"]["process_medians_ns"], row[name]["process_medians_ns"], strict=True
                        )
                    ] for name in builds if name != "candidate"
                }
                row["paired_medians"] = {
                    name: statistics.median(changes) for name, changes in row["paired_changes"].items()
                }
            evidence["cases"][case] = row
            save()
            print(case, row.get("paired_medians", {}), oracle_memory["managed_bytes"], flush=True)
        evidence["load_end"] = os.getloadavg()
        evidence["complete"] = True
        save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cases = tuple(fixtures())
    for name in ("published", "candidate", "control"):
        parser.add_argument(f"--{name}", nargs=2, metavar=("WHEEL", "SITE"), type=Path)
    parser.add_argument("--revision", help="Candidate commit or base commit and source patch hash")
    parser.add_argument("--machine", help="CPU, RAM and power settings of the reference machine")
    parser.add_argument("--build", help="Candidate toolchain and build command")
    parser.add_argument("--case", choices=cases, action="append")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--reps", type=int, default=5, help="0 samples memory only")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--ledger-rows", type=int, choices=(100_000, 1_000_000, 5_000_000), default=1_000_000)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--worker", choices=cases, help=argparse.SUPPRESS)
    parser.add_argument("--package-path", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        worker(args.worker, args.reps, args.ledger_rows, args.package_path)
        return
    if not all((args.published, args.candidate, args.revision, args.machine, args.build, args.output)):
        parser.error("provide both wheel installations, candidate revision, machine, build and output")
    if args.reps == 0:
        if args.rounds < 1:
            parser.error("memory checks require at least one round")
    elif args.reps < 5 or args.rounds < 3:
        parser.error("timing requires at least three fresh process pairs and five repetitions")
    run(args)


if __name__ == "__main__":
    main()
