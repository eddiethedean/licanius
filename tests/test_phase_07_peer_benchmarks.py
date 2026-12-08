import json

import pytest

from benchmarks import run_phase_07 as bench


@pytest.mark.parametrize("workload,native", [("json_accept", "native_json"), ("python_accept", "native_rows")])
@pytest.mark.parametrize("variant,failure", [("valid", []), ("early_invalid", [0]), ("late_invalid", [3])])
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
