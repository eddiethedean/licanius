# Licanius 0.15.0 LinkedIn graphic

[LinkedIn post](linkedin-post.txt) · [Full-size PNG](licanius-0.15.0-linkedin.png) · [Alt text](alt-text.txt) · [Editable HTML](graphic.html)

![Preview of the 0.15.0 post showing the shared Rust engine, Node.js example and JSON validation timings](preview-390.png)

Upload the 1080 × 1350 PNG with the post and alt text. The 390 px preview is the same image resized for inspection. The navy treatment, sword mark and typography follow the 0.13.0 post.

## Edit or reproduce

Open graphic.html in a browser or editor. It contains the page, CSS, inline SVG, mark and embedded fonts. For a rebuild, edit template.html, the excerpt in demo.mjs and the files under assets. Rebuilding replaces graphic.html. Use Node.js 26.7.0 and npm.

```sh
npm ci --ignore-scripts
npx playwright install chromium
node gen-spec.mjs
node compose.mjs
npm run --silent check
npm run --silent render
```

The release data, chart specification and gen-chart SVG are included. To regenerate that SVG, run the following between gen-spec.mjs and compose.mjs.

```sh
git clone https://github.com/gen-chart/gen-chart.git .gen-chart
git -C .gen-chart checkout --detach cd0c30d3ab04862844ea9ac5009eda01c3fa6e58
node .gen-chart/gen-chart/bin/gen-chart.mjs deliver cartesian data/chart.json data/chart.svg --quality showcase --json
```

The composition transposes gen-chart’s four zero-based rectangles, applies a common linear scale, recolors them and adds direct labels in milliseconds. The script checks proportional lengths to 0.1 px. The [EpicInfographics scripts](https://github.com/OrRon/EpicInfographics/tree/bf97e589df21302aacb24d9c7631393e81b9a015/skills/epic-infographics/scripts) match upstream byte for byte. The full Chromium page and fixed-size capture matched byte for byte. The author inspected the PNG at original size and 390 px wide. Check logs are in qa. All rendering assets are local. Fonts and the project mark are supplied with licenses. The [Python](https://github.com/devicons/devicon/blob/v2.17.0/icons/python/python-original.svg) and [Node.js](https://github.com/devicons/devicon/blob/v2.17.0/icons/nodejs/nodejs-original.svg) icons come from Devicon v2.17.0. See licenses/devicon-MIT.txt.

## Validation evidence

- [Release record](https://github.com/eddiethedean/licanius/blob/a153eeae/docs/releases/0.15.0.md#publication) and [npm manifest](https://github.com/eddiethedean/licanius/releases/download/v0.15.0/npm-manifest.json). The downloaded manifest, [public npm tarball](https://registry.npmjs.org/licanius/-/licanius-0.15.0.tgz) and installed macOS ARM64 addon matched their SHA-256 digests. The package is the first npm release. The original 0.13.0 [reader change](https://github.com/eddiethedean/licanius/blob/v0.13.0/docs/releases/0.13.0.md) and [0.14.0 portable contracts](https://github.com/eddiethedean/licanius/blob/v0.14.0/docs/releases/0.14.0.md) provide the background for the caption.
- [Node JSON adapter](https://github.com/eddiethedean/licanius/blob/v0.15.0/crates/licanius-node/src/json_data.rs), [Python reader import](https://github.com/eddiethedean/licanius/blob/v0.15.0/crates/licanius-json/src/json/mod.rs) and [Python number parsing](https://github.com/eddiethedean/licanius/blob/v0.15.0/crates/licanius-json/src/json/validation.rs) use the shared licanius-engine JSON reader and number code. The bindings still have distinct adapters. [Builders](https://github.com/eddiethedean/licanius/blob/v0.15.0/docs/guide/NODE.md) and [exported contracts](https://github.com/eddiethedean/licanius/blob/v0.15.0/docs/guide/CONTRACTS.md#load-in-nodejs) are separate ways to define the schema.
- Run the pictured code with the full input using the commands below. The fixture generator checks its SHA-256 against the recorded input. The report assertions check all rows examined, exact total, truncation and the first 100 errors by row, field and code.

```sh
npm install --no-save --package-lock=false --ignore-scripts licanius@0.15.0
node demo.mjs
```

## What the chart measures

This is a new local run on the published package. All raw samples are in data/benchmark.json.gz, including the separate prepared-record trials. Machine-specific paths in commands are replaced by $WORK and $FIXTURE. The graphic covers only JSON. It uses one synthetic 41,284,598-byte UTF-8 array with unique keys. Rows with zero-based index 17 modulo 997 have two errors each, so 1,003 rows give 2,006 errors. Every other row is valid. The report retains the first 100 errors. The screenshot uses the default cap of 100, which the benchmark sets explicitly.

- Apple M4 Pro, macOS 26.7.3 ARM64, Node.js 26.7.0. Five fresh processes per pipeline, ten warmups and fifteen timed calls per process, randomized execution order. Take the median duration within each process, then the median of those five medians. Chart labels round once to one decimal.
- Timing starts with in-memory bytes and ends after parsing, validation and extraction of the count and ordered details. File I/O, schema setup and the independent result check are outside the timing. Ajv, Typia and Zod include JSON.parse(). Licanius reads raw bytes with strict token and duplicate-key checks. Those distinctions can be lost in JSON.parse(). Zod builds per-row output. Results apply only to this input and machine. Prepared objects have different costs and rankings.
- gen-spec.mjs independently checks all 300 measured JSON outputs against the fixture rules and recalculates medians from raw nanoseconds. The project harness validated every output as well. The comparison checks the exact count and the first 100 normalized details. The adapter maps peer errors to row, field and bound, then orders them within each row. The chart does not claim equal semantics on arbitrary documents or a general speedup.

| Pipeline | Median ms | Range of process medians, ms |
|---|---:|---:|
| Licanius 0.15.0 | 52.830875 | 52.018333–54.310500 |
| Typia 12.2.1 | 123.514709 | 120.870750–125.868458 |
| Ajv 8.20.0 | 147.599042 | 146.081333–149.595125 |
| Zod 4.6.7 | 198.073833 | 196.212291–199.878458 |

## Optional fresh timing run

Use macOS ARM64, Node.js 26.7.0 and Python 3.11 with psutil 7.2.2. The [harness](https://github.com/eddiethedean/licanius/blob/v0.15.0/benchmarks/node/compare_rows.py) verifies the release commit, tarball, binary and pinned peer versions. [Timed calls](https://github.com/eddiethedean/licanius/blob/v0.15.0/benchmarks/cross_language/peers.mjs) and [fixture](https://github.com/eddiethedean/licanius/blob/v0.15.0/benchmarks/run_cross_language.py) are at the same revision. The command generates both JSON and prepared records results. Expect timing variation.

```sh
set -e
work=$(mktemp -d)
cp data/npm-manifest.json "$work/manifest.json"
curl -fsSL https://registry.npmjs.org/licanius/-/licanius-0.15.0.tgz -o "$work/licanius-0.15.0.tgz"
git clone https://github.com/eddiethedean/licanius.git "$work/src"
cd "$work/src"
git checkout --detach a123c0c029f08fe1f07baa77f732b7d1471f973c
cp -R benchmarks/cross_language "$work/peers"
(cd "$work/peers" && npm ci && npm run build && npm install --ignore-scripts --no-save --package-lock=false "$work/licanius-0.15.0.tgz")
python3 benchmarks/node/compare_rows.py --project "$work/peers" --bundle "$work" --case rows:1000000:sparse:100 --long-warmup --output "$work/results.json"
```
