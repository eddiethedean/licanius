"""Check inference and expected diagnostics against the five installed distributions."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("licanius", "licanius_api", "licanius_arrow", "licanius_json", "licanius_records")
ACCEPTED = "typing_reader_interface.py"
REJECTED = "typing_invalid_interface.py"


def run(directory: Path, module: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    for variable in ("MYPYPATH", "PYTHONPATH"):
        env.pop(variable, None)
    # Pyright's package verifier also discovers the interpreter through PATH.
    env["PATH"] = os.pathsep.join((str(Path(sys.executable).parent), env.get("PATH", "")))
    if sys.prefix != sys.base_prefix:
        env["VIRTUAL_ENV"] = sys.prefix
    return subprocess.run(
        [sys.executable, "-m", module, *args],
        cwd=directory, env=env, capture_output=True, text=True, check=False,
    )


def parse(result: subprocess.CompletedProcess[str], *, lines: bool = False):
    if result.returncode in (0, 1):
        try:
            if lines:
                return [json.loads(line) for line in result.stdout.splitlines()]
            return json.loads(result.stdout)
        except json.JSONDecodeError:
            pass
    raise SystemExit(f"Checker failed ({result.returncode})\n{result.stdout}\n{result.stderr}")


def check_diagnostics(directory: Path) -> None:
    expected = {
        (REJECTED, number)
        for number, line in enumerate((directory / REJECTED).read_text().splitlines(), start=1)
        if line.endswith("# error")
    }
    for checker in ("mypy", "pyright"):
        if checker == "mypy":
            result = run(directory, checker, "--strict", "--output=json", ACCEPTED, REJECTED)
            diagnostics = parse(result, lines=True)
            actual = {
                (Path(item["file"]).name, item["line"])
                for item in diagnostics if item["severity"] == "error"
            }
        else:
            result = run(directory, checker, "--pythonpath", sys.executable, "--outputjson", ACCEPTED, REJECTED)
            diagnostics = parse(result)["generalDiagnostics"]
            actual = {
                (Path(item["file"]).name, item["range"]["start"]["line"] + 1)
                for item in diagnostics if item["severity"] == "error"
            }
        if actual != expected or result.returncode != 1:
            raise SystemExit(
                f"{checker} diagnostic mismatch\n"
                f"Missing {sorted(expected - actual)}\nUnexpected {sorted(actual - expected)}\n"
                f"{result.stdout}\n{result.stderr}"
            )
        print(f"{checker} accepted {ACCEPTED} and rejected all {len(expected)} marked lines")


def check_completeness(directory: Path) -> None:
    for package in PACKAGES:
        result = run(
            directory, "pyright", "--pythonpath", sys.executable,
            "--verifytypes", package, "--ignoreexternal", "--outputjson",
        )
        completeness = parse(result)["typeCompleteness"]
        if result.returncode or completeness["completenessScore"] != 1:
            raise SystemExit(f"{package} has incomplete installed types\n{result.stdout}\n{result.stderr}")
        print(f"{package} has 100% Pyright type completeness")


def main() -> None:
    # An external directory ensures neither checker uses the source tree as a fallback.
    with TemporaryDirectory(prefix="licanius-typing-") as path:
        directory = Path(path)
        for fixture in (ACCEPTED, REJECTED):
            shutil.copyfile(ROOT / "tests" / fixture, directory / fixture)
        check_diagnostics(directory)
        check_completeness(directory)


if __name__ == "__main__":
    main()
