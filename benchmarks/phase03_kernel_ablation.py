#!/usr/bin/env python3
"""Compare one-at-a-time kernel variants on installed, release-profile wheels."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import random
import subprocess
import sys
import tarfile

from run_phase_02 import command_version, cpu_model, file_sha256, parent_run
from run_phase_03 import SEED, check_artifact

ROOT = Path(__file__).resolve().parents[1]
CORE_SOURCE = Path("crates/licanius-core/src")
VARIANTS = (
    "default", "tile-256", "tile-4096", "bitmap-spans", "bitmap-words",
    "scan-full-domain", "portable", "split-integer-bounds", "linear-prefix",
)


def replace_once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"ablation source no longer contains exactly one {old!r}")
    return source.replace(old, new, 1)


def source_variant(source, variant):
    if variant.startswith("tile-"):
        return replace_once(source, "const TILE: usize = 1024;", f"const TILE: usize = {variant[5:]};")
    if variant in ("bitmap-spans", "bitmap-words"):
        start = source.index("if known_null_count.is_some_and(|count| count <= len / 8) || {")
        end = source.index("\n                let mut previous = 0;", start)
        choose_spans = "true" if variant == "bitmap-spans" else "false"
        return source[:start] + f"if {choose_spans} {{" + source[end:]
    if variant == "scan-full-domain":
        # The general checker accepts every integer payload under the same rule,
        # while keeping the null policy and declared types intact.
        return replace_once(
            source,
            "let full_domain = range.is_some_and(|(lo, hi)| A::Native::full_domain(lo, hi));",
            "let range = range.filter(|&(lo, hi)| !A::Native::full_domain(lo, hi));\n        let full_domain = false;",
        )
    if variant == "split-integer-bounds":
        return replace_once(
            source,
            """let width = hi.wrapping_sub(lo) as $u;
                    values.iter().fold(0, |n, &v| {
                        n + usize::from((v.wrapping_sub(lo) as $u) > width)
                    })""",
            """values.iter().filter(|&&v| v < lo).count()
                        + values.iter().filter(|&&v| v > hi).count()""",
        )
    if variant == "linear-prefix":
        return replace_once(
            source,
            """self.samples.partition_point(|current| {
            (current.row, current.field_index) <= (sample.row, sample.field_index)
        })""",
            """self.samples.iter().position(|current| {
            (current.row, current.field_index) > (sample.row, sample.field_index)
        }).unwrap_or(self.samples.len())""",
        )
    return source


def variant_source(source_dir, variant):
    module = "report.rs" if variant == "linear-prefix" else "arrow_kernels.rs"
    return source_dir / CORE_SOURCE / module


def build(root, workdir, ref, variant):
    source_dir = workdir / variant / "source"
    source_dir.mkdir(parents=True)
    archive = subprocess.check_output(["git", "archive", ref], cwd=root)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as contents:
        contents.extractall(source_dir, filter="data")
    core = variant_source(source_dir, variant)
    changed = source_variant(core.read_text(encoding="utf-8"), variant)
    core.write_text(changed, encoding="utf-8")
    destination = workdir / variant / "dist"
    site = workdir / variant / "site"
    command = [sys.executable, "scripts/build_adapter_wheels.py", "--out", str(destination)]
    features = []
    if variant in ("portable", "split-integer-bounds"):
        features.append("licanius-core/portable-only")
        manifest = source_dir / "crates/licanius-arrow/Cargo.toml"
        manifest.write_text(replace_once(
            manifest.read_text(), "licanius-core = {", 'licanius-core = { features = ["portable-only"],'
        ))
    env = {**os.environ, "CARGO_TARGET_DIR": str(workdir / "target"), "PYO3_PYTHON": sys.executable}
    print(f"Building {variant}", flush=True)
    subprocess.run(command, cwd=source_dir, env=env, check=True)
    wheel, = destination.glob("licanius-*.whl")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-index",
            "--no-deps",
            "--target",
            str(site),
            *map(str, destination.glob("*.whl")),
        ],
        check=True,
    )
    return site, {
        **check_artifact(site, wheel),
        "rust_source_path": core.relative_to(source_dir).as_posix(),
        "rust_source_sha256": file_sha256(core),
        "features": features,
    }


def matrix():
    cases = set()

    def compare(patterns, caps, variants, *, rows=1_000_000, workers=(1,)):
        for pattern in patterns:
            for cap in caps:
                for count in workers:
                    for variant in variants:
                        cases.add((f"arrow:{rows}:{pattern}:{cap}", f"candidate-{count}", variant))

    tiles = ("default", "tile-256", "tile-4096")
    compare(("dense", "sparse", "late", "interleaved"), (0, 1, 100), tiles)
    compare(("valid", "dense"), (100,), tiles, rows=10_000)
    compare(("valid",), (0, 100), tiles, rows=5_000_000, workers=(1, 4))
    compare(("interleaved",), (100,), tiles, workers=(4,))

    compare(("nullable", "alternating", "clustered", "all-null", "valid"), (0, 100),
            ("default", "bitmap-spans", "bitmap-words"))
    compare(("full-domain",), (0, 100), ("default", "scan-full-domain"), rows=5_000_000)
    for rows, patterns in ((1_000_000, ("dense", "late")), (5_000_000, ("valid",))):
        compare(patterns, (0, 100), ("portable", "split-integer-bounds"), rows=rows)
    compare(("dense", "interleaved"), (0, 1, 100, 1024), ("default", "linear-prefix"), workers=(1, 4))
    return sorted(cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="HEAD", help="Committed candidate used to build every variant")
    parser.add_argument("--build-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    workdir = args.build_dir.resolve()
    workdir.mkdir(parents=True, exist_ok=False)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    ref = subprocess.check_output(["git", "rev-parse", args.ref], cwd=ROOT, text=True).strip()
    sites, artifacts = {}, {}
    for variant in VARIANTS:
        sites[variant], artifacts[variant] = build(ROOT, workdir, ref, variant)
    evidence = {
        "source_commit": ref,
        "cargo_lock_sha256": file_sha256(workdir / "default" / "source" / "Cargo.lock"),
        "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "platform": platform.platform(), "cpu": cpu_model(), "python": platform.python_version(),
        "rustc": command_version(["rustc", "-Vv"]), "artifacts": artifacts,
        "configuration": {"processes": 3, "warmups": 2, "repetitions": 5, "shuffle_seed": SEED},
        "timing_runs": [],
    }
    worker = Path(__file__).with_name("run_phase_03.py").resolve()
    env = {**os.environ, "POLARS_MAX_THREADS": "1", "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
    cases = matrix()
    shuffle = random.Random(SEED)
    for index in range(3):
        shuffle.shuffle(cases)
        for scenario, engine, variant in cases:
            run = parent_run(worker, scenario, engine, str(sites[variant]), index, 2, 5, 1, env)
            evidence["timing_runs"].append({**run, "variant": variant})
            print(f"{index + 1}/3 {scenario} {engine} {variant}", flush=True)
        args.output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
