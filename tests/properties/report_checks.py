from collections import Counter


def check_data(report, rows, count, cap, *, operation="validate"):
    assert report.operation == operation and report.stage == "data"
    assert report.status == ("invalid" if count else "valid")
    assert report.rows_examined == rows
    assert report.error_count == count
    assert report.valid is (count == 0)
    assert report.truncated is (count > cap)
    assert len(report.errors) == min(count, cap)


def check_paths(report, expected, rows, cap, *, summarize=False, operation="validate"):
    check_data(report, rows, len(expected), cap, operation=operation)
    assert [(e.row, e.path, e.code, e.rule_id) for e in report.errors] == expected[:cap]
    if not summarize:
        assert report.failure_summary is None


def check_summary(report, keys):
    counts = Counter(keys)
    ordered = sorted(counts, key=lambda key: (key[0] is None, key[0], key[1]))
    assert [(g.field_index, g.code, g.count) for g in report.failure_summary] == [
        (*key, counts[key]) for key in ordered
    ]
