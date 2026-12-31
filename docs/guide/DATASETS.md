# Check ordered Arrow datasets

Use `SequenceStep` to detect a missing event, `Monotonic` to catch a timestamp moving backward, or `GroupCount` and `GroupSum` to reconcile a run of rows with the same key. Licanius reads the rows in the order your producer supplies them. It never sorts the input.

**One call defines one dataset.** Pass a table, record batch or finite stream to `lc.arrow.read` and call `validate`. For supported output layouts, strict `normalize` runs the same ordered checks and returns a PyArrow table on success. Empty batches preserve state. A new call starts with no preceding value and no active group.

## Reconcile account events

[Install the Arrow extra](INSTALL.md#arrow-tables-batches-and-streams) to run this example.

Account 7 spans two batches. Its sequence jumps from 11 to 13 and its charges total 11 cents against a limit of 10. Account 8 has only one event. The sequence is global across accounts. The counts and totals restart for each account.

The first block defines the check. The second creates a PyArrow stream and runs it.

<!-- typecheck -->
```python
import licanius as lc


class EventKey(lc.ValidationModel):
    account: int
    sequence: int


class Event(EventKey):
    cents: int


keys = (lc.FieldRef("account"),)
schema = Event.compile(dataset_rules=(
    lc.SequenceStep("next_event", lc.FieldRef("sequence")),
    lc.GroupCount("minimum_events", by=keys, lower=2),
    lc.GroupSum("spending_limit", lc.FieldRef("cents"), by=keys, upper=10),
))

def reconcile(source: lc.arrow.Reader) -> None:
    options = lc.ValidationOptions(max_errors=2, summarize=True)
    estimate = source.estimate_workspace(schema, options=options)
    if isinstance(estimate, lc.UnsupportedReason):
        raise ValueError(f"Cannot estimate workspace for {estimate.feature}")
    budget = estimate.required_bytes
    if budget is None:
        raise ValueError("The producer does not expose enough metadata to size the workspace")
    options = lc.ValidationOptions(max_workspace_bytes=budget, max_errors=2, summarize=True)
    report = source.validate(schema, options=options)
    assert report.error_count == 3 and report.truncated
    assert report.execution.effective_workers == 1 and report.workspace.managed_bytes == budget
    for issue in report.errors:
        print(issue.row, issue.field, issue.code, issue.rule_id)
    assert report.failure_summary is not None
    for bucket in report.failure_summary:
        print(bucket.code, bucket.count)
```

<!-- continue-example -->
```python
import pyarrow as pa

columns = ["account", "sequence", "cents"]
first = pa.record_batch([[7, 7], [10, 11], [4, 6]], names=columns)
second = pa.record_batch([[7, 8], [13, 14], [1, 5]], names=columns)
reader = pa.RecordBatchReader.from_batches(first.schema, [first, second])

reconcile(lc.arrow.read(reader, workers=4))
```

Expected output

```text
2 sequence sequence_step next_event
2 None group_sum_bounds spending_limit
sequence_step 1
group_count_bounds 1
group_sum_bounds 1
```

The first two findings both belong to global row 2. Seeing account 8 closes account 7, so the total is reported on account 7's last row. At end of input the count check fails on row 3. The two-detail cap hides that finding from `errors`, but the summary still counts it. To inspect all three details, build a fresh reader and increase the cap for both the estimate and the call.

`Event` [inherits](SCHEMAS.md#share-fields-with-inheritance) `account` and `sequence` from `EventKey`. The rules can reference those fields alongside `cents`. Only the schema returned by `Event.compile(dataset_rules=...)` runs these checks. You can still use `Event.compile()` for Python or JSON records.

## Choose a rule

| Rule | Supported operands | Check |
|---|---|---|
| `Monotonic` | Integers, finite Float16, Float32 and Float64, dates, times, timestamps, durations and decimals | Nondecreasing order. Set `strict=True` to reject ties. Signed zeros compare equal. |
| `SequenceStep` | Signed and unsigned fixed-width integers | The exact difference between adjacent values equals `step`, which defaults to 1. Zero and negative steps are valid. Integer wraparound fails a +1 check. |
| `GroupCount` | One to eight distinct nonnullable keys | Count every row in a verified group, including rows with unrelated findings. |
| `GroupSum` | Integers or Decimal32/64/128/256 | Compare the exact final sum. Negative terms can cancel earlier excesses. |

Use an exact tuple of up to 128 dataset declarations. Each `FieldRef` names one top-level, unencoded scalar by its Python field name. For `account: Annotated[lc.UInt64, lc.Alias("account.id")]`, write `lc.FieldRef("account")`; the reader still matches the `account.id` column. Nested and encoded siblings retain their usual validation. Other supported [predicates](PREDICATES.md) can run alongside dataset rules. Give each rule a unique ID across all scopes.

Both group rules require an inclusive `lower`, `upper`, or both. Set both to the same value for equality. For decimal sums use integer coefficients at the field's scale. On a scale-2 column, `upper=lc.Coefficient(1250)` means 12.50. A group's bound can exceed the precision of one cell.

### Check Float16 values in order

`Monotonic` compares finite Float16 values across batches. The label in this example uses a UTF-8 view, so the scan's workspace depends on the backing buffers even though the rule only compares scores.

```python
import licanius as lc
import pyarrow as pa


class Sample(lc.arrow.Model):
    score: lc.arrow.Float16
    label: lc.arrow.Utf8View


schema = Sample.compile(dataset_rules=(lc.Monotonic("ordered", lc.FieldRef("score")),))
table = pa.table({
    "score": pa.array([1.0, 0.5], type=pa.float16()),
    "label": pa.array(["first", "second"], type=pa.string_view()),
})
reader = lc.arrow.read(table)
estimate = reader.estimate_workspace(schema)
assert estimate.estimate == "unknown"
assert estimate.required_bytes is None and estimate.categories == ()
report = reader.validate(schema)
assert [(issue.row, issue.code) for issue in report.errors] == [(1, "not_monotonic")]
```

Use `validate` for schemas containing Null, Float16, fixed-size binary, binary or UTF-8 views, [0.18 collections and unions](ARROW.md#collections-and-unions) or [0.19 storage compositions](ARROW.md#composed-storage). Even with correctly ordered values, `normalize` returns an unsupported report and no table for these layouts. For a binary or UTF-8 view scan, set a workspace budget or keep the default and check `report.workspace.managed_bytes` after validation. [Workspace options](RESOURCES.md#workspace-options)

## When groups close

For `by`, use an ordered tuple of one to eight distinct nonnullable fields. Keys support the same types as `Monotonic` except floats. Keys compare lexicographically in the declared tuple order. Equal keys extend the active group. A larger key closes it and opens the next. Clean end of input closes the last group. An empty input has no groups.

For example, with keys `[1, 1, 2, 1, 3]` and a minimum count of three, key 1 fails the count check on row 1. The decrease on row 3 produces `group_key_order` for every rule using that tuple. Licanius discards the open group for key 2 and stops checking that tuple, including on row 4. The earlier count finding stands. An unavailable key component also disables that tuple, with only its ordinary representation finding. Checks on other key tuples and adjacent rows continue.

## Nulls and invalid values

- For **adjacent checks**, a null or unavailable value clears the predecessor. The next eligible value starts a new sequence. After an order or step violation the current value becomes the next predecessor.
- For **group sums**, a nullable null contributes zero by default. With `on_null="fail"`, each nullable null produces `dataset_null` and suppresses that sum's bounds check for the group. This policy also flags nullable nulls in adjacent checks.
- **Unavailable values** keep their ordinary findings. Examples include a required null, nonfinite float, invalid clock tick or out-of-precision decimal. An unavailable sum operand invalidates that total for the group. A representable value that fails an ordinary constraint still participates in comparisons and sums.

## Read the report

Within a row, predicates and ordinary validation keep their existing order. Next come the dataset findings for that row, then any group closures. Both sets of dataset findings follow declaration order. Dataset issues have `path=()` and a `rule_id`. `not_monotonic`, `sequence_step` and `dataset_null` identify the field. Key-order and group-bounds issues have `field_index=field=None`. Summaries combine matching field indices and codes across rules. [Diagnostic codes](../API.md#diagnostic-codes)

## Integrate with a pipeline

Use strict CPU Arrow input. For a schema with dataset rules, Python records, columns, CSV, JSON and Arrow text conversion return a report with `status="unsupported"` before reading the source. For those unsupported requests, normalization returns `(report, None)`. Call `report.raise_for_errors()` to raise `UnsupportedOperationError` for this result. For explicit conversion, first use a separate schema without dataset rules, then validate the successful typed output. A successful `check_schema` only establishes metadata compatibility.

Ordered scans use one effective worker on nonempty input and zero on empty input. Use the reader's `estimate_workspace` with the validation options. The active state and capped details stay bounded as the number of groups grows. A batch limit or producer failure raises an exception and returns no partial report. [Memory and limits](RESOURCES.md) · [Arrow ownership](ARROW.md#input-and-ownership) · [API reference](../API.md#ordered-dataset-rules)
