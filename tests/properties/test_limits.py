import json
from dataclasses import replace
from unittest.mock import patch

import licanius as lc
import pytest
from hypothesis import event, example, given
from hypothesis import strategies as st
from licanius_api import _routes
from licanius.json import JsonFormat
from report_checks import check_paths


class Row(lc.ValidationModel):
    x: lc.Field = lc.Int64().where(lc.Ge(0))


ORDERED = Row.compile(
    dataset_rules=(lc.SequenceStep("step", lc.FieldRef("x"), step=1),)
)


class EmbeddedRow(lc.ValidationModel):
    items: list[Row]


@given(
    values=st.lists(st.integers(0, 10), max_size=5),
    tail=st.sampled_from(("exhaustion", "excess", "producer_error")),
    coerce=st.booleans(),
)
def test_embedded_decoder_only_sees_rows_inside_limit(values, tail, coerce):
    admitted = [json.dumps([{"x": value}]) for value in values]
    limit = len(admitted)

    def source(pulls):
        for value in admitted:
            pulls.append(value)
            yield {"items": value}
        pulls.append(tail)
        if tail == "producer_error":
            raise OSError("probe")
        if tail == "excess":
            yield {"items": "[]"}
            pytest.fail("pulled a second excess item")

    for operation in ("validate", "normalize"):
        pulls = []
        reader = lc.records.read(
            source(pulls), formats={"items": JsonFormat()}, max_rows=limit
        )
        method = getattr(reader, operation)
        provider = _routes._providers._provider_module("records")
        with patch.object(provider, "decode_embedded_json", wraps=provider.decode_embedded_json) as decode:
            if tail == "excess":
                with pytest.raises(lc.LimitExceededError) as caught:
                    method(EmbeddedRow, coerce=coerce)
                assert (caught.value.limit_name, caught.value.limit) == (
                    "max_rows",
                    limit,
                )
            elif tail == "producer_error":
                with pytest.raises(lc.ProducerError):
                    method(EmbeddedRow, coerce=coerce)
            else:
                result = method(EmbeddedRow, coerce=coerce)
                if operation == "normalize":
                    report, output = result
                    assert output == [{"items": [{"x": value}]} for value in values]
                else:
                    report = result
                assert report.valid and report.rows_examined == limit
            assert [call.args[0] for call in decode.call_args_list] == [value.encode() for value in admitted]
            assert len({id(call.args[2]) for call in decode.call_args_list}) <= 1
        assert pulls == [*admitted, tail]
        assert reader.exhausted


@given(rows=st.integers(0, 10), limit=st.integers(0, 10), probe_error=st.booleans())
@example(rows=3, limit=1, probe_error=True)
@example(rows=2, limit=2, probe_error=False)
def test_one_pass_probe(rows, limit, probe_error):
    pulled = []

    def producer():
        for i in range(rows):
            pulled.append(i)
            if probe_error and i == limit:
                raise OSError("probe")
            yield {"x": -1}

    reader = lc.records.read(producer(), max_rows=limit)
    options = lc.ValidationOptions(max_errors=0)
    if rows > limit:
        if probe_error:
            event("failing terminal probe")
        with pytest.raises(lc.ProducerError if probe_error else lc.LimitExceededError):
            reader.validate(Row, options=options)
    else:
        check_paths(
            reader.validate(Row, options=options),
            [(i, ("x",), "lower_bound", None) for i in range(rows)],
            rows,
            0,
        )
    assert pulled == list(range(min(rows, limit + 1)))
    assert reader.exhausted


@given(
    rows=st.integers(0, 9),
    cap=st.integers(0, 5),
    normalize=st.booleans(),
    explicit=st.booleans(),
)
def test_support_and_workspace_preflight_preserve_pass(rows, cap, normalize, explicit):
    pulled = []

    def producer():
        for i in range(rows):
            pulled.append(i)
            yield {"x": i}

    reader = lc.records.read(producer())
    if explicit:
        reader.open()
    try:
        operation = "normalize" if normalize else "validate"
        method = getattr(reader, operation)
        options = lc.ValidationOptions(max_errors=cap)
        support = reader.check_support(ORDERED, operation=operation, options=options)
        estimate = reader.estimate_workspace(
            ORDERED, operation=operation, options=options
        )
        assert not support.supported and support.reason == estimate
        result = method(ORDERED, options=options)
        report = result[0] if normalize else result
        assert report.status == "unsupported" and report.stage is None
        assert (
            report.rows_examined == 0
            and report.error_count is None
            and report.errors == ()
        )
        assert report.unsupported == support.reason
        if normalize:
            assert result[1] is None
        required = reader.estimate_workspace(
            Row, operation=operation, options=options
        ).required_bytes
        with pytest.raises(lc.MemoryBudgetError):
            method(Row, options=replace(options, max_workspace_bytes=required - 1))
        assert pulled == [] and not reader.exhausted
        result = method(Row, options=replace(options, max_workspace_bytes=required))
        report = result[0] if normalize else result
        assert report.valid and report.rows_examined == rows
        assert report.workspace.managed_bytes == required
        assert pulled == list(range(rows)) and reader.exhausted
    finally:
        reader.close()


@given(st.lists(st.integers(-1, 2), max_size=8), st.booleans())
def test_json_unsupported_policy(values, summarize):
    payload = json.dumps([{"x": value} for value in values]).encode()
    reader = lc.json.read(payload)
    model = Row if summarize else ORDERED
    options = lc.ValidationOptions(summarize=summarize)
    support = reader.check_support(model, options=options)
    assert not support.supported
    assert reader.estimate_workspace(model, options=options) == support.reason
    assert reader.validate(model, options=options).status == "unsupported"
    assert not reader.exhausted


@given(limit=st.integers(0, 4))
def test_output_ceiling_stops_stream_before_next_pull(limit):
    pulls = []

    def source():
        for i in range(limit + 2):
            pulls.append(i)
            yield {"x": i}

    # 64-byte outer list, plus 8-byte slot and 145-byte row per occurrence.
    with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
        lc.records.read(source()).normalize(Row, max_output_bytes=64 + 153 * limit)
    assert pulls == list(range(limit + 1))
