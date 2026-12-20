"""Frozen 0.5.1 workloads and independent result oracles."""

try:
    from benchmarks.benchmark_wheels import prepared_rule_bytes
except ImportError:  # Run as a script from the benchmarks directory.
    from benchmark_wheels import prepared_rule_bytes
from collections import Counter
import random
import re
from typing import Annotated, Literal

import phase05_peers as peers
import run_phase_05
from run_phase_03 import report_verifier, require

ROWS = 100_000
CAP = 100
SEED = 505104
RAW = b"\x00\xff" * 4
MULTIBYTE_PATTERN = r"[0-9a-fé中💡é]+"
SHORT_PATTERN = r"[aé中💡]+"
WORD_FALLBACK = r"\b[a-z][a-z0-9_]*\b"
AMBIGUOUS_PATTERN = r"[ab]*a[ab]{16}"
LARGE_DFA_PATTERN = r"[0-9a-fé中💡é]{24}[p-z]?"
ARROW_PATTERN = r"[é中💡é]+!"
WIDE_FIELDS = ("username", "display", "state", "account", "age", "active", "raw", "note")

PEER_CASES = tuple(f"{layout}:{variant}"
                   for layout in ("repeated", "distinct", "multibyte", "wide")
                   for variant in ("valid", "sparse"))
HISTORICAL_CONTROLS = (
    "numeric", "binary", "empty", "records:100000:unicode:sparse:32:100:1:search",
    "records:100000:unicode:sparse:32:100:1:full", "compile:2",
)
SHORT_CASES = tuple(f"short:{alphabet}:{length}" for alphabet in ("ascii", "multibyte")
                    for length in (63, 64, 65))
FALLBACK_CASES = tuple(f"regex:{kind}:{variant}" for kind in ("word", "size", "ambiguous")
                        for variant in ("valid", "sparse")) + ("regex:ambiguous:late",)
COMPILE_CASES = ("compile:2", "compile:accelerated", "compile:dfa-limit", "compile:aggregate")
ARROW_FULL = tuple(f"arrow-pattern:1000000:full:{variant}:batch:100:{workers}"
                   for variant in ("valid", "sparse") for workers in (1, 4))
ARROW_CONTROLS = (
    *(case.replace(":full:", ":search:") for case in ARROW_FULL),
    "arrow-pattern:1000000:full:sparse:sliced:100:4",
    "arrow-pattern:1000000:full:dense:batch:1024:4",
    "arrow-pattern:1000000:full:dense:batch:1025:4",
    *(name for name, _ in run_phase_05.cases(("regression",)) if not name.startswith("rows:")),
)
RELEASE_CONTROLS = (
    *HISTORICAL_CONTROLS, *SHORT_CASES, *FALLBACK_CASES, *COMPILE_CASES[1:],
    *ARROW_FULL, *ARROW_CONTROLS,
    "username:1:valid:100:row", "username:1:valid:100:list", "username:10000:valid:100:list",
    "username:1000000:sparse:100:list", "username:100000:dense:0:list",
    "username:100000:dense:100:list", "username:100000:late:100:list",
    "length-literal",
    *(f"format:{kind}:{variant}" for kind in peers.FORMAT_CASES for variant in ("valid", "sparse")),
    *(f"regex:{mode}:{variant}" for mode in ("full", "search") for variant in ("valid", "sparse")),
    "mixed:list", "mixed:iterator", "mixed:coerce", "mixed:output",
)
LINUX_CONTROLS = (*SHORT_CASES, *FALLBACK_CASES, *COMPILE_CASES, *ARROW_FULL)
MEMORY_CASES = (
    *(f"records-memory:{n}" for n in (100_000, 1_000_000, 5_000_000)),
    *(f"arrow-pattern:{n}:full:valid:batch:100:1" for n in (100_000, 1_000_000, 5_000_000)),
)
ARROW_SPEED_CASES = tuple(case for case in ARROW_FULL if case.endswith(":1"))


def build_model(annotations, *, arrow=False):
    import licanius as lc
    import licanius.arrow as lca

    # 0.13 moved the 64-bit offset layouts to the Arrow adapter's model family.
    base = lca.Model if arrow else lc.ValidationModel
    return type("Record", (base,), {"__annotations__": annotations}).compile()


