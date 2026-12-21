"""Shared fixtures and the independent public records baseline."""

import csv
import io
from math import copysign
from typing import Annotated

import licanius as lc
from licanius_api._output import (
    DICT_BASE,
    DICT_FIELD,
    LIST_BASE,
    LIST_ITEM,
    scalar_cost,
)


class Order(lc.ValidationModel):
    order_id: Annotated[lc.UInt64, lc.Ge(1)]
    quantity: Annotated[lc.UInt8, lc.Range(1, 20)]
    price: Annotated[float, lc.Ge(0)]
    paid: bool
    memo: Annotated[str, lc.MaxLength(36)]
    comment: str | None


def encode(rows, *, newline="\r\n"):
    output = io.StringIO(newline="")
    csv.writer(output, lineterminator=newline).writerows(rows)
    return output.getvalue().encode()


def validate_dictreader(data, model, *, coerce, options):
    with io.TextIOWrapper(io.BytesIO(data), encoding="utf-8", newline="") as source:
        return lc.records.read(csv.DictReader(source)).validate(
            model, coerce=coerce, options=options
        )


def validate_dictreader_file(path, model, *, coerce, options):
    with path.open(encoding="utf-8", newline="") as source:
        return lc.records.read(csv.DictReader(source)).validate(
            model, coerce=coerce, options=options
        )


def normalize_dictreader_file(
    path,
    model,
    *,
    coerce,
    options,
    max_rows=None,
    max_output_bytes=lc.DEFAULT_MAX_OUTPUT_BYTES,
):
    with path.open(encoding="utf-8", newline="") as source:
        return lc.records.read(csv.DictReader(source), max_rows=max_rows).normalize(
            model, coerce=coerce, options=options, max_output_bytes=max_output_bytes
        )


def compare_normalized_rows(actual, expected):
    """Compare every field and return the baseline's logical output charge."""
    if expected is None:
        if actual is not None:
            raise AssertionError("invalid input returned partial output")
        return 0
    if type(actual) is not list or len(actual) != len(expected):
        raise AssertionError("normalized list length or type changed")
    if not expected:
        return LIST_BASE
    keys = tuple(expected[0])
    fixed = DICT_BASE + LIST_ITEM + sum(DICT_FIELD + len(key.encode()) for key in keys)
    used = LIST_BASE + fixed * len(expected)
    for index, (left, right) in enumerate(zip(actual, expected, strict=True)):
        if type(left) is not dict or tuple(left) != tuple(right) or left != right:
            raise AssertionError(f"normalized row {index} differs in order or value")
        for left_value, right_value in zip(left.values(), right.values(), strict=True):
            kind = type(right_value)
            if type(left_value) is not kind:
                raise AssertionError(f"normalized row {index} differs in scalar type")
            if (
                kind is float
                and left_value == 0
                and copysign(1.0, left_value) != copysign(1.0, right_value)
            ):
                raise AssertionError(f"normalized row {index} lost the sign of zero")
            used += scalar_cost(right_value)
    return used


def comparable_report(report):
    # Workspace is an observation about each adapter, not about the dataset.
    return (
        report.operation,
        report.stage,
        report.status,
        report.valid,
        report.rows_examined,
        report.error_count,
        report.truncated,
        report.unsupported,
        report.errors,
        tuple(issue.message for issue in report.errors),
        report.failure_summary,
        report.execution,
        report.workspace.limit_bytes,
    )


def write_fixture(path, name, count):
    def rows():
        # Deliberately use a different field order from the declaration.
        yield ("quantity", "order_id", "price", "paid", "memo", "comment")
        for index in range(1, count + 1):
            if name == "dense-invalid":
                yield ("256", index, "-0.01", "no", "shipment", "")
                continue
            quantity = (
                "oops"
                if (name == "quoted-sparse" and index % 1009 == 0)
                or (name == "late-invalid" and index == count)
                else index % 20 + 1
            )
            memo = (
                'priority, "west"\r\n東京'
                if name in ("quoted-sparse", "quoted-valid") and index % 7 == 0
                else "shipment"
            )
            yield (quantity, index, f"{index % 491}.{index % 100:02}", "true", memo, "")

    with path.open("w", encoding="utf-8", newline="") as output:
        csv.writer(output).writerows(rows())


def expected_count(name, rows):
    if name == "quoted-sparse":
        return rows // 1009
    if name == "dense-invalid":
        return 3 * rows
    if name == "late-invalid":
        return 1
    return 0
