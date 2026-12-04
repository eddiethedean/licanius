# Python text scalar validation evidence

The wheels were built on an Apple M4 Pro with Rust 1.96.0, maturin 1.14.1 and CPython 3.11.14. Each 0.5 build used the same lockfile and its own Cargo target directory. The inherited runner checked the published 0.4.0 wheel against the repository release manifest. Both runners compared each installed package against its wheel and verified validation reports outside the timed interval. Six process rounds used three warmups and nine samples per process.

| Build | Source commit |
| --- | --- |
| Main | `bce3e37a2bcab5c4ae9fc2d627f029ea475b8e2b` |
| Main with scalar | `ecf9d1522afde4b3f4f3e84a7aa7243d967acf1b` |
| Earlier 0.5 candidate | `89cf2f6e4b53d05145c9ff27b979b78193bd6c77` |
| Arrow and row optimization branch | `c793246673d785b6b90cf2d3e1a7e064734747fe` |
| Arrow and row optimization branch with scalar | `0adc5c0a48d7e2179d6561342a1d03fc417c874d` |

The main builds are in the ancestry of PR #62. The earlier candidate and both optimization builds are in the ancestry of this evidence commit. Both scalar wheels contain the same Python text scan change. The inherited JSON files record the runner checkout in `source_commit`. The candidate wheel sources are given above and in the filenames and commands.

To reproduce, check out each source commit and run `maturin build --release --locked --offline --interpreter /path/to/python3.11 --out /path/to/wheels` with a different `CARGO_TARGET_DIR` for each build. Install each wheel in its own package directory with `python -m pip install --no-deps --target /path/to/site /path/to/wheel.whl`. Run the commands from the PR code checkout after substituting the local wheel and package paths. The inherited runner uses PyArrow 23.0.1, NumPy 2.4.3 and psutil 7.2.2.

The compressed JSON retains every process record and its raw measurements. The short-text fixture has 250,000 rows with four fields per row. Changes below are medians of within-round latency ratios, expressed as percentages. Negative percentages indicate lower latency. [Benchmark commands](commands.json) · [File checksums](SHA256SUMS)

## Short-text fixtures

| Plain ASCII fixture | Standalone scalar vs main | Optimization branch vs earlier candidate | Optimization branch with scalar vs earlier candidate |
| --- | ---: | ---: | ---: |
| Four characters, repeated | −4.47% | +3.42% | −1.00% |
| Four characters, distinct | −4.77% | +1.06% | −3.18% |
| Eight characters, repeated | −7.04% | +5.55% | −2.18% |
| 32 characters, repeated | −10.67% | +8.67% | −3.53% |

Scalar was faster than the baseline in every round on the four primary fixtures, both on main and on the optimization branch. Workspace estimates and reported managed capacities matched for every fixture within each comparison. [Standalone data](standalone.json.gz) · [Optimization branch data](combined.json.gz)

On main, the empty-string control went from +1.05% to −0.18% in the second run. The binary control measured +0.31% and +0.27%. The second run favored different builds depending on which ran first, leaving the binary result inconclusive. [Standalone control repeat](standalone-controls-rerun.json.gz) · [Optimization branch control repeat](combined-controls-rerun.json.gz)

## Shared workloads against published 0.4.0

On strict numeric rows, standalone scalar measured +8.46% in the matrix and +8.13% on repeat. Unpatched main measured +7.58% in the repeat, with higher latency in all six pairs. The optimization branch with scalar measured −1.07% in the matrix and −1.90% on repeat, with lower latency in all six pairs in both runs.

The optimization branch with scalar was faster in seven of the ten inherited cases in the matrix. Its 5M-row Arrow scan measured +8.32% in the matrix and +1.18% on repeat, with both directions observed in each run. The run-end Arrow workload also had mixed pair results and changed direction between runs on that branch. [Standalone matrix](inherited-main-scalar.json.gz) · [Optimization branch matrix](inherited-combined-scalar.json.gz) · [Unpatched main repeat](inherited-repeat-main-base.json.gz) · [Standalone repeat](inherited-repeat-main-scalar.json.gz) · [Optimization branch repeat](inherited-repeat-combined-scalar.json.gz)