def text_rules(minimum, maximum, pattern):
    import licanius as lc

    return Annotated[str, lc.MinLength(minimum), lc.MaxLength(maximum), lc.Pattern(pattern, mode="full")]


def record_report(annotations, rows, failures, *, cap=CAP, mode="list"):
    import licanius as lc
    schema = build_model(annotations)
    verify = report_verifier(
        len(rows), Counter((f, code) for _, f, code in failures), failures, cap, list(annotations), True,
    )
    estimate = lc.records.read([]).estimate_workspace(
        schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
    )
    options = {"max_errors": cap, "summarize": True}
    metadata = {"rows": len(rows), "max_errors": cap, "summarize": True, "input": mode}
    if mode == "row":
        metadata["timing_batch_size"] = 512
        call = lambda: lc.records.read_one(rows[0]).validate(
            schema,
            options=lc.ValidationOptions(max_errors=options["max_errors"], summarize=options["summarize"]),
        )
    else:
        if len(rows) == 1:
            metadata["timing_batch_size"] = 512
        call = lambda: lc.records.read(rows).validate(
            schema,
            options=lc.ValidationOptions(max_errors=options["max_errors"], summarize=options["summarize"]),
        )

    def check(report):
        observation = verify(report)
        require(report.workspace.managed_bytes == estimate.required_bytes, "row workspace estimate differs")
        return observation

    return call, check, metadata, None


def raw_rule():
    from licanius import ExactLength

    return Annotated[bytes, ExactLength(len(RAW))]


def username_case(n, variant, cap, mode, *, distinct=False, engine="candidate"):
    source, failures = peers.python_fixture(variant, n, distinct=distinct)
    if engine == "pydantic":
        call, verify = peers.pydantic_adapter(source, failures)
        return call, verify, {"rows": n, "input": "list", "output": "dictionaries or full exception"}, None
    return record_report({"username": text_rules(3, 32, peers.USERNAME), "raw": raw_rule()},
                         source, failures, cap=cap, mode=mode)


def display_name(index):
    short = "é中💡é"
    length = 8 + index % 25
    return (short * 6)[:length - 5] + f"{index:05x}"


def regex_issue(value, minimum, maximum, matches):
    if len(value) < minimum:
        return "min_length"
    if len(value) > maximum:
        return "max_length"
    return None if matches(value) else "pattern_mismatch"


def bytes_issue(value):
    if len(value) != len(RAW):
        return "min_length" if len(value) < len(RAW) else "max_length"


def multibyte_case(variant, engine):
    rows = [{"display": display_name(i), "raw": RAW} for i in range(ROWS)]
    if variant == "sparse":
        modifications = (("display", "中" * 7), ("display", "中" * 33), ("display", "中" * 7 + "!"),
                         ("raw", RAW[:-1]))
        for i, row in enumerate(range(99, ROWS, 100)):
            key, value = modifications[i % len(modifications)]
            rows[row][key] = value
    failures = []
    match = re.compile(MULTIBYTE_PATTERN).fullmatch
    for i, row in enumerate(rows):
        for field, code in enumerate((regex_issue(row["display"], 8, 32, match), bytes_issue(row["raw"]))):
            if code:
                failures.append((i, field, code))
    require(len(failures) == (1000 if variant == "sparse" else 0), "multibyte fixture differs from plan")
    if engine == "pydantic":
        from pydantic import Field, StringConstraints

        call, verify = peers.pydantic_records_adapter(rows, failures, {
            "display": Annotated[str, StringConstraints(min_length=8, max_length=32,
                                                        pattern=rf"\A{MULTIBYTE_PATTERN}\z")],
            "raw": Annotated[bytes, Field(min_length=8, max_length=8)],
        })
        return call, verify, {"rows": ROWS, "input": "list", "output": "dictionaries or full exception"}, None
    return record_report({"display": text_rules(8, 32, MULTIBYTE_PATTERN), "raw": raw_rule()}, rows, failures)


