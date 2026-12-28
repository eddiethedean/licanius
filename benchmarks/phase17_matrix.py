"""Run one pass of the 17B public workflows from an installed npm project.

Repeat each group in three fresh processes. Each case includes two warmups and
five timed samples on each binding. Use a separate output file for each pass.
"""
import argparse
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .run_phase_17 import LAYOUTS, run
else:
    from run_phase_17 import LAYOUTS, run


SIZES = (100_000, 1_000_000, 5_000_000)
DENSITIES = ("valid", "sparse", "dense", "late")


def cases(group):
    for rows in SIZES:
        if group == "controls":
            for layout in ("Utf8View", "BinaryView"):
                for buffers in (8, 64):
                    yield dict(rows=rows, layout=layout, density="valid", values="shared", buffers=buffers)
                yield dict(rows=rows, layout="Utf8", ignored=layout)
            for layout in ("Null", "Float16", "FixedSizeBinary", "Utf8", "Binary"):
                yield dict(rows=rows, layout=layout, table=True,
                           density="dense" if layout == "Null" else "sparse")
            continue
        if group == "main":
            for layout in LAYOUTS:
                for density in (("valid", "dense") if layout == "Null" else DENSITIES):
                    yield dict(rows=rows, layout=layout, density=density)
                if layout.endswith("View"):
                    for values in ("inline", "referenced", "shared"):
                        yield dict(rows=rows, layout=layout, density="valid", values=values)
        densities = ("valid",) if group == "main" else DENSITIES[1:]
        for layout, values, mode, density in product(
            ("Utf8View", "Utf8", "LargeUtf8"), ("mixed", "unique"), ("convert", "normalize"), densities
        ):
            yield dict(rows=rows, layout=layout, density=density, values=values, mode=mode)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", choices=("main", "controls", "invalid"), default="main")
    args = parser.parse_args()
    for case in cases(args.group):
        options = dict(density="sparse", values="mixed", mode="strict", repeats=5)
        options.update(case)
        with TemporaryDirectory() as tmp:
            run(argparse.Namespace(**options), Path(tmp))
