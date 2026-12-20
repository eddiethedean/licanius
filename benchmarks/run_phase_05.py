#!/usr/bin/env python3
"""Phase 0.5 installed-wheel latency and external RSS measurements."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import platform
import random
import re
import sys
import time
from benchmark_wheels import prepared_rule_bytes

from typing import Annotated

from run_phase_02 import command_version, cpu_model, file_sha256, parent_run
from run_phase_03 import check_artifact, report_verifier, require, worker
from run_phase_04 import prepare as prepare_inherited

ROOT = Path(__file__).resolve().parents[1]
SEED = 505603


def cases(groups):
    if "regression" in groups:
        for scenario in (
            "arrow:0:valid:100", "arrow:10000:valid:100", "arrow:5000000:valid:100",
            "arrow:1000000:dense:100", "report:dense:1000000:100000",
            "dict:valid:5000000:100", "ree:ree-mixed:20000000:100",
            "rows:100000:valid:100", "rows:100000:coerce:100", "rows:100000:output:100",
        ):
            yield scenario, ("published", "candidate")
    if "text" in groups:
        for distribution in ("ascii", "unicode", "skew"):
            for n in (100_000, 1_000_000, 5_000_000):
                engines = ("candidate", "pyarrow") if distribution == "unicode" and n < 5_000_000 else ("candidate",)
                yield f"text:{n}:{distribution}:sparse:32:100:1:combined", engines
        # Match the one-worker Unicode case in a single batch large enough
        # for the scheduler to use multiple partitions.
        yield "text:1000000:unicode:sparse:32:100:4:combined", ("candidate",)
        for rows, value_bytes in ((8192, 16), (8192, 4096), (800_000, 0), (800_000, 4)):
            for workers in (1, 4):
                yield f"utf8:{rows}:{value_bytes}:{workers}", ("candidate",)
        for variant, width, cap, workers in (
            ("valid", 64, 0, 4), ("boundary", 64, 100, 4),
            ("dense", 64, 100_000, 4), ("sparse", 32, 100, 4),
        ):
            yield f"chunked:1000000:unicode:{variant}:{width}:{cap}:{workers}:combined", ("candidate",)
        yield "text:100000:skew:oversize:64:100:1:full", ("candidate",)
    if "rules" in groups:
        for n in (10_000, 100_000, 1_000_000):
            for mode in ("single", "search", "full"):
                for surface in ("text", "records"):
                    yield f"{surface}:{n}:ascii:sparse:32:100:1:{mode}", ("candidate",)
        for cardinality in (2, 32, 1024, 4096):
            for locality in ("repeated", "unique"):
                for surface in ("text", "records"):
                    yield f"membership:100000:{surface}:{locality}:{cardinality}", ("candidate",)
        for path in ("coerce", "output"):
            yield f"records:100000:ascii:sparse:32:100:1:{path}", ("candidate",)
    if "compile" in groups:
        for cardinality in (2, 32, 1024, 4096):
            yield f"compile:{cardinality}", ("candidate",)


def token_cases(distribution):
    if distribution == "ascii":
        return ["x" * length + "!" for length in range(7, 32)]
    if distribution == "unicode":
        return [("é中💡e\u0301" * copies) + "!" for copies in range(2, 25)]
    return ["x" * 15 + "!"] * 1015 + [("é" * length) + "!" for length in (8191, 16383, 32767)]


def compile_schema(rules, width):
    import licanius as lc
    import licanius.arrow as lca

    # 0.13 moved the 64-bit offset layouts to the Arrow adapter's model family.
    text = lca.LargeUtf8 if width == 64 else lc.Utf8
    binary = lca.LargeBinary if width == 64 else lc.Binary
    base = lca.Model if width == 64 else lc.ValidationModel
    annotations = {"text": Annotated[text, *rules], "raw": Annotated[binary, lc.MinLength(1)]}
    return type("TextBatch", (base,), {"__annotations__": annotations}).compile()


def prepare_text(scenario, engine):
    import licanius as lc
    import numpy as np
    import pyarrow as pa

    surface, n, distribution, variant, width, cap, workers, mode = scenario.split(":")
    n, width, cap, workers = map(int, (n, width, cap, workers))
    tokens = token_cases(distribution)
    bad = len(tokens)
    tokens += [("z" * 65537 if variant == "oversize" else ""), "a!", "wrong"]
    ids = np.arange(n, dtype=np.int32)
    ids %= bad
    if variant == "sparse":
        ids[::100] = bad
    elif variant == "oversize":
        ids[-1] = bad
    elif variant == "boundary":
        ids[::3] = bad + 1
    elif variant == "dense":
        ids[:] = bad + 2

    rules = (lc.MinLength(2),)
    if mode == "combined":
        rules += (lc.Contains("!"),)
    if mode in ("full", "search"):
        rules += (lc.Pattern(r".*!" if mode == "full" else "!", mode=mode),)
    if mode in ("coerce", "output"):
        rules += (lc.Contains("!"),)
    start = time.perf_counter_ns()
    schema = compile_schema(rules, width)
    compile_ns = time.perf_counter_ns() - start
    raw_tokens = [b"" if token == "" else b"\x00\xff" for token in tokens]
    counts = np.bincount(ids, minlength=len(tokens))
    payload = int(counts @ [len(text.encode()) + len(raw) for text, raw in zip(tokens, raw_tokens)])

    def oracle(text, raw):
        text_code = None
        if len(text) < 2:
            text_code = "min_length"
        elif mode in ("combined", "coerce", "output") and "!" not in text:
            text_code = "substring_missing"
        elif mode in ("search", "full"):
            if len(text.encode()) > 65536:
                text_code = "pattern_input_too_long"
            elif not (re.fullmatch(r".*!", text) if mode == "full" else re.search("!", text)):
                text_code = "pattern_mismatch"
        return (text_code, None if len(raw) else "min_length")

    expected = [oracle(text, raw) for text, raw in zip(tokens, raw_tokens)]
    groups = Counter()
    failing = []
    for kind, (count, codes) in enumerate(zip(counts, expected)):
        if count and any(codes):
            failing.append(kind)
            for index, code in enumerate(codes):
                if code:
                    groups[index, code] += int(count)
    prefix = []
    for row in np.flatnonzero(np.isin(ids, failing))[:cap]:
        prefix.extend((int(row), index, code) for index, code in enumerate(expected[ids[row]]) if code)
    names = ["text", "raw"]
    verify = report_verifier(n, groups, prefix, cap, names, True)
    metadata = dict(rows=n, source_payload_bytes=payload, compile_ns=compile_ns,
                    prepared_rule_bytes=prepared_rule_bytes(schema),
                    source_offset_bytes=None, source_validity_bytes=None)
    if surface == "records":
        data = [{"text": tokens[k], "raw": raw_tokens[k]} for k in ids]
        if mode == "output":
            start = time.perf_counter_ns()
            schema = type("Normalize", (lc.ValidationModel,), {
                "__annotations__": {"text": Annotated[str, lc.MinLength(2), lc.Contains("!")],
                                    "raw": Annotated[bytes, lc.MinLength(1)], "number": int},
            }).compile()
            metadata["compile_ns"] = time.perf_counter_ns() - start
            metadata["prepared_rule_bytes"] = prepared_rule_bytes(schema)
            # Every row is valid in the output control. Unlike the report-only
            # run this control retains normalized dictionaries and integers.
            data = [{"text": "abc!", "raw": b"\xff", "number": str(i)} for i in range(n)]
            metadata["source_payload_bytes"] = 5 * n + sum(len(row["number"]) for row in data)
            verify_report = report_verifier(n, {}, [], cap, names + ["number"], True)

            def verify_output(result):
                report, output = result
                measured = verify_report(report)
                require(output is not None and len(output) == n,
                        "normalized output length differs from input")
                require(all(row["number"] == index and row["text"] == "abc!" and row["raw"] == b"\xff"
                            for index, row in enumerate(output)),
                        "normalized record differs from the oracle")
                measured["python_output_containers_bytes"] = sys.getsizeof(output) + sum(map(sys.getsizeof, output))
                return measured

            return (
                lambda: lc.records.read(data).normalize(
                    schema, coerce=True, options=lc.ValidationOptions(max_errors=cap, summarize=True)
                ),
                verify_output,
                metadata,
                None,
            )
        if mode == "coerce":
            start = time.perf_counter_ns()
            schema = type("Coercible", (lc.ValidationModel,), {
                "__annotations__": {"text": Annotated[str, lc.MinLength(2), lc.Contains("!")],
                                    "raw": Annotated[bytes, lc.MinLength(1)], "number": int},
            }).compile()
            metadata["compile_ns"] = time.perf_counter_ns() - start
            metadata["prepared_rule_bytes"] = prepared_rule_bytes(schema)
            for index, row in enumerate(data):
                row["number"] = str(index)
            metadata["source_payload_bytes"] += sum(len(row["number"]) for row in data)
        return (
            lambda: lc.records.read(data).validate(
                schema, coerce=mode == "coerce", options=lc.ValidationOptions(max_errors=cap, summarize=True)
            ),
            verify,
            metadata,
            None,
        )

    take = pa.array(ids)
    text = pa.array(tokens, type=pa.large_string() if width == 64 else pa.string()).take(take)
    raw = pa.array(raw_tokens, type=pa.large_binary() if width == 64 else pa.binary()).take(take)
    batch = pa.record_batch([text, raw], names=names)
    metadata.update(producer_buffer_bytes=batch.get_total_buffer_size(),
                    source_offset_bytes=sum(column.buffers()[1].size for column in batch.columns),
                    source_validity_bytes=sum(column.buffers()[0].size for column in batch.columns if column.buffers()[0]))
    if engine == "pyarrow":
        import pyarrow.compute as pc

        def compare():
            text_short = pc.less(pc.utf8_length(text), 2)
            missing = pc.and_not(pc.invert(pc.match_substring(text, "!")), text_short)
            raw_short = pc.less(pc.binary_length(raw), 1)
            outcome = Counter()
            samples = []
            for index, code, mask in [(0, "min_length", text_short), (0, "substring_missing", missing), (1, "min_length", raw_short)]:
                count = pc.sum(mask).as_py()
                if count:
                    outcome[index, code] = count
                    samples.extend((int(row), index, code) for row in pc.indices_nonzero(mask).slice(0, cap).to_numpy())
            return outcome, sorted(samples)[:cap]

        def verify_peer(result):
            outcome, samples = result
            require(outcome == groups and samples == prefix[:cap],
                    "PyArrow result differs from the fixture oracle")
            return {"error_count": sum(outcome.values()), "samples": len(samples)}

        return compare, verify_peer, metadata, None

    batches = [batch.slice(start, 165_007) for start in range(0, n, 165_007)] if surface == "chunked" else None
    def call():
        source = pa.RecordBatchReader.from_batches(batch.schema, batches) if batches else batch
        return lc.arrow.read(source, workers=workers).validate(
            schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
        )

    return call, verify, metadata, None


def prepare_membership(scenario):
    import licanius as lc
    import pyarrow as pa

    _, n, surface, locality, k = scenario.split(":")
    n, k = int(n), int(k)
    members = tuple(f"m{i:07d}!" for i in range(k))
    if locality == "repeated":
        pool = (*members, "rejected")
        values = [pool[i % len(pool)] for i in range(n)]
        failures = range(k, n, len(pool))
    else:
        values = [f"m{i:07d}!" for i in range(n)]
        failures = range(k, n)
    start = time.perf_counter_ns()
    schema = compile_schema((lc.OneOf(*members),), 32)
    compile_ns = time.perf_counter_ns() - start
    expected = {(0, "not_in_set"): len(failures)}
    prefix = [(i, 0, "not_in_set") for i in failures[:100]]
    verify = report_verifier(n, expected, prefix, 100, ["text", "raw"], True)
    metadata = dict(rows=n, source_payload_bytes=sum(len(value) + 1 for value in values), compile_ns=compile_ns,
                    prepared_rule_bytes=prepared_rule_bytes(schema))
    if surface == "records":
        data = [{"text": value, "raw": b"x"} for value in values]
        return (
            lambda: lc.records.read(data).validate(schema, options=lc.ValidationOptions(summarize=True)),
            verify,
            metadata,
            None,
        )
    batch = pa.record_batch([pa.array(values), pa.array([b"x"] * n)], names=["text", "raw"])
    metadata["producer_buffer_bytes"] = batch.get_total_buffer_size()
    return (
        lambda: lc.arrow.read(batch).validate(schema, options=lc.ValidationOptions(summarize=True)),
        verify,
        metadata,
        None,
    )


def prepare_unconstrained_utf8(scenario):
    import licanius as lc
    import pyarrow as pa

    class Text(lc.ValidationModel):
        value: str

    _, rows, value_bytes, workers = scenario.split(":")
    rows, value_bytes, workers = map(int, (rows, value_bytes, workers))
    value = "é" * (value_bytes // 2) + "a" * (value_bytes % 2)
    column = pa.array([value] * rows, type=pa.string())
    batch = pa.record_batch([column], names=["value"])
    schema = Text.compile()
    verify = report_verifier(rows, {}, [], 0, ["value"], False)
    metadata = dict(rows=rows, requested_workers=workers, source_payload_bytes=rows * value_bytes,
                    producer_buffer_bytes=batch.get_total_buffer_size(),
                    source_offset_bytes=column.buffers()[1].size, source_validity_bytes=0)
    return (
        lambda: lc.arrow.read(batch, workers=workers).validate(schema, options=lc.ValidationOptions(max_errors=0)),
        verify,
        metadata,
        None,
    )


def prepare(scenario, engine):
    category = scenario.split(":")[0]
    if category == "membership":
        return prepare_membership(scenario)
    if category == "utf8":
        return prepare_unconstrained_utf8(scenario)
    if category in {"text", "chunked", "records"}:
        return prepare_text(scenario, engine)
    if category == "compile":
        import licanius as lc
        cardinality = int(scenario.split(":")[1])
        members = tuple(f"token{i:04d}" for i in range(cardinality))
        def call():
            return compile_schema((lc.OneOf(*members), lc.Pattern(r"token[0-9]{4}", mode="full")), 32)
        def verify(schema):
            require(lc.records.read_one({'text': members[-1], 'raw': b'x'}).validate(schema).valid,
                    "compiled schema rejected an allowed record")
            return {"prepared_rule_bytes": prepared_rule_bytes(schema)}
        return call, verify, {"rows": 0}, None
    layout = {"ree": "encoded", "dict": "encoded", "rows": "rows"}.get(category, "flat")
    return prepare_inherited(scenario, f"{engine}/1/{layout}/0")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--sample-before-verification", action="store_true")
    for name in ("scenario", "engine", "package-path"):
        parser.add_argument(f"--{name}")
    for engine in ("candidate", "published"):
        parser.add_argument(f"--{engine}-site", type=Path)
        parser.add_argument(f"--{engine}-wheel", type=Path)
    parser.add_argument("--candidate-commit", help="Full Git commit ID of the source used to build the candidate wheel")
    parser.add_argument("--processes", type=int, default=3)
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--groups", nargs="+", choices=("regression", "text", "rules", "compile"),
                        default=("regression", "text", "rules", "compile"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.worker:
        worker(args, prepare_case=prepare, verify_every_call=True)
        return
    if args.output is None or min(args.processes, args.repetitions) < 1 or args.warmups < 0:
        parser.error("specify --output and valid repetition counts")
    if not args.candidate_commit or not re.fullmatch(r"[0-9a-f]{40}", args.candidate_commit):
        parser.error("specify --candidate-commit with the candidate wheel's full Git commit ID")
    sites, artifacts = {}, {}
    for engine in ("candidate", "published"):
        site, wheel = getattr(args, f"{engine}_site"), getattr(args, f"{engine}_wheel")
        if site is None or wheel is None:
            parser.error(f"--{engine}-site and --{engine}-wheel are required")
        sites[engine], artifacts[engine] = str(site.resolve()), check_artifact(site, wheel)
    from benchmark_wheels import verified_revision
    baseline = artifacts["published"]
    try:
        baseline["source_commit"] = verified_revision(args.published_wheel, baseline)
    except (OSError, KeyError, ValueError) as error:
        parser.error(str(error))
    if baseline["distributions"] == artifacts["candidate"]["distributions"]:
        parser.error("the candidate and published baseline must be different wheels")
    artifacts["candidate"]["source_commit"] = args.candidate_commit
    from importlib.metadata import version
    import psutil

    evidence = dict(
        artifacts=artifacts, seed=SEED, groups=args.groups, timing_processes=args.processes,
        warmups=args.warmups, repetitions=args.repetitions, platform=platform.platform(),
        cpu=cpu_model(), python=platform.python_version(), rustc=command_version(["rustc", "-Vv"]),
        runner_commit=command_version(["git", "-C", str(ROOT), "rev-parse", "HEAD"]),
        runner_cargo_lock_sha256=file_sha256(ROOT / "Cargo.lock"), ram_bytes=psutil.virtual_memory().total,
        dependencies={name: version(name) for name in ("numpy", "pyarrow", "psutil")}, runs=[],
    )
    env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
    rng = random.Random(SEED)
    matrix = list(dict.fromkeys(cases(args.groups)))
    args.output.parent.mkdir(parents=True, exist_ok=True)

    def measure(index, scenario, engine, kind):
        site = sites["candidate"] if engine == "pyarrow" else sites[engine]
        warmups, repetitions = (args.warmups, args.repetitions) if kind == "timing" else (0, 1)
        first_call_rss = kind == "first_call_rss"
        record = parent_run(
            Path(__file__).resolve(), scenario, engine, site, index, warmups, repetitions, 0.5, env,
            sample_before_verification=first_call_rss,
        )
        if first_call_rss:
            record["rss_scope"] = "first_call_before_verification"
        evidence["runs"].append({"kind": kind, **record})
        args.output.write_text(json.dumps(evidence, separators=(",", ":")) + "\n")
        print(f"{kind} {index + 1} {scenario} {engine}", flush=True)

    for index in range(args.processes):
        rng.shuffle(matrix)
        for scenario, engines in matrix:
            order = engines if index % 2 == 0 else engines[::-1]
            for engine in order:
                measure(index, scenario, engine, "timing")
    for scenario, engines in matrix:
        if scenario.startswith(("text:", "utf8:", "chunked:", "compile:", "records:")):
            for engine in engines:
                measure(0, scenario, engine, "first_call_rss")


if __name__ == "__main__":
    main()
