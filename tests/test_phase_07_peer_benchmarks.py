import json
from pathlib import Path
import sys
from io import StringIO
from types import SimpleNamespace

import pytest

import licanius
import licanius_api

from benchmarks import run_phase_07 as bench


@pytest.mark.parametrize(
    ("suite", "filters"),
    [
        ("primary", ["--case", "json_scan:100:sparse", "--engine", "native_json"]),
        ("output-work", ["--case", "json_output:10000:valid", "--engine", "msgspec_typed_dict"]),
        ("output-work", ["--case", "json_output:10000:valid", "--max-rows", "9999"]),
    ],
)
def test_large_string_cache_requires_an_eligible_selected_route(tmp_path, monkeypatch, capsys, suite, filters):
    output = tmp_path / "result.json"
    monkeypatch.setattr(sys, "argv", [
        "benchmark", "--wheel", str(tmp_path / "candidate.whl"), "--output", str(output),
        "--suite", suite, "--large-string-cache", *filters,
    ])
    with pytest.raises(SystemExit) as error:
        bench.main()
    assert error.value.code == 2
    assert "--large-string-cache requires a selected native nested JSON output case" in capsys.readouterr().err
    assert not output.exists()


def test_worker_records_the_effective_string_cache(tmp_path, monkeypatch, capsys):
    case = bench.Case("json_output", 1)
    fixture = tmp_path / "orders.json"
    bench.write_payload(fixture, case)
    # Exercise the worker protocol on Windows as well as Unix.
    monkeypatch.setitem(sys.modules, "resource", SimpleNamespace(
        RUSAGE_SELF=0, getrusage=lambda _who: SimpleNamespace(ru_maxrss=0),
    ))
    reports = []
    for enabled in (False, True):
        args = [
            "benchmark", "--reps", "1", "--worker", json.dumps(case), "native_json", str(fixture),
            "--package-path", str(Path(licanius_api.__file__).resolve().parent.parent),
        ]
        if enabled:
            args.append("--large-string-cache")
        monkeypatch.setattr(sys, "argv", args)
        monkeypatch.setattr(sys, "stdin", StringIO("start\ncontinue\n"))
        bench.main()
        ready, measured, result = capsys.readouterr().out.splitlines()
        assert (ready, measured) == ("ready", "measured")
        report = json.loads(result)
        assert report["large_string_cache"] is enabled
        assert report["output_rows"] == 1
        reports.append(report)
    assert reports[1]["managed_bytes"] > reports[0]["managed_bytes"]

@pytest.mark.parametrize("workload,native", [("json_accept", "native_json"), ("python_accept", "native_rows")])
@pytest.mark.parametrize(
    "variant,failure", [("valid", []), ("early_invalid", [0]), ("middle_invalid", [2]), ("late_invalid", [3])]
)
def test_acceptance_compares_bool_on_the_same_inputs(tmp_path, workload, native, variant, failure):
    pytest.importorskip("msgspec")
    case = bench.Case(workload, 4, variant)
    fixture = tmp_path / "orders.json"
    bench.write_payload(fixture, case)
    rows = json.loads(fixture.read_bytes())
    assert [i for i, row in enumerate(rows) if row["products"][9]["quantity"] == 0] == failure
    for engine in (native, "msgspec_typed_dict"):
        call, to_row, *_ = bench.prepare(case, engine, fixture)
        assert call() is (not failure)
        assert bench.check_result(case, engine, call(), to_row, full=True) == {
            "accepted": not failure,
        }


def test_retained_output_checks_nested_type_and_key_order():
    case = bench.Case("json_output", 1)
    row = bench.order(0, "valid")
    engine = "msgspec_typed_dict"
    assert bench.check_result(case, engine, [row], dict, full=True) == {"output_rows": 1}

    product = row["products"][0]
    row["products"][0] = dict(reversed(tuple(product.items())))
    with pytest.raises(RuntimeError, match="ordered dictionary output"):
        bench.check_result(case, engine, [row], dict, full=True)

    row["products"][0] = {**product, "quantity": 1.0}
    with pytest.raises(RuntimeError, match="ordered dictionary output"):
        bench.check_result(case, engine, [row], dict, full=True)


def test_report_routes_deliver_exact_totals_and_capped_details(tmp_path):
    pytest.importorskip("msgspec")
    case, routes = next(
        (case, routes) for case, routes in bench.work_items("msgspec")
        if case.workload == "json_scan" and case.variant == "all_invalid"
    )
    case = case._replace(rows=bench.CAP + 1)
    fixture = tmp_path / "orders.json"
    bench.write_payload(fixture, case)
    assert routes == ("native_json", "decoded_rows", "msgspec_decoded_rows")
    expected = [(row, ("products", 9, "quantity"), "lower_bound") for row in range(bench.CAP)]
    for engine in routes:
        call, to_row, *_ = bench.prepare(case, engine, fixture)
        checked = bench.check_result(case, engine, call(), to_row, full=True)
        assert checked["findings"] == bench.CAP + 1
        assert checked["retained_findings"] == expected


@pytest.mark.parametrize("cap", [0, 1, 3])
def test_late_invalid_output_checks_report_and_discarded_rows(tmp_path, cap):
    case = bench.Case("json_output", 2, "late_invalid", max_errors=cap)
    fixture = tmp_path / "orders.json"
    bench.write_payload(fixture, case)
    call, to_row, *_ = bench.prepare(case, "native_json", fixture)
    report, output = call()
    checked = bench.check_result(case, "native_json", (report, output), to_row, full=True)
    assert checked["findings"] == 1
    assert checked["retained_findings"] == [(1, bench.ORDER_PATH, "lower_bound")][:cap]
    assert checked["output_rows"] is None
    with pytest.raises(RuntimeError, match="no partial output"):
        bench.check_result(case, "native_json", (report, []), to_row, full=True)
