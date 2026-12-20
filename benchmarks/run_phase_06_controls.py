#!/usr/bin/env python3
"""Release controls for raw JSON, typed peers, and inherited Python records."""

import argparse
from dataclasses import dataclass
from functools import partial
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
from typing import Annotated

if __package__:
    from . import run_phase_06 as json_bench
else:
    import run_phase_06 as json_bench


@dataclass(frozen=True)
class Case:
    name: str
    rows: int
    bad_every: int = 0
    text_heavy: bool = False
    mode: str = "strict"
    quantity_text_every: int = 0
    max_errors: int = 100

    def payload(self, path):
        return json_bench.build_payload(
            path, rows=self.rows, bad_every=self.bad_every,
            text_heavy=self.text_heavy, quantity_text_every=self.quantity_text_every,
        )


def json_cases():
    yield Case("primary", 1_000_000, bad_every=1000)
    for rows in (100_000, 500_000, 5_000_000):
        yield Case(f"size-{rows}", rows, bad_every=1000)
    for rows in (0, 1, 100):
        yield Case(f"small-{rows}", rows)
    yield Case("cap-zero", 100_000, bad_every=1000, max_errors=0)
    yield Case("all-valid", 100_000)
    yield Case("late-invalid", 100_000, bad_every=100_000)
    for rows in (100_000, 500_000, 1_000_000):
        yield Case(f"text-valid-{rows}", rows, text_heavy=True)
        yield Case(f"text-sparse-{rows}", rows, bad_every=1000, text_heavy=True)
        for frequency in (1, 10):
            yield Case(f"text-coerce-{frequency}-{rows}", rows, text_heavy=True,
                       mode="coerce", quantity_text_every=frequency)
    for frequency in (0, 10):
        for bad_every in (0, 100_000):
            yield Case(f"output-{frequency}-{bad_every}", 100_000, bad_every,
                       text_heavy=True, mode="output", quantity_text_every=frequency)


def inherited_cases():
    for mode in ("strict", "coerce", "output"):
        for name, bad_every, text_heavy in (
            ("valid", 0, False), ("sparse", 1000, False), ("text", 0, True),
        ):
            yield Case(f"rows-{mode}-{name}", 100_000, bad_every,
                       text_heavy, mode, 10 if mode != "strict" and text_heavy else 0)


def peer_decoder(engine):
    if engine == "pydantic":
        import pydantic
        from typing_extensions import TypedDict

        class Order(TypedDict):
            __pydantic_config__ = pydantic.ConfigDict(extra="forbid", strict=True)
            order_id: Annotated[int, pydantic.Field(ge=0, le=2**64 - 1)]
            quantity: Annotated[int, pydantic.Field(ge=1, le=65535)]
            expedited: bool
            note: str

        adapter = pydantic.TypeAdapter(list[Order])
        return adapter.validate_json, pydantic.ValidationError, pydantic.__version__

    import msgspec

    class Order(msgspec.Struct, forbid_unknown_fields=True):
        order_id: Annotated[int, msgspec.Meta(ge=0)]
        quantity: Annotated[int, msgspec.Meta(ge=1, le=65535)]
        expedited: bool
        note: str

    decoder = msgspec.json.Decoder(type=list[Order], strict=True)
    return decoder.decode, msgspec.ValidationError, msgspec.__version__


def peer_boundary_checks(engine, decode, expected_error):
    valid = (0, 2**53 + 1, 2**64 - 1)
    for value in valid:
        payload = json.dumps([dict(order_id=value, quantity=65535, expedited=True, note="")])
        row, = decode(payload.encode())
        actual = row["order_id"] if isinstance(row, dict) else row.order_id
        if type(actual) is not int or actual != value:
            raise RuntimeError("peer lost an exact UInt64 value")
    # msgspec's constraint bounds are signed 64-bit even though decoding
    # preserves larger integer values. Record this gap as a separate route.
    overflow = dict(order_id=2**64, quantity=65535, expedited=True, note="")
    if engine == "msgspec":
        row, = decode(json.dumps([overflow]).encode())
        if row.order_id != overflow["order_id"]:
            raise RuntimeError("unexpected msgspec UInt64 boundary behavior")
    else:
        try:
            decode(json.dumps([overflow]).encode())
        except expected_error:
            pass
        else:
            raise RuntimeError("peer accepted UInt64 overflow")
    for field, value in (("order_id", -1), ("quantity", 0),
                         ("quantity", 65536), ("quantity", 3.0), ("quantity", "3"),
                         ("expedited", 0), ("note", False), ("extra", 0)):
        item = dict(order_id=2**53 + 1, quantity=3, expedited=False, note="café 📦")
        item[field] = value
        try:
            decode(json.dumps([item]).encode())
        except expected_error:
            continue
        raise RuntimeError(f"peer accepted invalid boundary for {field}")


