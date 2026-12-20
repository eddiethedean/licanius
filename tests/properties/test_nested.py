import json
import pickle

import licanius as lc
from hypothesis import event, example, given
from hypothesis import strategies as st
from order_cases import ORDERS, TWO_FAILURES, caps
from order_models import RULES, Order
from order_oracle import order_oracle
from report_checks import check_paths, check_summary
from test_phase_07_oracle import RECORD_SPEC, Mixed, reference

SCHEMA = Order.compile(predicates=RULES)


@given(rows=ORDERS, data=st.data())
@example(rows=TWO_FAILURES, data=None)
@example(rows=[], data=None)
def test_nested_records_and_json(rows, data):
    expected = order_oracle(rows)
    for cap in caps(data, len(expected)) if data is not None else (0, 1, 2):
        if 0 < cap < len(expected) and expected[cap - 1][:1] == expected[cap][:1]:
            event("cap within one row")
        for reader, summarize in (
            (lc.records.read(iter(rows)), True),
            (lc.json.read(json.dumps(rows).encode()), False),
        ):
            report = reader.validate(
                SCHEMA,
                options=lc.ValidationOptions(max_errors=cap, summarize=summarize),
            )
            check_paths(report, expected, len(rows), cap, summarize=summarize)
            for issue in report.errors:
                assert issue.field_index == 0 and issue.field == "lines"
                assert issue.scope == ("item" if issue.rule_id else "field")
                assert not issue.path_truncated and issue.component is None
            if summarize:
                check_summary(report, ((0, code) for _, _, code, _ in expected))
            restored = pickle.loads(pickle.dumps(report))
            assert restored == report
            assert [e.message for e in restored.errors] == [
                e.message for e in report.errors
            ]


LEAF = st.none() | st.booleans() | st.integers(-2, 3) | st.text(max_size=4)
ITEM = LEAF | st.fixed_dictionaries({}, optional={"quantity": LEAF, "extra": LEAF})
MIXED = LEAF | st.fixed_dictionaries(
    {},
    optional={
        "items": LEAF | st.lists(ITEM, max_size=4),
        "other": ITEM,
        "extra": LEAF,
    },
)


@given(st.lists(MIXED, max_size=10), st.data())
def test_nested_invalid_shapes(rows, data):
    findings = [
        (i, path, code)
        for i, row in enumerate(rows)
        for code, path in reference(row, RECORD_SPEC)
    ]
    # Reader-first paths identify logical fields. Extra keys have only a source name.
    expected = [
        (i, path[:-1] if code == "extra_field" else path, code, None)
        for i, path, code in findings
    ]
    for cap in caps(data, len(expected)):
        for reader in (lc.records.read(iter(rows)), lc.json.read(json.dumps(rows).encode())):
            report = reader.validate(
                Mixed, options=lc.ValidationOptions(max_errors=cap)
            )
            check_paths(report, expected, len(rows), cap)
            for issue, (_, path, code) in zip(report.errors, findings):
                if code == "extra_field":
                    assert issue.source_name == path[-1]
