"""Build and verify a maintainer's tested Apple Silicon release wheel."""
import argparse
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

if __package__:
    from . import release_artifacts as artifacts
else:
    import release_artifacts as artifacts

TARGET = "macos-aarch64"
WHEEL_SUFFIX = "macosx_11_0_arm64.whl"
ARCHIVE_NAME = "licanius-apple-silicon-handoff.zip"
TEST_MINORS = ("3.11", "3.12", "3.13", "3.14")
REPORT_NAMES = ("no-arrow.xml", *(f"python-{minor}.xml" for minor in TEST_MINORS), "stress.xml")
NO_ARROW_TESTS = (
    "tests/test_phase_06.py", "tests/test_prepare_docs.py::test_dependency_free_docs",
    "tests/test_phase_07_rows.py", "tests/test_phase_07_json.py", "tests/test_phase_07_oracle.py",
    "tests/test_phase_08_rows.py", "tests/test_phase_09.py",
)
MAX_ARCHIVE_BYTES = 64 * 1024**2
MAX_EXPANDED_BYTES = 96 * 1024**2


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def approved_tree(root, commit):
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Provide the full approved Git commit SHA")
    if git(root, "rev-parse", "--verify", f"{commit}^{{commit}}") != commit:
        raise ValueError("The approved SHA must identify a commit")
    return git(root, "rev-parse", f"{commit}^{{tree}}")


def wheel_filename(version):
    return f"licanius-{version}-cp311-abi3-{WHEEL_SUFFIX}"


def test_report(data, name):
    if b"<!DOCTYPE" in data:
        raise ValueError(f"Invalid test report: {name}")
    try:
        root = ET.fromstring(data)
        suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
        if root.tag not in {"testsuite", "testsuites"} or not suites:
            raise ValueError
        counts = [
            tuple(int(suite.attrib[key]) for key in ("tests", "failures", "errors", "skipped"))
            for suite in suites
        ]
        if any(t < 0 or f != 0 or e != 0 or not 0 <= s <= t for t, f, e, s in counts):
            raise ValueError
        if not any(t > s for t, _, _, s in counts):
            raise ValueError
    except (ET.ParseError, KeyError, ValueError) as error:
        raise ValueError(f"Missing passing tests in handoff report: {name}") from error


def verify_archive(archive_path, digest, root, commit, version, wheel_dir):
    """Verify the submitted bytes and their recorded identity against the approved source."""
    tree = approved_tree(root, commit)
    if (not re.fullmatch(r"[0-9a-f]{64}", digest) or archive_path.stat().st_size > MAX_ARCHIVE_BYTES
            or artifacts.sha256(archive_path) != digest):
        raise ValueError("Handoff archive SHA-256 or size does not match the approved submission")
    filename = wheel_filename(version)
    with zipfile.ZipFile(archive_path) as archive:
        members = archive.infolist()
        expected = {"handoff.json", filename, *REPORT_NAMES}
        if (len(members) != len(expected) or {entry.filename for entry in members} != expected
                or sum(entry.file_size for entry in members) > MAX_EXPANDED_BYTES):
            raise ValueError("Unexpected contents in Apple Silicon handoff archive")
        record = json.loads(archive.read("handoff.json"))
        identity = (record["commit"], record["tree"], record["version"], record["target"], record["wheel"])
        if identity != (commit, tree, version, TARGET, filename):
            raise ValueError("Handoff commit, source tree, version or wheel target does not match the approved release")
        evidence = record["reports"]
        if evidence.keys() != set(REPORT_NAMES):
            raise ValueError("Handoff must identify all required installed-wheel test reports")
        with tempfile.TemporaryDirectory(prefix="licanius-wheel-verify-") as temporary:
            stage = Path(temporary)
            wheel = stage / filename
            wheel.write_bytes(archive.read(filename))
            if artifacts.sha256(wheel) != record["wheel_sha256"]:
                raise ValueError("Handoff wheel SHA-256 does not match the tested wheel")
            for name in REPORT_NAMES:
                report = stage / name
                report.write_bytes(archive.read(name))
                if artifacts.sha256(report) != evidence[name]:
                    raise ValueError(f"Handoff test report SHA-256 does not match: {name}")
                test_report(report.read_bytes(), name)
            artifacts.check_wheel(stage, version, TARGET, root)
            wheel_dir.mkdir(parents=True, exist_ok=False)
            (wheel_dir / filename).write_bytes(wheel.read_bytes())
    return record["wheel_sha256"]