def peer_call(engine, payload, case, expected):
    decode, expected_error, version = peer_decoder(engine)
    peer_boundary_checks(engine, decode, expected_error)
    expected_count, _ = expected

    def call():
        try:
            return decode(payload)
        except expected_error as error:
            return error

    def verify(result, *, full=False):
        if expected_count:
            if not isinstance(result, expected_error):
                raise RuntimeError("typed peer accepted invalid input")
            if full and engine == "pydantic":
                if result.error_count() != expected_count:
                    raise RuntimeError("Pydantic failure count differs from oracle")
                for index, finding in enumerate(result.errors(include_input=False), start=1):
                    if finding["loc"] != (index * case.bad_every - 1, "quantity"):
                        raise RuntimeError("Pydantic failure location differs from oracle")
            return
        if not isinstance(result, list) or len(result) != case.rows:
            raise RuntimeError("typed peer did not return all rows")
        if full:
            if engine == "msgspec":
                result = [dict(order_id=row.order_id, quantity=row.quantity,
                               expedited=row.expedited, note=row.note) for row in result]
            json_bench.verify_output(result, case, 0)

    report = "retained typed output"
    if expected_count:
        report = "all failures" if engine == "pydantic" else "first failure"
    return call, verify, {
        "peer_version": version, "peer_behavior": report,
        "checks_uint64_upper_bound": engine == "pydantic",
    }


def inherited_call(args, payload, case, expected):
    sys.path.insert(0, str(args.site))
    wheel = json_bench.installed_wheel(str(args.site), str(args.wheel))
    import licanius as lc
    from licanius_records import _records_native

    for name in (lc.__file__, _records_native.__file__):
        if Path(name).resolve() not in wheel.verified_files:
            raise RuntimeError("record worker imported outside the verified wheel")

    schema = json_bench.compile_schema(case.text_heavy)
    rows = json.loads(payload)
    if case.mode == "output":
        call = partial(
            lc.records.read(rows).normalize,
            schema,
            coerce=True,
            options=lc.ValidationOptions(max_errors=case.max_errors),
        )
    else:
        call = partial(lc.records.read(rows).validate, schema, options=lc.ValidationOptions(max_errors=case.max_errors),
                       coerce=case.mode == "coerce")

    def verify(result, *, full=False):
        report, output = result if case.mode == "output" else (result, None)
        json_bench.check_report(case, report, expected, check_prefix=full)
        if case.mode == "output":
            if full:
                json_bench.verify_output(output, case, expected[0])
            elif (output is None) != bool(expected[0]) or (
                output is not None and len(output) != case.rows
            ):
                raise RuntimeError("record output shape differs from oracle")
        return report.workspace.managed_bytes

    return call, verify, {"wheel_sha256": wheel.wheel_hash}


def worker(args):
    case = Case(**json.loads(args.case))
    payload = args.input.read_bytes()
    expected = json_bench.expected_result(case)
    if args.engine == "rows":
        call, verify, metadata = inherited_call(args, payload, case, expected)
    else:
        call, verify, metadata = peer_call(args.engine, payload, case, expected)
    managed = verify(call(), full=True)
    for _ in range(2):
        verify(call())
    samples = []
    for _ in range(5):
        started = time.perf_counter_ns()
        result = call()
        samples.append(time.perf_counter_ns() - started)
        verify(result)
        del result
    print(json.dumps({**metadata, "managed_bytes": managed,
                      "samples_ns": samples, "median_ns": statistics.median(samples)}))


