"""Plot the installed 0.9 release-candidate measurements."""
import argparse
import gzip
import json

import matplotlib.pyplot as plt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record")
    parser.add_argument("output")
    args = parser.parse_args()
    with gzip.open(args.record, "rt") as evidence:
        raw = json.load(evidence)
    plt.style.use("dark_background")
    figure, axes = plt.subplots(1, 2, figsize=(10.4, 3.8), layout="constrained")
    rows = (100_000, 1_000_000, 5_000_000)
    for route, density, color, label in (
        ("report", "sparse", "#83bcff", "Report · sparse errors"),
        ("output", "valid", "#98e1bc", "Typed table · valid"),
    ):
        cases = [f"{route}-{n}-utf8-{density}-unique-1" for n in rows]
        latency = [raw["metrics"][case]["median_ns"] / 1e6 for case in cases]
        managed = [raw["trials"][0][case]["managed_bytes"] / 1024 for case in cases]
        axes[0].plot(rows, latency, "o-", color=color, label=label)
        axes[1].plot(rows, managed, "o-", color=color, label=label)
    axes[0].set_ylabel("Median public call (ms)")
    axes[1].set_ylabel("Managed scratch (KiB)")
    axes[1].set_ylim(0, 65)
    for axis in axes:
        axis.set_xscale("log")
        axis.set_xticks(rows, ["100K", "1M", "5M"])
        axis.set_xlabel("Rows")
        axis.grid(alpha=0.2)
    axes[0].legend(frameon=False)
    figure.suptitle("Arrow UTF-8 to UInt64 · macOS ARM64 candidate")
    figure.savefig(args.output, dpi=160)


if __name__ == "__main__":
    main()