def wide_rows(variant):
    order = list(range(len(WIDE_FIELDS)))
    random.Random(SEED).shuffle(order)
    usernames = [f"user_{i:04d}" for i in range(1024)]
    rows = []
    for i in range(ROWS):
        values = (
            usernames[i % len(usernames)], display_name(i), peers.STATES[i % len(peers.STATES)],
            i + 1, 18 + i % 101, i % 2 == 0, RAW, None if i % 10 == 0 else "ready",
        )
        keys = tuple((" " + name)[1:] for name in WIDE_FIELDS) if i % 2 else WIDE_FIELDS
        rows.append({keys[j]: values[j] for j in order})
    if variant == "sparse":
        modifications = (("username", "Invalid!"), ("display", "e" * 7 + "!"), ("state", "invalid"),
                         ("age", 17), ("account", 1_000_000_001), ("raw", RAW[:-1]))
        for index, i in enumerate(range(99, ROWS, 100)):
            key, value = modifications[index % len(modifications)]
            rows[i][key] = value
    return rows


def wide_annotations():
    import licanius as lc

    return {
        "username": text_rules(3, 32, peers.USERNAME),
        "display": text_rules(8, 32, MULTIBYTE_PATTERN),
        "state": Annotated[str, lc.OneOf(*peers.STATES)],
        "account": Annotated[int, lc.Ge(1), lc.Le(1_000_000_000)],
        "age": Annotated[int, lc.Ge(18), lc.Le(118)],
        "active": bool, "raw": raw_rule(), "note": str | None,
    }


def wide_pydantic_annotations():
    from pydantic import Field, StringConstraints

    return {
        "username": Annotated[str, StringConstraints(min_length=3, max_length=32, pattern=peers.FULL_REGEX)],
        "display": Annotated[str, StringConstraints(min_length=8, max_length=32,
                                                     pattern=rf"\A{MULTIBYTE_PATTERN}\z")],
        "state": Literal[*peers.STATES],
        "account": Annotated[int, Field(ge=1, le=1_000_000_000)],
        "age": Annotated[int, Field(ge=18, le=118)], "active": bool,
        "raw": Annotated[bytes, Field(min_length=8, max_length=8)], "note": str | None,
    }


def wide_peer_case(variant, engine):
    rows = wide_rows(variant)
    failures = []
    username = re.compile(peers.USERNAME).fullmatch
    display = re.compile(MULTIBYTE_PATTERN).fullmatch
    for i, row in enumerate(rows):
        codes = (
            regex_issue(row["username"], 3, 32, username),
            regex_issue(row["display"], 8, 32, display),
            None if row["state"] in peers.STATES else "not_in_set",
            "upper_bound" if row["account"] > 1_000_000_000 else None,
            "lower_bound" if row["age"] < 18 else None,
            None, bytes_issue(row["raw"]),
        )
        failures.extend((i, f, code) for f, code in enumerate(codes) if code)
    require(len(failures) == (1000 if variant == "sparse" else 0), "wide fixture differs from plan")
    if engine == "pydantic":
        call, verify = peers.pydantic_records_adapter(rows, failures, wide_pydantic_annotations())
        return call, verify, {"rows": ROWS, "input": "list", "output": "dictionaries or full exception"}, None
    return record_report(wide_annotations(), rows, failures)