def run_rounds(case, builds, payload):
    runs = []
    for index in range(3):
        order = builds if index % 2 == 0 else builds[::-1]
        for label, engine, args in order:
            cmd = [sys.executable, __file__, "--worker", "--input", str(payload),
                   "--engine", engine, "--case", json.dumps(vars(case)), *args]
            response = subprocess.check_output(cmd, text=True)
            runs.append({"round": index, "label": label, **json.loads(response)})
    return runs


def record_controls(args):
    script = Path(json_bench.__file__).resolve()
    for case in json_cases():
        command = [
            sys.executable, str(script), "--site", str(args.site),
            "--wheel", str(args.wheel), "--output", str(args.output / f"{case.name}.json"),
            "--rows", str(case.rows), "--bad-every", str(case.bad_every),
            "--quantity-text-every", str(case.quantity_text_every),
            "--max-errors", str(case.max_errors), "--mode", case.mode,
        ]
        if case.text_heavy:
            command.append("--text-heavy")
        subprocess.run(command, check=True)


def record_fresh_processes(args):
    builds = [
        ("published", "rows", ["--site", str(args.baseline_site), "--wheel", str(args.baseline_wheel)]),
        ("candidate", "rows", ["--site", str(args.site), "--wheel", str(args.wheel)]),
    ]
    peers = [(name, name, []) for name in ("pydantic", "msgspec")]
    controls = [
        (case, peers if case.name.startswith("text-") else builds)
        for case in (*inherited_cases(), *(() if args.inherited_only else json_cases()))
        if case.name.startswith(("rows-", "text-valid-", "text-sparse-"))
    ]
    regressions = []
    with tempfile.TemporaryDirectory(prefix="licanius-060-controls-") as temp:
        payload = Path(temp) / "orders.json"
        for case, engines in controls:
            size, digest = case.payload(payload)
            runs = run_rounds(case, engines, payload)
            record = {"case": vars(case), "input_bytes": size, "input_sha256": digest,
                      "warmups": 2, "timed_calls": 5, "runs": runs}
            if engines is builds:
                old = [run["median_ns"] for run in runs if run["label"] == "published"]
                new = [run["median_ns"] for run in runs if run["label"] == "candidate"]
                ratios = [a / b for a, b in zip(new, old, strict=True)]
                ratio = statistics.median(ratios)
                record.update(paired_ratios=ratios, paired_median_ratio=ratio)
                if ratio > 1.15:
                    regressions.append(case.name)
            (args.output / f"controls-{case.name}.json").write_text(json.dumps(record, indent=2) + "\n")
            print(case.name, record.get("paired_median_ratio", "typed peer controls"), flush=True)
    return regressions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", type=Path)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--baseline-site", type=Path)
    parser.add_argument("--baseline-wheel", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--inherited-only", action="store_true", help="compare the inherited Python record routes")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--input", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--case", help=argparse.SUPPRESS)
    parser.add_argument("--engine", choices=("rows", "pydantic", "msgspec"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        worker(args)
        return
    if any(value is None for value in (args.site, args.wheel, args.baseline_site,
                                       args.baseline_wheel, args.output)):
        parser.error("supply both installed wheels, their sites, and an output directory")
    args.output.mkdir(parents=True, exist_ok=True)
    if args.inherited_only:
        regressions = record_fresh_processes(args)
        if regressions:
            raise SystemExit(f"Inherited cases above the 15% review threshold: {regressions}")
        return
    record_controls(args)
    regressions = record_fresh_processes(args)
    primary = json.loads((args.output / "primary.json").read_text())
    ratios = []
    for repetition in range(primary["repetitions_per_engine"]):
        paired = {run["engine"]: run["median_ns"] for run in primary["runs"]
                  if run["repetition"] == repetition}
        ratios.append(paired["python_json_rows"] / paired["native"])
    managed = [
        run["managed_bytes"]
        for name in ("size-100000", "primary", "size-5000000")
        for run in json.loads((args.output / f"{name}.json").read_text())["runs"]
        if run["engine"] == "native"
    ]
    score = statistics.median(ratios)
    summary = {"primary_paired_ratios": ratios, "primary_paired_median_ratio": score,
               "managed_bytes_at_100k_1m_5m": managed,
               "inherited_cases_above_15_percent": regressions}
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    if score < 1.25 or len(set(managed)) != 1 or regressions:
        raise SystemExit(f"Phase 0.6 performance evidence requires review: {summary}")


if __name__ == "__main__":
    main()
