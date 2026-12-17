"""Build the interface and all three private adapter wheels."""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=Path("dist"), type=Path)
    parser.add_argument("--target", help="Cargo target for native wheels")
    options = parser.parse_args()
    output = options.out.resolve()
    target = ["--target", options.target] if options.target else []
    for name in ("records", "json", "arrow"):
        subprocess.run(
            [
                sys.executable, "-m", "maturin", "build", "--release", "--locked",
                "--interpreter", sys.executable, "--out", str(output), *target,
            ],
            cwd=ROOT / "crates" / f"licanius-{name}",
            check=True,
        )
    subprocess.run(
        [
            sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
            "--wheel-dir", str(output), str(ROOT),
        ],
        cwd=ROOT,
        check=True,
    )


if __name__ == "__main__":
    main()
