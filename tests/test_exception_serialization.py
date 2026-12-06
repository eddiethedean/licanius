import pickle
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context

import pytest

from licanius import (
    JsonDocumentError,
    LimitExceededError,
    MemoryBudgetError,
    SchemaIssue,
    SchemaMismatchError,
    SchemaReport,
    UInt64,
    ValidationError,
    ValidationIssue,
    ValidationModel,
    ValidationReport,
)


class Event(ValidationModel):
    id: UInt64


def validate_invalid_event():
    Event.compile().validate_row({"id": -1}).raise_for_errors()


@pytest.mark.parametrize("customize_message", [False, True], ids=["default", "customized"])
@pytest.mark.parametrize(
    ("error_type", "constructor_args"),
    [
        (JsonDocumentError, ("duplicate_key", 8)),
        (LimitExceededError, ("max_rows", 20)),
        (MemoryBudgetError, (100, 10)),
        (MemoryBudgetError, (None, 10)),
        (
            SchemaMismatchError,
            (SchemaReport(1, (SchemaIssue("missing_field", "id"),), False, False, 0, ()),),
        ),
        (
            SchemaMismatchError,
            (SchemaReport(
                1, (SchemaIssue("physical_type", "salary", 0, 0, "Float64", "Float32", "float"),),
                False, False, 0, (),
            ),),
        ),
        (
            ValidationError,
            (ValidationReport(
                1, 1, (ValidationIssue(0, 0, "id", "out_of_range"),), False, False, 0, ()
            ),),
        ),
    ],
)
def test_structured_exception_pickle_round_trip(error_type, constructor_args, customize_message):
    error = error_type(*constructor_args)
    if customize_message:
        error.args = (f"while importing events: {error}",)
    error.context = "caller-owned state"
    error.add_note("input batch 3")
    restored = pickle.loads(pickle.dumps(error))
    assert type(restored) is type(error)
    assert restored.args == error.args
    assert str(restored) == str(error)
    assert vars(restored) == vars(error)


def test_validation_error_keeps_process_pool_usable():
    with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as pool:
        with pytest.raises(ValidationError) as error:
            pool.submit(validate_invalid_event).result(timeout=30)
        assert error.value.report.errors == (ValidationIssue(0, 0, "id", "out_of_range"),)
        assert pool.submit(int, "123").result(timeout=30) == 123


def test_restore_schema_issue_state_from_before_annotation_alias():
    state = ["physical_type", "salary", 0, 0, "Float64", "Float32"]
    issue = SchemaIssue.__new__(SchemaIssue)
    issue.__setstate__(state)
    assert issue == SchemaIssue(*state)
    assert issue.annotation_alias is None
