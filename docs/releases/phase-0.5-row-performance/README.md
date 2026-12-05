# Python row performance and managed workspace

The comparison uses published Licanius 0.4.0, merged 0.5.0 at `afd6690dff0b941297836fa80b0a8dcef10d176b`, and the PR wheel at `87591373696850cff759d7cbdac34b5b2a9a3c94`. The harness checked the published wheel against the release manifest and each installation against its wheel. Measurements used release-profile macOS ARM64 ABI3 wheels on an Apple M4 Pro with CPython 3.11.14. Each configuration used six fresh process pairs, three warmups and nine timed samples per process. Suites ran sequentially, and the fixture oracles verified timed calls outside timing.

The PR moves prepared fixed-width dispatch to schema compilation and uses the stable-ABI Unicode length accessor for exact Python keys. The installed wheels passed 828 integration tests with one skip on CPython 3.11 and 3.14. Eight stress tests passed. Rust formatting, workspace tests and Clippy passed.

## Results

| Workload | PR vs merged 0.5.0 | PR vs published 0.4.0 |
| --- | ---: | ---: |
| 100K strict Python rows | −7.47% | −0.52% |
| 100K mixed-validity Python rows, summary | −5.83% | −0.38% |
| 100K iterable Python rows | | +0.07% |
| 100K shuffled-runtime-key Python rows | | +0.13% |
| 100K Python rows, 16 fields, reused keys | −9.01% | |
| 100K Python rows, 16 fields, shuffled runtime keys | −13.86% | |

The PR preserved managed workspace category by category on all 19 shared fixtures and on the direct comparisons against merged 0.5.0. The direct Python row controls also matched every workspace estimate category. Each compiled row-rule slot measured 24 bytes on this host in both builds. Text, binary, pattern and membership controls were faster by paired median in the initial 0.5.0 comparison. In the repeat, normalized all-string output was 0.88% slower and report-only coercibility was 1.09% faster than merged 0.5.0. [Direct controls repeat](controls-repeat.json.gz)

The four-worker nullable Arrow fixture measured +10.60% against 0.4.0 in the full matrix. A three-wheel repeat measured +6.22% against 0.4.0 and +6.65% against merged 0.5.0. This PR changes the Python row code. The Arrow latency difference remains unexplained on this host. The run-end case was +3.38% against 0.4.0 and −0.73% against merged 0.5.0 in the repeat. [Inherited matrix](inherited.json.gz) · [Supplemental matrix](supplemental.json.gz) · [Direct 0.5.0 comparisons](controls.json.gz) · [Three-wheel Arrow repeat](arrow-repeat.json.gz)

## Follow-up experiments

Skipping valid-row diagnostic bookkeeping raised the median latency in all six summary configurations, by 0.23–2.34%. Those changes stayed in the experiment.

Using the Unicode length accessor on numeric strings lowered report-only coercion latency on the all-string fixture by 2.52% and 1.01% on the two seeds. Report-only coercion of canonical values was 0.88% and 1.03% slower. Normalized-output results stayed near the prepared build. The PR keeps the original coercion path.

## Reproduction

Check out the PR commit and use `maturin build --release --locked --offline --interpreter /path/to/python --out /path/to/wheels`, with a separate Cargo target directory for each build. Install wheels into separate package directories. Run the saved commands from the checkout root after substituting local paths. The patches for the bookkeeping and coercion experiments apply to the merged base commit above and include the prepared row changes.

[Commands](commands.json) · [Summary CSV](summary.csv) · [Row benchmark driver](run_comparison.py) · [Supplemental fixture driver](run_supplemental.py) · [Raw file checksums](SHA256SUMS)