def build(root, commit, output, interpreters):
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise ValueError("Build this handoff on native Apple Silicon")
    if output.exists():
        raise ValueError(f"Choose an unused output path: {output}")
    tree = approved_tree(root, commit)
    with tempfile.TemporaryDirectory(prefix="licanius-macos-handoff-") as temporary:
        stage = Path(temporary)
        source = stage / "source"
        subprocess.run(["git", "clone", "--shared", "--no-checkout", "--", str(root), str(source)], check=True)
        subprocess.run(["git", "-C", str(source), "checkout", "--detach", commit], check=True)
        if git(source, "rev-parse", "HEAD^{tree}") != tree:
            raise ValueError("Build checkout does not match the approved source tree")

        # Start with clean environments so the tests load the installed wheel
        # and the compiler uses the pinned toolchain and deployment target.
        env = os.environ.copy()
        for key in ("PYTHONPATH", "PYTHONHOME", "RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS",
                    "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "RUSTC", "RUSTUP_TOOLCHAIN",
                    "CARGO_TARGET_DIR", "CARGO_BUILD_TARGET", "CARGO_BUILD_RUSTFLAGS"):
            env.pop(key, None)
        env.update(MACOSX_DEPLOYMENT_TARGET="11.0", LICANIUS_TEST_REQUIRE_PARALLEL="1")
        pytest_requirement = next(line for line in (source / "requirements-test.txt").read_text().splitlines()
                                  if line.startswith("pytest=="))

        def run(*args):
            subprocess.run(args, cwd=source, env=env, check=True)

        pythons = {}
        for minor, interpreter in zip(TEST_MINORS, interpreters, strict=True):
            run(interpreter, "-c", "import platform, sys, sysconfig; "
                "assert sys.implementation.name == 'cpython' and platform.machine() == 'arm64'; "
                f"assert sys.version_info[:2] == {tuple(map(int, minor.split('.')))!r}; "
                "assert not sysconfig.get_config_var('Py_GIL_DISABLED')")
            venv = stage / f"venv-{minor}"
            run(interpreter, "-m", "venv", venv)
            pythons[minor] = venv / "bin/python"

        builder = pythons["3.11"]
        run(builder, "-m", "pip", "install", "-r", "requirements-build.txt")
        dist = stage / "dist"
        run(builder, "-m", "maturin", "build", "--release", "--locked",
            "--target", "aarch64-apple-darwin", "--interpreter", builder, "--out", dist)
        version = subprocess.check_output([builder, source / "scripts/release_artifacts.py", "version"],
                                          cwd=source, env=env, text=True).strip()
        artifacts.check_wheel(dist, version, TARGET, source)
        wheel = dist / wheel_filename(version)
        wheel_digest = artifacts.sha256(wheel)
        for minor, interpreter in pythons.items():
            run(interpreter, "-m", "pip", "install", "--no-deps", wheel)
            run(interpreter, "-c", "import licanius, sys; from pathlib import Path; "
                "assert Path(licanius.__file__).is_relative_to(Path(sys.prefix))")
            if minor == "3.11":
                run(interpreter, "-m", "pip", "install", pytest_requirement)
                run(interpreter, "-c", "import importlib.util; assert importlib.util.find_spec('pyarrow') is None")
                run(interpreter, "-m", "pytest", "-q", f"--junitxml={stage / 'no-arrow.xml'}", *NO_ARROW_TESTS)
            run(interpreter, "-m", "pip", "install", "-r", "requirements-test.txt")
            run(interpreter, "-m", "pytest", "-q", f"--junitxml={stage / f'python-{minor}.xml'}")
            if minor == "3.11":
                run(interpreter, "-m", "pytest", "-q", f"--junitxml={stage / 'stress.xml'}",
                    "tests/stress/stress_rows.py", "tests/stress/stress_arrow.py")
        if artifacts.sha256(wheel) != wheel_digest:
            raise ValueError("Wheel changed after testing")
        record = {"commit": commit, "tree": tree, "version": version, "target": TARGET,
                  "wheel": wheel.name, "wheel_sha256": wheel_digest, "reports": {}}
        for name in REPORT_NAMES:
            report = stage / name
            test_report(report.read_bytes(), name)
            record["reports"][name] = artifacts.sha256(report)
        with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(wheel, wheel.name)
            for name in REPORT_NAMES:
                archive.write(stage / name, name)
            archive.writestr("handoff.json", json.dumps(record, sort_keys=True, indent=2) + "\n")
        print(f"{artifacts.sha256(output)}  {output}")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    build_parser = commands.add_parser("build")
    build_parser.add_argument("--commit", required=True)
    build_parser.add_argument("--output", type=Path, required=True)
    for minor in TEST_MINORS:
        build_parser.add_argument(f"--python{minor}", dest=f"python{minor}", default=f"python{minor}")
    verifier = commands.add_parser("verify")
    verifier.add_argument("archive", type=Path)
    verifier.add_argument("--sha256", required=True)
    verifier.add_argument("--commit", required=True)
    verifier.add_argument("--wheel-dir", required=True, type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.command == "build":
        build(root, args.commit, args.output.resolve(), [getattr(args, f"python{minor}") for minor in TEST_MINORS])
    else:
        if git(root, "rev-parse", "HEAD") != args.commit:
            raise ValueError("Verification checkout must match the approved release commit")
        print(verify_archive(args.archive, args.sha256, root, args.commit, artifacts.release_version(), args.wheel_dir))


if __name__ == "__main__":
    main()
