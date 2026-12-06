#!/usr/bin/env python3
"""Compare two installed Licanius wheels against fixed compatibility fixtures."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
import importlib.metadata
import inspect
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import sysconfig
import tempfile
from zipfile import ZipFile


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _tool_version(command: list[str]) -> str | None:
    try:
        return subprocess.run(command, check=True, text=True, capture_output=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _issues(report: object) -> list[tuple[int, int | None, str | None, str]]:
    return [
        (item.row, item.field_index, item.field, item.code)
        for item in report.errors
    ]


def _report_behavior(report: object) -> dict[str, object]:
    return asdict(report)


def _check_report(
    report: object,
    expected_issues: list[tuple[int, int | None, str | None, str]],
    expected_count: int,
    expected_rows: int = 2,
) -> None:
    assert _issues(report) == expected_issues
    assert report.error_count == expected_count
    assert report.rows_examined == expected_rows
    assert report.valid is (expected_count == 0)
    assert report.truncated is (expected_count > len(report.errors))
    assert report.managed_bytes == sum(size for _, size in report.capacities)


def _verify_installed_wheel(site: Path, wheel: Path) -> int:
    checked = 0
    with ZipFile(wheel) as archive:
        for member in archive.namelist():
            if member.endswith("/") or member.endswith(".dist-info/RECORD"):
                continue
            installed = site.joinpath(*Path(member).parts)
            if not installed.is_file() or installed.read_bytes() != archive.read(member):
                raise RuntimeError(f"installed file does not match wheel: {member}")
            checked += 1
    if checked == 0:
        raise RuntimeError("wheel contained no files to verify")
    return checked


def _capture(site: Path) -> dict[str, object]:
    import pyarrow as pa
    import licanius
    from typing import Annotated

    package_file = Path(licanius.__file__).resolve()
    if not package_file.is_relative_to(site.resolve()):
        raise RuntimeError(f"licanius imported outside installed site: {package_file}")
    native_file = Path(importlib.import_module("licanius._native").__file__).resolve()
    if not native_file.is_relative_to(site.resolve()):
        raise RuntimeError(f"native extension imported outside installed site: {native_file}")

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

    row_strict = schema.validate_rows(rows, max_errors=3, summarize=True)
    json_strict = schema.validate_json(payload, max_errors=3)
    _check_report(row_strict, strict_issues, 4)
    _check_report(json_strict, strict_issues, 4)
    assert row_strict.failure_summary is not None
    assert sum(item.count for item in row_strict.failure_summary) == 4

    strict_full_issues = [
        *strict_issues,
        (1, 2, "label", "missing_field"),
    ]
    row_strict_full = schema.validate_rows(rows, max_errors=5, summarize=True)
    json_strict_full = schema.validate_json(payload, max_errors=5)
    _check_report(row_strict_full, strict_full_issues, 4)
    _check_report(json_strict_full, strict_full_issues, 4)

    row_coercion = schema.validate_rows(rows, max_errors=3, coerce=True, summarize=True)
    json_coercion = schema.validate_json(payload, max_errors=3, coerce=True)
    _check_report(row_coercion, coercion_issues, 3)
    _check_report(json_coercion, coercion_issues, 3)
    assert row_coercion.failure_summary is not None
    assert sum(item.count for item in row_coercion.failure_summary) == 3

    row_output_report, row_output_failure = schema.coerce_rows(
        rows, max_errors=3, summarize=True,
    )
    json_output_report, json_output_failure = schema.coerce_json(payload, max_errors=3)
    _check_report(row_output_report, coercion_issues, 3)
    _check_report(json_output_report, coercion_issues, 3)
    assert row_output_failure is json_output_failure is None

    valid_rows = [{"label": "ready", "quantity": "2", "ident": 9007199254740993}]
    valid_payload = b'[{"label":"ready","quantity":"2","ident":9007199254740993}]'
    row_success_report, row_success = schema.coerce_rows(valid_rows, max_errors=3)
    json_success_report, json_success = schema.coerce_json(valid_payload, max_errors=3)
    assert row_success_report.valid and json_success_report.valid
    expected_output = [{"ident": 9007199254740993, "quantity": 2, "label": "ready"}]
    assert row_success == json_success == expected_output
    row_output_keys = list(row_success[0])
    assert row_output_keys == ["label", "quantity", "ident"]
    assert list(json_success[0]) == ["ident", "quantity", "label"]

    arrow_source = pa.table({
        "ident": pa.array([9007199254740993, 9007199254740994], type=pa.uint64()),
        "quantity": pa.array([0, 1], type=pa.uint16()),
        "label": pa.array(["ok", "ready"], type=pa.string()),
    })
    arrow_report = schema.validate_many(arrow_source, max_errors=3, summarize=True)
    arrow_issues = [(0, 1, "quantity", "lower_bound")]
    _check_report(arrow_report, arrow_issues, 1)
    assert arrow_report.failure_summary is not None
    assert sum(item.count for item in arrow_report.failure_summary) == 1

    modes = (
        "arrow", "rows", "rows_coerce", "rows_output",
        "json", "json_coerce", "json_output",
    )
    estimates = {
        mode: asdict(schema.estimate_workspace(max_errors=3, mode=mode))
        for mode in modes
    }
    estimates.update({
        "arrow_summarize": asdict(schema.estimate_workspace(
            max_errors=3, mode="arrow", summarize=True,
        )),
        "rows_summarize": asdict(schema.estimate_workspace(
            max_errors=3, mode="rows", summarize=True,
        )),
        "rows_coerce_summarize": asdict(schema.estimate_workspace(
            max_errors=3, mode="rows_coerce", summarize=True,
        )),
        "rows_output_summarize": asdict(schema.estimate_workspace(
            max_errors=3, mode="rows_output", summarize=True,
        )),
    })
    for estimate in estimates.values():
        assert sum(size for _, size in estimate["categories"]) == estimate["required_bytes"]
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
        assert report.managed_bytes == estimates[mode]["required_bytes"]
        assert report.capacities == tuple(tuple(item) for item in estimates[mode]["categories"])

    json_only_estimate = estimates["json"]
    try:
        schema.validate_json(
            valid_payload,
            max_errors=3,
            memory_budget=json_only_estimate["required_bytes"] - 1,
        )
    except licanius.MemoryBudgetError as error:
        budget_error = {
            "class": type(error).__name__,
            "required_bytes": error.required_bytes,
            "budget_bytes": error.budget_bytes,
            "message": str(error),
        }
    else:
        raise AssertionError("one-byte-short JSON budget unexpectedly succeeded")
    assert budget_error["required_bytes"] == json_only_estimate["required_bytes"]
    assert budget_error["budget_bytes"] == json_only_estimate["required_bytes"] - 1

    try:
        schema.validate_json(b"[]x")
    except licanius.JsonDocumentError as error:
        document_error = {
            "class": type(error).__name__,
            "code": error.code,
            "byte_offset": error.byte_offset,
            "message": str(error),
        }
    else:
        raise AssertionError("trailing JSON input unexpectedly succeeded")
    assert document_error["code"] == "trailing_input"
    assert document_error["byte_offset"] == 2
    restored = pickle_round_trip(licanius.JsonDocumentError("duplicate_key", 8))
    assert (restored.code, restored.byte_offset) == ("duplicate_key", 8)

    signatures = {
        name: str(inspect.signature(getattr(schema, name)))
        for name in ("estimate_workspace", "validate_json", "coerce_json")
    }
    for name in ("validate_json", "coerce_json"):
        method = getattr(licanius.CompiledSchema, name)
        assert pickle_round_trip(method) is method

    return {
        "public_exports": sorted(licanius.__all__),
        "public_signatures": signatures,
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
            "rows_output_keys": row_output_keys,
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
            "json_method_round_trips": ["validate_json", "coerce_json"],
        },
        "producer": {"pyarrow": pa.__version__},
    }


def pickle_round_trip(value: object) -> object:
    import pickle

    return pickle.loads(pickle.dumps(value))


def _capture_worker(site: Path, wheel: Path) -> None:
    installed_files_checked = _verify_installed_wheel(site, wheel)
    behavior = _capture(site)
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


def _record(
    *,
    label: str,
    wheel: Path,
    site: Path,
    commit: str,
    lockfile: Path | None,
) -> dict[str, object]:
    capture = _run_capture(site, wheel)
    return {
        "label": label,
        "commit": commit,
        "cargo_lock_sha256": None if lockfile is None else _sha256(lockfile),
        "wheel": wheel.name,
        "wheel_sha256": _sha256(wheel),
        "installed_wheel_verified": capture["installed_files_checked"] > 0,
        "installed_files_checked": capture["installed_files_checked"],
        "package_version": capture["package_version"],
        "behavior": capture["behavior"],
    }


def _compare_args() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-wheel", type=Path, required=True)
    parser.add_argument("--baseline-site", type=Path, required=True)
    parser.add_argument("--baseline-commit", required=True)
    parser.add_argument("--baseline-lockfile", type=Path)
    parser.add_argument("--candidate-wheel", type=Path, required=True)
    parser.add_argument("--candidate-site", type=Path, required=True)
    parser.add_argument("--candidate-commit", required=True)
    parser.add_argument("--candidate-lockfile", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    return parser


def _write_record(args: argparse.Namespace) -> bool:
    baseline = _record(
        label="baseline",
        wheel=args.baseline_wheel.resolve(),
        site=args.baseline_site.resolve(),
        commit=args.baseline_commit,
        lockfile=None if args.baseline_lockfile is None else args.baseline_lockfile.resolve(),
    )
    candidate = _record(
        label="candidate",
        wheel=args.candidate_wheel.resolve(),
        site=args.candidate_site.resolve(),
        commit=args.candidate_commit,
        lockfile=None if args.candidate_lockfile is None else args.candidate_lockfile.resolve(),
    )
    behavior_equal = baseline["behavior"] == candidate["behavior"]
    record = {
        "schema_version": 1,
        "comparison": {"behavior_equal": behavior_equal},
        "environment": {
            "python": sys.version,
            "implementation": sys.implementation.name,
            "platform": platform.platform(),
            "machine": platform.machine(),
            "hardware_model": _tool_version(["sysctl", "-n", "hw.model"])
            or platform.machine(),
            "platform_tag": sysconfig.get_platform(),
            "rustc": _tool_version(["rustc", "--version"]),
            "cargo": _tool_version(["cargo", "--version"]),
            "maturin": _tool_version(["maturin", "--version"]),
        },
        "baseline": baseline,
        "candidate": candidate,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return behavior_equal


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--capture":
        parser = argparse.ArgumentParser()
        parser.add_argument("--capture", action="store_true")
        parser.add_argument("--site", type=Path, required=True)
        parser.add_argument("--wheel", type=Path, required=True)
        options = parser.parse_args(sys.argv[1:])
        _capture_worker(options.site, options.wheel)
        return 0
    args = _compare_args().parse_args()
    if not args.baseline_wheel.is_file() or not args.candidate_wheel.is_file():
        raise FileNotFoundError("both installed wheel files must be available")
    if not args.baseline_site.is_dir() or not args.candidate_site.is_dir():
        raise FileNotFoundError("install both wheels into separate site directories first")
    if not _write_record(args):
        print(f"installed-wheel behavior differs; see {args.output}", file=sys.stderr)
        return 1
    print(f"installed-wheel behavior matches; evidence written to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
