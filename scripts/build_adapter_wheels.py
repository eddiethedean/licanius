"""Build the interface and all five private adapter wheels."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from collections.abc import Iterator
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

if __package__:
    from .adapter_release import record_python_artifact
else:
    from adapter_release import record_python_artifact

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def license_bundle(crate: Path) -> Iterator[None]:
    """Include the shared notices in each independent distribution built outside the root."""
    notices = crate / "LICENSES"
    shutil.copytree(ROOT / "LICENSES", notices)
    try:
        shutil.copyfile(ROOT / "LICENSE", notices / "LICENSE")
        yield
    finally:
        shutil.rmtree(notices)


def clean_revision() -> str:
    status = subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=normal"], cwd=ROOT, text=True,
    )
    if status:
        raise SystemExit("Recording build provenance requires a clean source checkout")
    return subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True,
    ).strip()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=Path("dist"), type=Path)
    parser.add_argument("--target", help="Cargo target for native wheels")
    parser.add_argument("--compatibility", help="Build a portable Linux wheel with Zig")
    parser.add_argument("--sdist", action="store_true", help="Build source distributions")
    parser.add_argument("--record-provenance", action="store_true",
                        help="Record the clean source revision and SHA-256 for each Python artifact")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--interface-only", action="store_true")
    selection.add_argument("--native-only", action="store_true")
    options = parser.parse_args()
    output = options.out.resolve()
    if options.sdist and (options.target or options.compatibility):
        parser.error("source distributions have no native target or platform compatibility tag")

    if options.record_provenance:
        commit = clean_revision()
        # A fresh directory limits the records to files this invocation built.
        with TemporaryDirectory(prefix="licanius-artifacts-") as directory:
            staged = Path(directory)
            build(options, staged)
            if clean_revision() != commit:
                raise SystemExit("Source revision changed during the build")
            output.mkdir(parents=True, exist_ok=True)
            for artifact in sorted(staged.iterdir()):
                provenance = record_python_artifact(artifact, commit)
                shutil.move(artifact, output / artifact.name)
                shutil.move(provenance, output / provenance.name)
    else:
        build(options, output)


def build(options: argparse.Namespace, output: Path) -> None:
    if not options.interface_only:
        for name in ("records", "columns", "json", "arrow", "csv"):
            crate = ROOT / "crates" / f"licanius-{name}"
            command = [sys.executable, "-m", "maturin"]
            if options.sdist:
                command.extend(("sdist", "--out", str(output)))
            else:
                command.extend(("build", "--release", "--locked", "--out", str(output)))
                if options.target:
                    command.extend(("--target", options.target))
                if options.compatibility:
                    command.extend(("--zig", "--compatibility", options.compatibility))
                else:
                    command.extend(("--interpreter", sys.executable))
            with license_bundle(crate):
                subprocess.run(command, cwd=crate, check=True)

    if not options.native_only:
        if options.sdist:
            command = [
                sys.executable, "-m", "build", "--sdist", "--no-isolation",
                "--outdir", str(output),
            ]
            with license_bundle(ROOT / "api"):
                subprocess.run(command, cwd=ROOT / "api", check=True)
            subprocess.run(command, cwd=ROOT, check=True)
        else:
            for project in (ROOT / "api", ROOT):
                command = [
                    sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
                    "--wheel-dir", str(output), str(project),
                ]
                if project == ROOT:
                    subprocess.run(command, cwd=ROOT, check=True)
                    continue
                with license_bundle(project):
                    subprocess.run(command, cwd=ROOT, check=True)

if __name__ == "__main__":
    main()