def mixed_case(mode):
    import licanius as lc
    rows = wide_rows("valid")
    converts = mode in ("coerce", "output")
    original = tuple(rows)
    if converts:
        for i in range(0, len(rows), 10):
            rows[i]["age"] = str(rows[i]["age"])
    snapshot = [row.copy() for row in rows]
    schema = build_model(wide_annotations())
    opts = {"max_errors": CAP, "summarize": True}
    verify = report_verifier(len(rows), {}, [], CAP, WIDE_FIELDS, True)
    if mode == "output":
        call = lambda: lc.records.read(rows).normalize(
            schema,
            coerce=True,
            options=lc.ValidationOptions(max_errors=opts["max_errors"], summarize=opts["summarize"]),
        )
    else:
        call = lambda: lc.records.read(iter(rows) if mode == "iterator" else rows).validate(
            schema,
            coerce=converts,
            options=lc.ValidationOptions(max_errors=opts["max_errors"], summarize=opts["summarize"]),
        )

    def check(result):
        require(all(row is source for row, source in zip(rows, original, strict=True)) and rows == snapshot,
                "validation changed the original records")
        if mode != "output":
            return verify(result)
        report, output = result
        require(output is not rows and output is not None and len(output) == len(rows), "wrong normalized list")
        for i, (before, after) in enumerate(zip(rows, output, strict=True)):
            require(after is not before and tuple(after) == WIDE_FIELDS, "normalized row ownership or order")
            require(type(after["age"]) is int and after == {**before, "age": 18 + i % 101},
                    "wrong normalized row")
        return {**verify(report), "output_rows": len(output), "converted_rows": len(rows) // 10}

    return call, check, {"rows": len(rows), "max_errors": CAP, "summarize": True, "input": mode}, None


def regex_case(kind, variant):
    from licanius import Pattern

    patterns = {
        "full": (SHORT_PATTERN, "full", "aé中💡", "a!"), "search": (SHORT_PATTERN, "search", "aé中💡", "!"),
        "word": (WORD_FALLBACK, "full", "user_1024", "user_1024!"),
        "size": (LARGE_DFA_PATTERN, "full", "a" * 24, "a" * 23),
        "ambiguous": (AMBIGUOUS_PATTERN, "full", "bba" + "b" * 16, "b" * 19),
    }
    expr, mode, valid, invalid = patterns[kind]
    matches = getattr(re.compile(expr), "fullmatch" if mode == "full" else "search")
    require(matches(valid) and not matches(invalid), "regex fixture differs from oracle")
    bad = range(99, ROWS, 100) if variant == "sparse" else ()
    rows = [{"text": valid} for _ in range(ROWS)]
    if variant == "late":
        bad = (ROWS - 1,)
        invalid = "b" * 65_535
        require(not matches(invalid), "late fixture must fail the match")
    for i in bad:
        rows[i]["text"] = invalid
    return record_report({"text": Annotated[str, Pattern(expr, mode=mode)]}, rows,
                         [(i, 0, "pattern_mismatch") for i in bad])


def format_case(kind, variant):
    import licanius as lc

    declaration = {"email": lc.Email, "url": lc.Url, "uuid": lc.Uuid}[kind]
    valid = [text for text, accepts in peers.FORMAT_CASES[kind] if accepts]
    invalid = [text for text, accepts in peers.FORMAT_CASES[kind] if not accepts]
    rows = [{"text": valid[i % len(valid)]} for i in range(ROWS)]
    bad = range(99, ROWS, 100) if variant == "sparse" else ()
    for i, row in enumerate(bad):
        rows[row]["text"] = invalid[i % len(invalid)]
    return record_report({"text": Annotated[str, declaration()]}, rows,
                         [(i, 0, f"invalid_{kind}") for i in bad])


def short_case(alphabet, length):
    from licanius import Pattern

    unit = "a" if alphabet == "ascii" else "aé中💡"
    sample = (unit * length)[:length]
    require(bool(re.fullmatch(SHORT_PATTERN, sample)), "short fixture differs from oracle")
    return record_report({"text": Annotated[str, Pattern(SHORT_PATTERN, mode="full")]},
                         [{"text": sample} for _ in range(ROWS)], [])


def arrow_pattern_case(n, mode, variant, layout, cap, workers):
    import licanius as lc
    import numpy as np
    import pyarrow as pa

    wide = layout == "sliced"
    import licanius.arrow as lca

    schema = build_model({
        "text": Annotated[lca.LargeUtf8 if wide else str, lc.Pattern(ARROW_PATTERN, mode=mode)],
        "raw": Annotated[lca.LargeBinary if wide else bytes, lc.ExactLength(len(RAW))],
    }, arrow=wide)
    texts = run_phase_05.token_cases("unicode") + ["é中"]
    payloads = [RAW] * (len(texts) - 1) + [b"short"]
    ids = np.arange(n + int(wide), dtype=np.int32) % (len(texts) - 1)
    logical = ids[int(wide):]
    if variant == "sparse":
        logical[::100] = len(texts) - 1
    elif variant == "dense":
        logical[:] = len(texts) - 1

    match = re.compile(ARROW_PATTERN)
    matches = match.fullmatch if mode == "full" else match.search
    reference = [(None if matches(text) else "pattern_mismatch", bytes_issue(payload))
                 for text, payload in zip(texts, payloads, strict=True)]
    groups = Counter()
    for i, count in enumerate(np.bincount(logical, minlength=len(texts))):
        for field, code in enumerate(reference[i]):
            if code and count:
                groups[field, code] += int(count)
    prefix = []
    if groups and cap:
        failing = np.flatnonzero(np.isin(logical, [i for i, codes in enumerate(reference) if any(codes)]))
        for row in failing[:cap]:
            prefix.extend((int(row), field, code) for field, code in enumerate(reference[logical[row]]) if code)
    data_type = pa.large_string() if wide else pa.string()
    binary_type = pa.large_binary() if wide else pa.binary()
    take = pa.array(ids)
    batch = pa.record_batch(
        [pa.array(texts, type=data_type).take(take), pa.array(payloads, type=binary_type).take(take)],
        names=["text", "raw"],
    )
    if wide:
        batch = batch.slice(1, n)
        data = pa.Table.from_batches([batch.slice(i, 250_000) for i in range(0, n, 250_000)])
    else:
        data = batch
    verify = report_verifier(n, groups, prefix, cap, ["text", "raw"], True)

    def check(report):
        measured = verify(report)
        if variant == "dense":
            require(measured["effective_workers"] > 1, "dense Arrow fixture ran without parallel workers")
        return measured

    metadata = {"rows": n, "max_errors": cap, "summarize": True, "requested_workers": workers,
                "input": layout, "producer_buffer_bytes": data.get_total_buffer_size(),
                "input_logical_bytes": data.nbytes}
    return (
        lambda: lc.arrow.read(data, workers=workers).validate(
            schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
        ),
        check,
        metadata,
        None,
    )


def compile_case(kind):
    import licanius as lc

    if kind == "accelerated":
        annotations = {"text": Annotated[str, lc.Pattern(peers.USERNAME, mode="full")]}
        row = {"text": "user_1024"}
    elif kind == "dfa-limit":
        annotations = {"text": Annotated[str, lc.Pattern(LARGE_DFA_PATTERN, mode="full")]}
        row = {"text": "a" * 24}
    else:
        allowed = tuple("a" * 3898 + f"{i:02d}" for i in range(64))
        member = Annotated[str, lc.Pattern(r"a+[0-9]{2}", mode="full"), lc.OneOf(*allowed)]
        plain = Annotated[str, lc.Pattern(r"[a-z]+[0-9]*", mode="full")]
        annotations = {**{f"member{i}": member for i in range(32)},
                       **{f"plain{i}": plain for i in range(128)}}
        row = {key: allowed[0] if key.startswith("member") else "token42" for key in annotations}

    def verify(schema):
        import licanius as lc
        require(lc.records.read_one(row).validate(schema).valid, "cold compile produced an invalid schema")
        return {"prepared_rule_bytes": prepared_rule_bytes(schema)}

    metadata = {"rows": 0, "schema_fields": len(annotations)}
    if kind != "aggregate":
        metadata["timing_batch_size"] = 32
    return lambda: build_model(annotations), verify, metadata, None


def prepare(scenario, engine):
    kind, *params = scenario.split(":")
    if kind in ("repeated", "distinct"):
        return username_case(ROWS, params[0], CAP, "list", distinct=kind == "distinct", engine=engine)
    if kind == "multibyte":
        return multibyte_case(params[0], engine)
    if kind == "wide":
        return wide_peer_case(params[0], engine)
    if kind == "mixed":
        return mixed_case(params[0])
    if kind == "username":
        n, variant, cap, mode = params
        return username_case(int(n), variant, int(cap), mode)
    if kind == "records-memory":
        from licanius import Pattern

        rows = [{"text": "aé中💡", "raw": RAW} for _ in range(int(params[0]))]
        return record_report({"text": Annotated[str, Pattern(SHORT_PATTERN, mode="full")],
                              "raw": raw_rule()}, rows, [])
    if kind == "short":
        return short_case(params[0], int(params[1]))
    if kind == "regex":
        return regex_case(*params)
    if kind == "format":
        return format_case(*params)
    if kind == "length-literal":
        from licanius import Contains, MinLength

        return record_report({"text": Annotated[str, MinLength(2), Contains("é")]},
                             [{"text": "aé中💡"} for _ in range(ROWS)], [])
    if kind == "arrow-pattern":
        n, mode, variant, layout, cap, workers = params
        return arrow_pattern_case(int(n), mode, variant, layout, int(cap), int(workers))
    if kind == "compile" and params[0] != "2":
        return compile_case(params[0])
    if kind in ("binary", "empty"):
        import run_python_text

        return run_python_text.prepare("binary:4:repeated" if kind == "binary" else "ascii:0:repeated", engine)
    if kind == "numeric":
        from run_phase_03 import rows_case

        return rows_case(ROWS, "valid", CAP, "candidate-summary")
    return run_phase_05.prepare(scenario, "candidate" if scenario in HISTORICAL_CONTROLS else engine)
