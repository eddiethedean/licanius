#!/usr/bin/env python3
"""Compare two installed Licanius wheels against fixed compatibility fixtures."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
from importlib import import_module
import importlib.metadata
import inspect
import json
import os
from pathlib import Path
import platform
import re
from statistics import median
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
from time import perf_counter_ns
from types import ModuleType
from zipfile import ZipFile

if __package__:
    from .benchmark_wheels import distribution_wheels
else:
    from benchmark_wheels import distribution_wheels


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _tool_version(command: list[str], *, cwd: Path | None = None) -> str | None:
    try:
        return subprocess.run(
            command, cwd=cwd, check=True, text=True, capture_output=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _issues(report: object) -> list[tuple[int, int | None, str | None, str]]:
    return [
        (item.row, item.field_index, item.source_name if item.code == "extra_field" else item.field, item.code)
        for item in report.errors
    ]


def _report_behavior(report: object) -> dict[str, object]:
    return {
        "rows_examined": report.rows_examined,
        "status": report.status,
        "stage": report.stage,
        "operation": report.operation,
        "error_count": report.error_count,
        "errors": _issues(report),
        "summary": [asdict(entry) for entry in report.failure_summary]
        if report.failure_summary is not None
        else None,
        "workspace": asdict(report.workspace),
        "execution": asdict(report.execution),
    }


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _check_report(
    report: object,
    expected_issues: list[tuple[int, int | None, str | None, str]],
    expected_count: int,
    expected_rows: int = 2,
) -> None:
    _require(_issues(report) == expected_issues, "unexpected ordered findings")
    _require(
        report.error_count == expected_count,
        f"expected {expected_count} errors, got {report.error_count}",
    )
    _require(
        report.rows_examined == expected_rows,
        f"expected {expected_rows} rows, got {report.rows_examined}",
    )
    _require(report.valid is (expected_count == 0), "unexpected report validity")
    _require(report.truncated is (expected_count > len(report.errors)), "unexpected report truncation")
    _require(
        report.workspace.managed_bytes == sum(size for _, size in report.workspace.categories),
        "report capacities do not add up to managed bytes",
    )


def _check_summary(report: object, expected_count: int) -> None:
    summary = report.failure_summary
    _require(summary is not None, "missing failure summary")
    _require(sum(item.count for item in summary) == expected_count, "unexpected failure summary total")


def _check_normalized_output(output, expected, keys, route: str) -> None:
    _require(
        type(output) is list and len(output) == len(expected),
        f"{route}: expected an exact list of rows",
    )
    for index, (row, expected_row) in enumerate(zip(output, expected, strict=True)):
        _require(type(row) is dict, f"{route}: row {index} must be an exact dict")
        _require(
            all(type(key) is str for key in row) and list(row) == keys,
            f"{route}: unexpected keys or key order in row {index}",
        )
        for key, expected_value in expected_row.items():
            value = row[key]
            _require(
                type(value) is type(expected_value) and value == expected_value,
                f"{route}: incorrect type or value for row {index}, field {key}",
            )


def _verify_wheel_files(site: Path, wheel: Path) -> set[Path]:
    site = site.resolve()
    verified_files = set()
    for path in distribution_wheels(wheel).values():
        verified_files.update(_verify_distribution(site, path))
    return verified_files


def _verify_distribution(site: Path, wheel: Path) -> set[Path]:
    verified_files = set()
    with ZipFile(wheel) as archive:
        for member in archive.namelist():
            if member.endswith("/") or member.endswith(".dist-info/RECORD"):
                continue
            installed = site.joinpath(*Path(member).parts)
            if not installed.is_file() or installed.read_bytes() != archive.read(member):
                raise RuntimeError(f"installed file does not match wheel: {member}")
            verified_files.add(installed)
    if not verified_files:
        raise RuntimeError("wheel contained no files to verify")
    return verified_files


_READER_NAMESPACES = ("arrow", "json", "records")


def _capture_reader_interfaces(package: ModuleType) -> dict[str, object]:
    interfaces: dict[str, object] = {}
    for name in _READER_NAMESPACES:
        namespace = getattr(package, name)
        exports = sorted(namespace.__all__)
        # Resolve every export so stale __all__ entries cannot pass comparison.
        symbols = {symbol: getattr(namespace, symbol) for symbol in exports}
        interfaces[name] = {
            "exports": exports,
            "constructors": {
                symbol: str(inspect.signature(value))
                for symbol, value in symbols.items() if symbol in {"read", "read_one", "Settings"}
            },
            "readers": {
                symbol: {
                    method: str(inspect.signature(value))
                    for method, value in inspect.getmembers(reader, inspect.isroutine)
                    if not method.startswith("_")
                }
                for symbol, reader in symbols.items() if symbol in {"Reader", "SingleReader"}
            },
        }
    return interfaces


def _import_verified_wheel(site: Path, wheel: Path) -> tuple[ModuleType, int]:
    verified_files = _verify_wheel_files(site, wheel)
    package = import_module("licanius")
    interfaces = ("licanius", "licanius_api")
    modules = (
        *interfaces,
        *(f"{package}.{namespace}" for package in interfaces for namespace in _READER_NAMESPACES),
        *(f"licanius_{namespace}" for namespace in _READER_NAMESPACES),
        *(f"licanius_{namespace}._{namespace}_native" for namespace in _READER_NAMESPACES),
    )
    for name in modules:
        module = import_module(name)
        source = getattr(module, "__file__", None)
        if source is None or Path(source).resolve() not in verified_files:
            raise RuntimeError(f"{module.__name__} imported outside verified wheel files: {source}")
    return package, len(verified_files)


def _capture(licanius: ModuleType) -> dict[str, object]:
    import licanius as lc
    import pyarrow as pa
    from typing import Annotated

    Record = type(
        "Record",
        (licanius.ValidationModel,),
        {
            "__module__": __name__,
            "__annotations__": {
                "ident": licanius.UInt64,
                "quantity": Annotated[licanius.UInt16, licanius.Ge(1)],
                "label": str,
            },
        },
    )

    schema = Record.compile()
    rows = [
        {"ident": 9007199254740993, "quantity": 0, "label": "ok", "rogue": True},
        {"ident": 9007199254740994, "quantity": "2"},
    ]
    payload = (
        b'[{"ident":9007199254740993,"quantity":0,"label":"ok","rogue":true},'
        b'{"ident":9007199254740994,"quantity":"2"}]'
    )
    strict_issues = [
        (0, 1, "quantity", "lower_bound"),
        (0, None, "rogue", "extra_field"),
        (1, 1, "quantity", "type_mismatch"),
    ]
    coercion_issues = [
        (0, 1, "quantity", "lower_bound"),
        (0, None, "rogue", "extra_field"),
        (1, 2, "label", "missing_field"),
    ]

    row_strict = lc.records.read(rows).validate(schema, options=lc.ValidationOptions(max_errors=3, summarize=True))
    json_strict = lc.json.read(payload).validate(schema, options=lc.ValidationOptions(max_errors=3))
    _check_report(row_strict, strict_issues, 4)
    _check_report(json_strict, strict_issues, 4)
    _check_summary(row_strict, 4)

    strict_full_issues = [
        *strict_issues,
        (1, 2, "label", "missing_field"),
    ]
    row_strict_full = lc.records.read(rows).validate(schema, options=lc.ValidationOptions(max_errors=5, summarize=True))
    json_strict_full = lc.json.read(payload).validate(schema, options=lc.ValidationOptions(max_errors=5))
    _check_report(row_strict_full, strict_full_issues, 4)
    _check_report(json_strict_full, strict_full_issues, 4)

    row_coercion = lc.records.read(rows).validate(
        schema, coerce=True, options=lc.ValidationOptions(max_errors=3, summarize=True)
    )
    json_coercion = lc.json.read(payload).validate(schema, coerce=True, options=lc.ValidationOptions(max_errors=3))
    _check_report(row_coercion, coercion_issues, 3)
    _check_report(json_coercion, coercion_issues, 3)
    _check_summary(row_coercion, 3)

    row_output_report, row_output_failure = lc.records.read(rows).normalize(
        schema, coerce=True, options=lc.ValidationOptions(max_errors=3, summarize=True)
    )
    json_output_report, json_output_failure = lc.json.read(payload).normalize(
        schema, coerce=True, options=lc.ValidationOptions(max_errors=3)
    )
    _check_report(row_output_report, coercion_issues, 3)
    _check_report(json_output_report, coercion_issues, 3)
    _require(row_output_failure is json_output_failure is None, "invalid inputs produced normalized rows")

    valid_rows = [{"label": "ready", "quantity": "2", "ident": 9007199254740993}]
    valid_payload = b'[{"label":"ready","quantity":"2","ident":9007199254740993}]'
    row_success_report, row_success = lc.records.read(valid_rows).normalize(
        schema, coerce=True, options=lc.ValidationOptions(max_errors=3)
    )
    json_success_report, json_success = lc.json.read(valid_payload).normalize(
        schema, coerce=True, options=lc.ValidationOptions(max_errors=3)
    )
    _check_report(row_success_report, [], 0, expected_rows=1)
    _check_report(json_success_report, [], 0, expected_rows=1)
    expected_output = [{"ident": 9007199254740993, "quantity": 2, "label": "ready"}]
    _check_normalized_output(
        row_success, expected_output, ["ident", "quantity", "label"], "Python rows",
    )
    _check_normalized_output(
        json_success, expected_output, ["ident", "quantity", "label"], "JSON",
    )

    arrow_source = pa.table({
        "ident": pa.array([9007199254740993, 9007199254740994], type=pa.uint64()),
        "quantity": pa.array([0, 1], type=pa.uint16()),
        "label": pa.array(["ok", "ready"], type=pa.string()),
    })
    arrow_report = lc.arrow.read(arrow_source).validate(
        schema, options=lc.ValidationOptions(max_errors=3, summarize=True)
    )
    arrow_issues = [(0, 1, "quantity", "lower_bound")]
    _check_report(arrow_report, arrow_issues, 1)
    _check_summary(arrow_report, 1)

    options = lc.ValidationOptions(max_errors=3)
    estimates = {"arrow": asdict(lc.arrow.read(None).estimate_workspace(schema, options=options))}
    for name, reader in (("rows", lc.records.read([])), ("json", lc.json.read(b"[]"))):
        estimates[name] = asdict(reader.estimate_workspace(schema, options=options))
        estimates[name + "_coerce"] = asdict(reader.estimate_workspace(schema, coerce=True, options=options))
        estimates[name + "_output"] = asdict(reader.estimate_workspace(
            schema, operation="normalize", coerce=True, options=options,
        ))
    estimates.update(
        {
            "arrow_summarize": asdict(
                lc.arrow.read(None).estimate_workspace(
                    schema, options=lc.ValidationOptions(max_errors=3, summarize=True)
                )
            ),
            "rows_summarize": asdict(
                lc.records.read([]).estimate_workspace(
                    schema, options=lc.ValidationOptions(max_errors=3, summarize=True)
                )
            ),
            "rows_coerce_summarize": asdict(
                lc.records.read([]).estimate_workspace(
                    schema, coerce=True, options=lc.ValidationOptions(max_errors=3, summarize=True)
                )
            ),
            "rows_output_summarize": asdict(
                lc.records.read([]).estimate_workspace(
                    schema,
                    operation="normalize",
                    coerce=True,
                    options=lc.ValidationOptions(max_errors=3, summarize=True),
                )
            ),
        }
    )
    for mode, estimate in estimates.items():
        _require(
            sum(size for _, size in estimate["categories"]) == estimate["required_bytes"],
            f"{mode}: estimate categories do not add up to required bytes",
        )
    for report, mode in (
        (row_strict, "rows_summarize"),
        (row_coercion, "rows_coerce_summarize"),
        (row_output_report, "rows_output_summarize"),
        (json_strict, "json"),
        (json_coercion, "json_coerce"),
        (json_output_report, "json_output"),
        (row_success_report, "rows_output"),
        (json_success_report, "json_output"),
        (arrow_report, "arrow_summarize"),
    ):
        _require(
            report.workspace.managed_bytes == estimates[mode]["required_bytes"],
            f"{mode}: report bytes differ from estimate",
        )
        _require(
            report.workspace.categories == estimates[mode]["categories"],
            f"{mode}: report categories differ from estimate",
        )

    json_only_estimate = estimates["json"]
    try:
        lc.json.read(valid_payload).validate(
            schema,
            options=lc.ValidationOptions(
                max_errors=3, max_workspace_bytes=json_only_estimate["required_bytes"] - 1
            ),
        )
    except licanius.MemoryBudgetError as error:
        budget_error = {
            "class": type(error).__name__,
            "required_bytes": error.required_bytes,
            "budget_bytes": error.budget_bytes,
            "message": str(error),
        }
    else:
        raise RuntimeError("one-byte-short JSON budget unexpectedly succeeded")
    _require(
        budget_error["required_bytes"] == json_only_estimate["required_bytes"]
        and budget_error["budget_bytes"] == json_only_estimate["required_bytes"] - 1,
        "unexpected required or supplied byte count in JSON budget error",
    )

    try:
        lc.json.read(b'[]x').validate(schema)
    except licanius.JsonDocumentError as error:
        document_error = {
            "class": type(error).__name__,
            "code": error.code,
            "byte_offset": error.byte_offset,
            "message": str(error),
        }
    else:
        raise RuntimeError("trailing JSON input unexpectedly succeeded")
    _require(
        (document_error["code"], document_error["byte_offset"]) == ("trailing_input", 2),
        "unexpected code or offset for trailing JSON input",
    )
    restored = pickle_round_trip(licanius.JsonDocumentError("duplicate_key", 8))
    _require(
        type(restored) is licanius.JsonDocumentError
        and (restored.code, restored.byte_offset) == ("duplicate_key", 8),
        "JSON document error did not survive pickle round trip",
    )

    for name in ("validate", "normalize"):
        method = getattr(licanius.json.Reader, name)
        _require(pickle_round_trip(method) is method, f"{name} did not survive pickle round trip")

    return {
        "public_exports": sorted(licanius.__all__),
        "reader_interfaces": {
            name: _capture_reader_interfaces(import_module(name)) for name in ("licanius", "licanius_api")
        },
        "reports": {
            "arrow": _report_behavior(arrow_report),
            "rows_strict": _report_behavior(row_strict),
            "rows_strict_full": _report_behavior(row_strict_full),
            "rows_coerce": _report_behavior(row_coercion),
            "rows_output_failure": _report_behavior(row_output_report),
            "json_strict": _report_behavior(json_strict),
            "json_strict_full": _report_behavior(json_strict_full),
            "json_coerce": _report_behavior(json_coercion),
            "json_output_failure": _report_behavior(json_output_report),
            "rows_output_success": _report_behavior(row_success_report),
            "json_output_success": _report_behavior(json_success_report),
        },
        "outputs": {
            "rows_output_failure": row_output_failure,
            "json_output_failure": json_output_failure,
            "rows_output_success": row_success,
            "json_output_success": json_success,
            "rows_output_keys": list(row_success[0]),
            "json_output_keys": list(json_success[0]),
        },
        "workspace_estimates": estimates,
        "structured_errors": {
            "json_document": document_error,
            "one_byte_short_budget": budget_error,
        },
        "fixture_expectations": {
            "strict_issues": strict_issues,
            "strict_full_issues": strict_full_issues,
            "coercion_issues": coercion_issues,
            "arrow_issues": arrow_issues,
            "normalized_output": expected_output,
        },
        "pickle_checks": {
            "json_document_error_round_trip": True,
            "json_method_round_trips": ["validate", "normalize"],
        },
        "producer": {"pyarrow": pa.__version__},
    }


def pickle_round_trip(value: object) -> object:
    import pickle

    return pickle.loads(pickle.dumps(value))


def _dispatch_timings(
    licanius: ModuleType, *, warmups: int = 2, repetitions: int = 5, calls_per_sample: int = 50,
) -> dict[str, object]:
    import licanius as lc
    """Measure schema compilation, cached lookup, and small installed calls."""
    import pyarrow as pa
    from typing import Annotated

    def make_model(index: int) -> type:
        return type(
            f"DispatchRecord{index}",
            (licanius.ValidationModel,),
            {
                "__module__": __name__,
                "__annotations__": {
                    "ident": licanius.UInt64,
                    "quantity": Annotated[licanius.UInt16, licanius.Ge(1)],
                    "label": str,
                },
            },
        )

    cold_models = [
        make_model(index)
        for index in range((warmups + repetitions) * calls_per_sample + 1)
    ]
    cold_model_iterator = iter(cold_models)

    def cold_compile():
        return next(cold_model_iterator).compile()

    model = make_model(-1)
    schema = model.compile()
    cached_schema = schema
    row = {"ident": 9007199254740993, "quantity": 3, "label": "ready"}
    strict_rows = [row]
    text_row = {"ident": 9007199254740993, "quantity": "3", "label": "ready"}
    rows = [text_row]
    payload = b'[{"ident":9007199254740993,"quantity":3,"label":"ready"}]'
    output_payload = b'[{"ident":9007199254740993,"quantity":"3","label":"ready"}]'
    table = pa.table({
        "ident": pa.array([9007199254740993], type=pa.uint64()),
        "quantity": pa.array([3], type=pa.uint16()),
        "label": pa.array(["ready"], type=pa.string()),
    })
    metadata = table.schema
    expected = [{"ident": 9007199254740993, "quantity": 3, "label": "ready"}]

    def require_report(report, name: str) -> None:
        try:
            _check_report(report, [], 0, expected_rows=1)
        except RuntimeError as error:
            raise RuntimeError(f"{name}: {error}") from error

    cases = {
        "cold_compile": (cold_compile, lambda result: _require(
            result.fields == ("ident", "quantity", "label"), "cold compile changed fields",
        )),
        "cached_compile": (model.compile, lambda result: _require(
            result is cached_schema, "cached compile returned a different schema",
        )),
        "estimate_arrow": (lambda: lc.arrow.read(None).estimate_workspace(schema), lambda result: _require(
            result.required_bytes > 0, "Arrow estimate was empty",
        )),
        "estimate_rows": (lambda: lc.records.read([]).estimate_workspace(schema), lambda result: _require(
            result.required_bytes > 0, "row estimate was empty",
        )),
        "estimate_json": (lambda: lc.json.read(b'[]').estimate_workspace(schema), lambda result: _require(
            result.required_bytes > 0, "JSON estimate was empty",
        )),
        "check_schema": (lambda: lc.arrow.read(None).check_schema(schema, metadata), lambda result: _require(
            result.valid, "schema check rejected the matching schema",
        )),
        "arrow_validate": (lambda: lc.arrow.read(table).validate(schema), lambda result: require_report(
            result, "Arrow validation",
        )),
        "validate_row": (lambda: lc.records.read_one(row).validate(schema), lambda result: require_report(
            result, "single-row validation",
        )),
        "records_validate": (lambda: lc.records.read(strict_rows).validate(schema), lambda result: require_report(
            result, "row validation",
        )),
        "records_normalize": (lambda: lc.records.read(rows).normalize(schema, coerce=True), lambda result: (
            require_report(result[0], "row normalization"),
            _check_normalized_output(result[1], expected, list(expected[0]), "row normalization"),
        )),
        "json_validate": (lambda: lc.json.read(payload).validate(schema), lambda result: require_report(
            result, "JSON validation",
        )),
        "json_normalize": (lambda: lc.json.read(output_payload).normalize(schema, coerce=True), lambda result: (
            require_report(result[0], "JSON normalization"),
            _check_normalized_output(result[1], expected, list(expected[0]), "JSON normalization"),
        )),
    }

    samples: dict[str, list[float]] = {}
    for name, (call, verify) in cases.items():
        verify(call())
        for _ in range(warmups):
            for _ in range(calls_per_sample):
                verify(call())
        case_samples = []
        for _ in range(repetitions):
            # Keep each result until the timer stops, so checking and releasing
            # the results happen outside the measured interval.
            results = [None] * calls_per_sample
            started = perf_counter_ns()
            for index in range(calls_per_sample):
                results[index] = call()
            elapsed = perf_counter_ns() - started
            for index in range(calls_per_sample):
                verify(results[index])
            del results
            case_samples.append(elapsed / calls_per_sample)
        samples[name] = case_samples
    return {
        "processes": 1,
        "warmup_batches": warmups,
        "timed_batches": repetitions,
        "calls_per_batch": calls_per_sample,
        "units": "nanoseconds_per_public_call",
        "samples": samples,
    }


def _scalar_batch_timings(
    licanius: ModuleType, *, rows: int = 100_000, warmups: int = 2, repetitions: int = 5,
) -> dict[str, object]:
    import licanius as lc
    """Time public calls on prepared inputs and verify each result outside the timer."""
    from typing import Annotated

    model = type("ScalarBatchRecord", (licanius.ValidationModel,), {"__annotations__": {
        "whole": Annotated[licanius.UInt16, licanius.Ge(1)],
        "exact": licanius.Float32,
        "wide": licanius.Float64,
        "flag": licanius.Bool,
    }})
    schema = model.compile()
    keys = ["whole", "exact", "wide", "flag"]
    canonical, numeric, strings = [], [], []
    for index in range(rows):
        n = index % 100 + 1
        flag = bool(index % 2)
        # Above the signed 64-bit maximum on odd rows, with an exact binary64
        # representation. This exercises both integer widening helpers.
        wide = (1 << 63) + n * 2048 if flag else -n * 2048
        canonical.append(dict(zip(keys, (n, float(n), float(wide), flag), strict=True)))
        numeric.append(dict(zip(keys, (float(n), n, wide, int(flag)), strict=True)))
        strings.append(dict(zip(keys, (str(n), str(n), str(wide), str(flag).lower()), strict=True)))
    numeric_json = json.dumps(numeric, separators=(",", ":")).encode("ascii")
    text_json = json.dumps(strings, separators=(",", ":")).encode("ascii")

    options = {"max_errors": 100}
    cases = {
        "prepared_rows": (
            lambda: lc.records.read(canonical).validate(
                schema, options=lc.ValidationOptions(max_errors=options["max_errors"])
            ),
            False,
        ),
        "numeric_rows_report": (
            lambda: lc.records.read(numeric).validate(
                schema, coerce=True, options=lc.ValidationOptions(max_errors=options["max_errors"])
            ),
            False,
        ),
        "text_rows_report": (
            lambda: lc.records.read(strings).validate(
                schema, coerce=True, options=lc.ValidationOptions(max_errors=options["max_errors"])
            ),
            False,
        ),
        "numeric_rows_output": (
            lambda: lc.records.read(numeric).normalize(
                schema, coerce=True, options=lc.ValidationOptions(max_errors=options["max_errors"])
            ),
            True,
        ),
        "numeric_json_report": (
            lambda: lc.json.read(numeric_json).validate(
                schema, coerce=True, options=lc.ValidationOptions(max_errors=options["max_errors"])
            ),
            False,
        ),
        "text_json_report": (
            lambda: lc.json.read(text_json).validate(
                schema, coerce=True, options=lc.ValidationOptions(max_errors=options["max_errors"])
            ),
            False,
        ),
        "numeric_json_output": (
            lambda: lc.json.read(numeric_json).normalize(
                schema, coerce=True, options=lc.ValidationOptions(max_errors=options["max_errors"])
            ),
            True,
        ),
    }
    reports = {}
    samples = {}
    for name, (call, normalize) in cases.items():
        samples[name] = []
        for index in range(warmups + repetitions):
            started = perf_counter_ns()
            result = call()
            elapsed = perf_counter_ns() - started
            report, output = result if normalize else (result, None)
            try:
                _check_report(report, [], 0, expected_rows=rows)
                if normalize:
                    _check_normalized_output(output, canonical, keys, name)
                behavior = _report_behavior(report)
                _require(
                    behavior == reports.setdefault(name, behavior),
                    "report changed between calls",
                )
            except RuntimeError as error:
                raise RuntimeError(f"{name}, call {index + 1}: {error}") from error
            if index >= warmups:
                samples[name].append(elapsed)
            del result, report, output
    return {
        "rows_per_call": rows,
        "max_errors": options["max_errors"],
        "warmups": warmups,
        "timed_calls": repetitions,
        "json_inputs": {
            name: {"bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
            for name, payload in (("numeric", numeric_json), ("text", text_json))
        },
        "reports": reports,
        "samples_ns": samples,
    }


def _measurement_worker(site: Path, wheel: Path, *, scalar_batches: bool = False) -> None:
    package, _ = _import_verified_wheel(site, wheel)
    measurements = _scalar_batch_timings(package) if scalar_batches else _dispatch_timings(package)
    print(json.dumps(measurements, sort_keys=True, separators=(",", ":")))


def _run_measurement(site: Path, wheel: Path, *, scalar_batches: bool = False) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="licanius-refactor-measure-") as working_dir:
        result = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--measure",
                "--site",
                str(site.resolve()),
                "--wheel",
                str(wheel.resolve()),
                *(["--scalar-batches"] if scalar_batches else []),
            ],
            cwd=working_dir,
            env={**os.environ, "PYTHONPATH": str(site.resolve())},
            text=True,
            capture_output=True,
        )
        if result.returncode != 0:
            raise RuntimeError(f"installed-wheel measurement failed:\n{result.stderr}")
        return json.loads(result.stdout)


def _run_measurements(site: Path, wheel: Path) -> dict[str, object]:
    process_samples = [_run_measurement(site, wheel) for _ in range(3)]
    first = process_samples[0]
    for process in process_samples[1:]:
        _require(
            process["samples"].keys() == first["samples"].keys(),
            "measurement cases differed between fresh processes",
        )
    return {
        "processes": len(process_samples),
        "warmup_batches_per_process": first["warmup_batches"],
        "timed_batches_per_process": first["timed_batches"],
        "calls_per_batch": first["calls_per_batch"],
        "units": first["units"],
        "samples": {
            name: [process["samples"][name] for process in process_samples]
            for name in first["samples"]
        },
    }

def _capture_worker(site: Path, wheel: Path) -> None:
    package, installed_files_checked = _import_verified_wheel(site, wheel)
    behavior = _capture(package)
    print(json.dumps({
        "package_version": importlib.metadata.version("licanius"),
        "installed_files_checked": installed_files_checked,
        "behavior": behavior,
    }, sort_keys=True, separators=(",", ":")))


def _run_capture(site: Path, wheel: Path) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="licanius-refactor-capture-") as working_dir:
        environment = os.environ.copy()
        environment.pop("PYTHONPATH", None)
        environment["PYTHONPATH"] = str(site.resolve())
        result = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--capture",
                "--site",
                str(site.resolve()),
                "--wheel",
                str(wheel.resolve()),
            ],
            cwd=working_dir,
            env=environment,
            text=True,
            capture_output=True,
        )
        if result.returncode != 0:
            raise RuntimeError(f"installed-wheel capture failed:\n{result.stderr}")
    return json.loads(result.stdout)


def _build_wheel(ref: str, output: Path) -> Path:
    commit = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"],
        text=True,
    ).strip()
    output = output.resolve()
    output.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="licanius-refactor-build-") as directory:
        root = Path(directory)
        source = root / "source"
        source.mkdir()
        archive = root / "source.tar"
        subprocess.run(
            ["git", "archive", "--format=tar", "--output", str(archive), commit],
            check=True,
        )
        with tarfile.open(archive) as snapshot:
            snapshot.extractall(source, filter="data")
        lock_hash = _sha256(source / "Cargo.lock")
        subprocess.run(
            [sys.executable, "scripts/build_adapter_wheels.py", "--out", str(output)],
            cwd=source,
            check=True,
        )
        toolchain = {
            "rustc": _tool_version(["rustc", "--version"], cwd=source),
            "cargo": _tool_version(["cargo", "--version"], cwd=source),
            "maturin": _tool_version(["maturin", "--version"], cwd=source),
            "python": sys.version,
            "platform": platform.platform(),
        }
    wheels = list(output.glob("licanius-*.whl"))
    _require(len(wheels) == 1, f"expected exactly one wheel in {output}")
    wheel = wheels[0]
    manifest = output / "wheel-manifest.json"
    manifest.write_text(json.dumps({
        "schema_version": 2,
        "distributions": _wheel_digests(wheel),
        "commit": commit,
        "cargo_lock_sha256": lock_hash,
        "wheel": wheel.name,
        "wheel_sha256": _sha256(wheel),
        "build_environment": toolchain,
    }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def _wheel_digests(wheel: Path) -> dict[str, str]:
    return {path.name: _sha256(path) for path in distribution_wheels(wheel).values()}


def _verified_manifest(manifest: Path, wheel: Path) -> dict[str, object]:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    _require(
        isinstance(data, dict) and data.get("schema_version") == 2,
        f"{manifest}: unsupported wheel manifest",
    )
    commit = data.get("commit")
    lock_hash = data.get("cargo_lock_sha256")
    _require(
        isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", commit) is not None,
        f"{manifest}: expected a full source commit hash",
    )
    _require(
        isinstance(lock_hash, str) and re.fullmatch(r"[0-9a-f]{64}", lock_hash) is not None,
        f"{manifest}: expected a Cargo.lock SHA-256",
    )
    _require(isinstance(data.get("build_environment"), dict), f"{manifest}: missing build environment")
    _require(data.get("wheel") == wheel.name, f"{manifest}: wheel filename does not match")
    _require(data.get("wheel_sha256") == _sha256(wheel), f"{manifest}: wheel SHA-256 does not match")
    _require(data.get("distributions") == _wheel_digests(wheel), f"{manifest}: distribution SHA-256 mismatch")
    return data


def _record(
    *,
    label: str,
    wheel: Path,
    site: Path,
    manifest: Path,
) -> dict[str, object]:
    provenance = _verified_manifest(manifest, wheel)
    capture = _run_capture(site, wheel)
    return {
        "label": label,
        "commit": provenance["commit"],
        "cargo_lock_sha256": provenance["cargo_lock_sha256"],
        "wheel": provenance["wheel"],
        "wheel_sha256": provenance["wheel_sha256"],
        "distributions": provenance["distributions"],
        "build_environment": provenance["build_environment"],
        "installed_wheel_verified": capture["installed_files_checked"] > 0,
        "installed_files_checked": capture["installed_files_checked"],
        "package_version": capture["package_version"],
        "behavior": capture["behavior"],
        "dispatch_timings": _run_measurements(site, wheel),
    }


def _compare_args() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-wheel", type=Path, required=True)
    parser.add_argument("--baseline-site", type=Path, required=True)
    parser.add_argument("--baseline-manifest", type=Path, required=True)
    parser.add_argument("--candidate-wheel", type=Path, required=True)
    parser.add_argument("--candidate-site", type=Path, required=True)
    parser.add_argument("--candidate-manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--scalar-batches", action="store_true",
        help="time prepared row and JSON scalar conversions in paired 100,000-record batches",
    )
    return parser


def _write_scalar_batch_record(args: argparse.Namespace) -> None:
    labels = ("baseline", "candidate")
    sites = {label: getattr(args, f"{label}_site") for label in labels}
    wheels = {label: getattr(args, f"{label}_wheel") for label in labels}
    manifests = {
        label: _verified_manifest(getattr(args, f"{label}_manifest"), wheels[label])
        for label in labels
    }
    rounds = []
    fixture = None
    for index in range(3):
        order = labels if index % 2 == 0 else labels[::-1]
        samples = {}
        for label in order:
            result = _run_measurement(sites[label], wheels[label], scalar_batches=True)
            samples[label] = result.pop("samples_ns")
            if fixture is None:
                fixture = result
            _require(result == fixture, f"{label} round {index + 1}: batch fixture or reports changed")
        rounds.append({"order": order, "samples_ns": samples})
    paired_changes = {
        case: 100 * (median(
            median(run["samples_ns"]["candidate"][case]) / median(run["samples_ns"]["baseline"][case])
            for run in rounds
        ) - 1)
        for case in fixture["reports"]
    }
    record = {
        "schema_version": 1,
        "runner_git_commit": _tool_version(["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parent),
        "environment": {
            "python": sys.version,
            "platform": platform.platform(),
            "cpu": _tool_version(["sysctl", "-n", "machdep.cpu.brand_string"]) or platform.processor(),
            "hardware_model": _tool_version(["sysctl", "-n", "hw.model"]) or platform.machine(),
            "ram_bytes": _tool_version(["sysctl", "-n", "hw.memsize"]),
        },
        "artifacts": manifests,
        "fixture": fixture,
        "rounds": rounds,
        "median_paired_change_percent": paired_changes,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _write_record(args: argparse.Namespace) -> bool:
    baseline = _record(
        label="baseline",
        wheel=args.baseline_wheel.resolve(),
        site=args.baseline_site.resolve(),
        manifest=args.baseline_manifest,
    )
    candidate = _record(
        label="candidate",
        wheel=args.candidate_wheel.resolve(),
        site=args.candidate_site.resolve(),
        manifest=args.candidate_manifest,
    )
    behavior_equal = json.dumps(baseline["behavior"], sort_keys=True) == json.dumps(
        candidate["behavior"], sort_keys=True,
    )
    record = {
        "schema_version": 3,
        "comparison": {"behavior_equal": behavior_equal},
        "environment": {
            "python": sys.version,
            "implementation": sys.implementation.name,
            "platform": platform.platform(),
            "machine": platform.machine(),
            "hardware_model": _tool_version(["sysctl", "-n", "hw.model"])
            or platform.machine(),
            "platform_tag": sysconfig.get_platform(),
        },
        "baseline": baseline,
        "candidate": candidate,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return behavior_equal


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--build-wheel":
        parser = argparse.ArgumentParser(description="Build a wheel and manifest from a committed source tree.")
        parser.add_argument("--build-wheel", metavar="REF", required=True)
        parser.add_argument("--out", type=Path, required=True)
        options = parser.parse_args()
        print(f"wheel manifest written to {_build_wheel(options.build_wheel, options.out)}")
        return 0
    if len(sys.argv) > 1 and sys.argv[1] == "--capture":
        parser = argparse.ArgumentParser()
        parser.add_argument("--capture", action="store_true")
        parser.add_argument("--site", type=Path, required=True)
        parser.add_argument("--wheel", type=Path, required=True)
        options = parser.parse_args(sys.argv[1:])
        _capture_worker(options.site, options.wheel)
        return 0
    if len(sys.argv) > 1 and sys.argv[1] == "--measure":
        parser = argparse.ArgumentParser()
        parser.add_argument("--measure", action="store_true")
        parser.add_argument("--site", type=Path, required=True)
        parser.add_argument("--wheel", type=Path, required=True)
        parser.add_argument("--scalar-batches", action="store_true")
        options = parser.parse_args(sys.argv[1:])
        _measurement_worker(options.site, options.wheel, scalar_batches=options.scalar_batches)
        return 0
    args = _compare_args().parse_args()
    if not args.baseline_wheel.is_file() or not args.candidate_wheel.is_file():
        raise FileNotFoundError("both installed wheel files must be available")
    if not args.baseline_site.is_dir() or not args.candidate_site.is_dir():
        raise FileNotFoundError("install both wheels into separate site directories first")
    _require(args.baseline_site.resolve() != args.candidate_site.resolve(), "use separate install sites")
    if args.scalar_batches:
        _write_scalar_batch_record(args)
        print(f"scalar batch results match; timing evidence written to {args.output}")
        return 0
    if not _write_record(args):
        print(f"installed-wheel behavior differs; see {args.output}", file=sys.stderr)
        return 1
    print(f"installed-wheel behavior matches; evidence written to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
