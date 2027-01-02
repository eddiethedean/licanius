# One-pass CSV validation and normalization prototype

**Historical experiment.** Use the [native CSV guide](../../docs/guide/CSV_RECORDS.md) for 0.21.0 and the [current scale checks](../README.md#phase-021-csv) for reproducible accepted-byte comparisons. The timings below describe only this prototype.

The prototype reads a UTF-8 CSV document and runs Licanius's compiled scalar checks in the same Rust scan. It borrows ordinary field text from the input, decodes doubled quotes into reusable scratch, and returns a standard `ValidationReport`. Validation builds no Python row dictionaries or per-cell Python strings. Normalization builds the final typed rows directly. This is an isolated research wheel for the [CSV reader proposal](../../docs/phases/csv-reader.md).

```python
from typing import Annotated

import licanius as lc
from licanius_csv_prototype import CsvValidator


class Order(lc.ValidationModel):
    order_id: Annotated[lc.UInt64, lc.Ge(1)]
    quantity: Annotated[lc.UInt8, lc.Range(1, 20)]


validator = CsvValidator(Order, coerce=True)
report = validator.validate(b"order_id,quantity\r\n1,2\r\n2,0\r\n")
assert report.error_count == 1
assert [(issue.row, issue.field, issue.code.value) for issue in report.errors] == [
    (1, "quantity", "lower_bound")
]
```

To stream from disk, pass a path to the same validator.

```python
report = validator.validate_file("orders.csv")
report, rows = validator.normalize_file("orders.csv")
```

The prototype accepts file paths or exact in-memory bytes and flat models with UTF-8 strings, booleans, fixed-width integers, and floats. It shares the existing scalar rules, text conversion grammar, diagnostic translation, and report construction. Numeric and boolean conversions still require `coerce=True`. This experiment uses a fixed comma delimiter and Excel-style double quotes. The header must name every declared field once, in any order. It supports UTF-8, doubled quotes, embedded newlines in quoted fields, and LF, CRLF, and CR. Empty data lines are skipped. Short records supply `None` for trailing fields, long records produce one `invalid_key` finding, and present empty cells remain strings, matching `csv.DictReader`.

File scans open the path in Rust, read at most `chunk_bytes` per call, and keep a reusable input window of at most `max_record_bytes + chunk_bytes`. Both limits default to 65,536 bytes. The logical record limit includes its terminator. The window retains the bytes needed for a whole logical record even when a read ends inside a UTF-8 character, a doubled quote, or a CRLF pair. The file closes when the scan completes or raises. Each scan also reserves a quote-decoding buffer, a schema-width field table, and bounded diagnostic scratch. Managed workspace excludes the OS file cache, caller-owned input bytes on the in-memory route, and returned Python report objects.

Unsupported models and malformed or oversized input fail explicitly. The prototype rejects malformed quoting such as an unterminated quote or text after a closing quote, which Python's default CSV dialect may accept.

`normalize_file` returns a fresh list of dictionaries in model field order when validation succeeds. It validates a row before charging and allocating its output. Text in the result owns its contents independently of the file buffer. The first finding discards any previously built rows. The scan continues to collect the report and returns `(report, None)` on invalid input. File input and staging stay bounded. Returned rows grow with valid input within the same logical output accounting used by Licanius records. The defaults are 1,000,000 rows and 256 MiB of accounted output. Set `max_rows` and `max_output_bytes` on `normalize_file` to adjust these separate ceilings.

## Load valid rows into pandas

```python
import pandas as pd

with validator.open_valid_csv("orders.csv") as accepted:
    frame = pd.read_csv(accepted)
    skipped = accepted.rows_skipped
    source_report = accepted.report
```

`open_valid_csv` returns a forward-only binary file-like stream. It forwards the original header and accepted records in source order, preserving quoting and embedded line breaks. Invalid data rows are skipped. A malformed document or unusable header raises an exception. Coercion settings affect whether a row is accepted. pandas applies its usual dtype and missing-value inference to the original CSV text.

The report describes the original input, so it includes findings for the skipped rows. `rows_skipped` counts rejected records, including those with multiple findings. Both properties are available once the filter reaches EOF. Closing an unread or partially read stream releases the file without finishing the scan. The filter uses bounded CSV workspace and a reusable output buffer. Use pandas' `chunksize=` when you want to process the accepted rows in bounded batches. Full and chunked reads were verified with pandas 2.3.3 using its default engine. [pandas `read_csv` file-like interface](https://pandas.pydata.org/docs/reference/api/pandas.read_csv.html)

## pandas filtering benchmark

The streaming path feeds the original accepted CSV records to the pandas C parser. Both pandas-first alternatives load the entire CSV before applying a Boolean row mask derived from Licanius findings. One validates the DataFrame's Arrow-backed columns directly through `lc.arrow`. The other converts 8,192-row slices to Python records for `lc.records`. Both validate in bounded batches and retain enough findings to identify every rejected row. Samples are checked for truncation before building the mask.

All paths use the same explicit Arrow-backed UTF-8 dtype and skip pandas' NA inference so rejected tokens cannot change the output dtype. An independent CSV writer creates the expected accepted rows from the fixture's ordinal rejection rule. Before timing, each path's finished DataFrame is checked exactly against this reference, including values, dtypes, index and row and column order. The inputs contain six fields, quoted multiline Unicode text, and either about 0.1% or 50% rejected rows. Each rejected row has one invalid numeric token.

Timing includes the CSV read, Licanius validation, and construction of the returned DataFrame, with warm filesystem cache and prepared plans. Each path uses three fresh processes with one warmup and three timed calls per process. The memory run uses three separate first-call processes per path. It records pre-call RSS, samples RSS externally at approximately 1 ms, and records the kernel process high-water mark while keeping the output live. Reported peak RSS is the median kernel high-water mark. It includes library imports, the returned DataFrame and temporary allocations. DataFrame storage and Licanius managed workspace are recorded separately in the raw evidence. [Raw pandas comparison](macos-arm64-cpython311-pandas-filter.json)

Results on an Apple M4 Pro with macOS 26.7.3, CPython 3.11.14, pandas 2.3.3 and PyArrow 23.0.1. Each cell shows median runtime and peak process RSS.

| Input rows | Rejected rows | Stream into pandas | Whole file + Licanius Arrow | Whole file + Licanius records |
|---:|---:|---:|---:|---:|
| 100,000 | 99 | 54.32 ms / 134.5 MiB | 54.35 ms / 143.0 MiB | 163.24 ms / 146.8 MiB |
| 1,000,000 | 991 | 530.36 ms / 211.9 MiB | 530.03 ms / 290.1 MiB | 1,620.34 ms / 290.6 MiB |
| 100,000 | 50,000 | 36.06 ms / 118.7 MiB | 66.11 ms / 140.9 MiB | 188.39 ms / 146.4 MiB |
| 1,000,000 | 500,000 | 343.01 ms / 174.5 MiB | 679.85 ms / 250.9 MiB | 1,837.40 ms / 242.0 MiB |

All twelve path and workload combinations matched the reference DataFrames exactly. Median pre-call RSS was about 99 MiB for each path. Streaming used 27–30% less peak RSS than the whole-file Arrow path on the million-row inputs. Runtime was effectively tied at 991 rejections and streaming was 1.98× faster when it rejected half the file. The records baseline includes bounded conversion from the loaded DataFrame to Python rows. Both whole-file baselines request complete issues per validation batch to derive the mask. The filter emits accepted records directly and retains only its capped diagnostic sample.

## Validation measurements

Both paths open the same on-disk UTF-8 file and end with a complete validation report. The baseline opens the file as UTF-8 text with `newline=""` and streams `csv.DictReader` rows into the installed `lc.records.read(...).validate(...)`. Both paths enable `coerce=True`. The harness checks every report's outcome, exact counts, ordered issues, paths, messages, failure summary and execution statistics. Workspace is recorded for each path because it measures the implementation. Cases include clean input, sparse invalid tokens mixed with multiline quoted UTF-8, and three findings per row. Each timed report uses a cap of 100 and exact summaries.

The measurements include opening and reading the file on one host with a warm filesystem cache and warmed model plans. Fixture creation streams rows to disk outside the timer. Each case uses three fresh processes, two warmups per path and five timed calls per path, alternating their order. Process RSS was outside the measurement. [Earlier in-memory run](macos-arm64-cpython311.json)

### Results on Apple M4 Pro, macOS 26.7.3, CPython 3.11.14

The table shows medians of process medians. Every timed call returned the expected report. [Raw timing samples, workspace breakdowns and wheel hashes](macos-arm64-cpython311-file.json)

| Workload | Rows | Findings | DictReader + Licanius | Fused CSV | Speedup |
|---|---:|---:|---:|---:|---:|
| Plain valid | 100,000 | 0 | 81.62 ms | 11.75 ms | 6.95× |
| Plain valid | 1,000,000 | 0 | 818.28 ms | 119.35 ms | 6.86× |
| Quoted, sparse errors | 100,000 | 99 | 90.19 ms | 12.83 ms | 7.03× |
| Quoted, sparse errors | 1,000,000 | 991 | 912.93 ms | 128.38 ms | 7.11× |
| Dense errors | 100,000 | 300,000 | 81.05 ms | 11.05 ms | 7.33× |
| Dense errors | 1,000,000 | 3,000,000 | 816.96 ms | 112.97 ms | 7.23× |

At both row counts, the fused path reserved 202,056 managed bytes, including a 131,072-byte file window and a 65,536-byte quote-decoding buffer. A separate 5-million-row check on a 165,518,701-byte file matched the baseline report with the same reservation. The records adapter reserved 34,742 managed bytes, excluding the Python CSV producer's allocations. Both figures exclude the OS file cache and the returned report. All 12 differential tests passed against installed wheels on CPython 3.11.14 and 3.14.10.

## Normalization measurements

The baseline opens the same file as UTF-8 text and calls `lc.records.read(csv.DictReader(source)).normalize(..., coerce=True)`. The prototype calls `normalize_file` with both paths using a 1 GiB logical output ceiling so the six-field million-row output fits. The harness compares every returned field, its exact Python type, dictionary key order, and the sign of floating-point zero before timing. Each timed call checks the complete report and samples the first, middle, and last output rows. The late-failure case makes a numeric token invalid on the final row, after both paths have built the preceding output, and checks that both return `None` for the rows.

The runs use the same warm-cache, three-process alternating protocol as validation. The normalization timer includes construction of the full output on valid files and its disposal on the late-failure case. Each workload also records its logical output size separately from parser and diagnostic workspace. [Raw normalization results](macos-arm64-cpython311-normalize.json)

| Workload | Rows | DictReader + Licanius | Fused CSV | Speedup |
|---|---:|---:|---:|---:|
| Plain valid | 100,000 | 199.04 ms | 25.48 ms | 7.81× |
| Plain valid | 1,000,000 | 2,038.80 ms | 258.63 ms | 7.88× |
| Quoted valid | 100,000 | 211.53 ms | 28.19 ms | 7.50× |
| Quoted valid | 1,000,000 | 2,104.26 ms | 276.98 ms | 7.60× |
| Final-row error | 100,000 | 207.96 ms | 30.35 ms | 6.85× |
| Final-row error | 1,000,000 | 2,079.85 ms | 305.94 ms | 6.80× |

Managed workspace was 202,240 bytes for the fused path and 35,030 bytes for the records adapter across all six cases. The million-row successful outputs had logical charges of 660,000,064 bytes for plain rows and 662,285,776 bytes for quoted rows. The late-failure report had one finding and neither path returned rows. All 18 differential tests passed against installed wheels on CPython 3.11.14 and 3.14.10.

## Reproduce

Start from the repository root with CPython 3.11, the pinned Rust toolchain, and the dependencies in `requirements-build.txt`. Use the historical checkout below for both recipes. It contains the CSV prototype, lockfile and matching 0.13.0 adapter build used for the pandas comparison.

```bash
trial_dir=$(mktemp -d)
git worktree add --detach "$trial_dir/source" 315a373d5a331b0734da23ea0ec2c4c13fc31f90
cd "$trial_dir/source"
python3.11 scripts/build_adapter_wheels.py --out "$trial_dir/wheels"
python3.11 -m pip download --only-binary=:all: --no-deps \
  --dest "$trial_dir/wheels" typing_extensions==4.15.0
python3.11 -m venv "$trial_dir/venv"
CARGO_TARGET_DIR="$trial_dir/target" maturin build --release --locked \
  --manifest-path benchmarks/csv_validation/Cargo.toml \
  --interpreter "$trial_dir/venv/bin/python" --out "$trial_dir/wheels"
"$trial_dir/venv/bin/python" -m pip install --no-index --find-links "$trial_dir/wheels" \
  "licanius-csv-prototype==0.0.0"
"$trial_dir/venv/bin/python" -m unittest discover -s benchmarks/csv_validation -v
"$trial_dir/venv/bin/python" benchmarks/csv_validation/benchmark.py \
  --wheel-dir "$trial_dir/wheels" --out "$trial_dir/file-results.json"
"$trial_dir/venv/bin/python" benchmarks/csv_validation/benchmark.py --operation normalize \
  --wheel-dir "$trial_dir/wheels" --out "$trial_dir/normalize-results.json"
```

The pandas comparison also uses the local Arrow adapter wheel and the pinned pandas, PyArrow, NumPy and psutil versions from the measured environment.

```bash
"$trial_dir/venv/bin/python" -m pip install --no-index --find-links "$trial_dir/wheels" licanius-arrow==0.13.0
"$trial_dir/venv/bin/python" -m pip install pandas==2.3.3 pyarrow==23.0.1 numpy==2.4.3 psutil==7.2.2
"$trial_dir/venv/bin/python" benchmarks/csv_validation/benchmark_pandas_filter.py \
  --wheel-dir "$trial_dir/wheels" --out "$trial_dir/pandas-filter-results.json"
```
