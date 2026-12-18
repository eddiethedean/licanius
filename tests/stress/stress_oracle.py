"""Independent report oracle for logical inputs built from repeating patterns.

Issues are compared as ``(row, field_index, field, code)`` tuples.
"""

from collections import Counter

from licanius import FailureCount


def periodic_failures(pattern, spans, cap):
    counts = Counter()
    prefix = []
    row_base = 0
    period = len(pattern)
    for offset, length in spans:
        repeats, remainder = divmod(length, period)
        for phase, failures in enumerate(pattern):
            occurrences = repeats + int((phase - offset) % period < remainder)
            if occurrences:
                for field_index, name, code in failures:
                    counts[field_index, name if field_index is not None else None, code] += occurrences

        # Each full period supplies at least one sample if the pattern has any failures.
        for row in range(min(length, (cap - len(prefix)) * period)):
            for field_index, name, code in pattern[(offset + row) % period]:
                if len(prefix) == cap:
                    break
                # Unbound findings such as extra keys carry their spelling only in the path.
                prefix.append((row_base + row, field_index, name if field_index is not None else None, code))
            if len(prefix) == cap:
                break
        row_base += length

    ordered = sorted(counts, key=lambda key: (key[0] is None, key[0], key[2]))
    return tuple(prefix), tuple(FailureCount(*group, counts[group]) for group in ordered)


def issue_key(issue):
    return (issue.row, issue.field_index, issue.field, issue.code)


def assert_report(report, row_count, prefix, summary, estimate):
    error_count = sum(group.count for group in summary)
    expected = {
        "rows_examined": row_count,
        "error_count": error_count,
        "valid": error_count == 0,
        "truncated": error_count > len(prefix),
        "errors": prefix,
        "failure_summary": summary,
        "managed_bytes": estimate.required_bytes,
        "categories": estimate.categories,
    }
    actual_values = {
        "rows_examined": report.rows_examined,
        "error_count": report.error_count,
        "valid": report.valid,
        "truncated": report.truncated,
        "errors": tuple(issue_key(issue) for issue in report.errors),
        "failure_summary": report.failure_summary,
        "managed_bytes": report.workspace.managed_bytes,
        "categories": report.workspace.categories,
    }
    for field, value in expected.items():
        actual = actual_values[field]
        if actual != value:
            raise AssertionError(f"{field}: expected {value!r}, got {actual!r}")
    capacity_bytes = sum(size for _, size in report.workspace.categories)
    if report.workspace.managed_bytes != capacity_bytes:
        raise AssertionError(
            f"managed_bytes: expected capacity sum {capacity_bytes}, got {report.workspace.managed_bytes}"
        )
