"""Independent report oracle for logical inputs built from repeating patterns."""

from collections import Counter

from licanius import FailureCount, ValidationIssue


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
                prefix.append(ValidationIssue(row_base + row, field_index, name, code))
            if len(prefix) == cap:
                break
        row_base += length

    ordered = sorted(counts, key=lambda key: (key[0] is None, key[0], key[2]))
    return tuple(prefix), tuple(FailureCount(*group, counts[group]) for group in ordered)


def assert_report(report, row_count, prefix, summary, estimate):
    assert report.rows_examined == row_count
    assert report.error_count == sum(group.count for group in summary)
    assert report.valid == (report.error_count == 0)
    assert report.truncated == (report.error_count > len(prefix))
    assert report.errors == prefix
    assert report.failure_summary == summary
    assert report.managed_bytes == estimate.required_bytes
    assert report.capacities == estimate.categories
    assert report.managed_bytes == sum(size for _, size in report.capacities)
