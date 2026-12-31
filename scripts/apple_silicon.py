"""Build and verify the coordinated Apple Silicon handoff for split packages."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

if __package__:
    from . import adapter_release as adapters, macos_handoff as mac
else:
    import adapter_release as adapters
    import macos_handoff as mac

ROOT = Path(__file__).resolve().parents[1]
NODE_FILES = ("darwin-arm64.node", "darwin-arm64.toolchain", "darwin-arm64.commit")
REPORTS = (*mac.REPORT_NAMES, "properties.xml")
TRIPLE = "aarch64-apple-darwin"


def inventory(version):
    wheels = {f"{project.replace('-', '_')}-{version}-cp311-abi3-{mac.WHEEL_SUFFIX}"
              for project in adapters.ADAPTERS}
    return wheels | {f"{name}.provenance.json" for name in wheels}


def validate(stage, commit):
    version = adapters.project_version()
    adapters.make_manifest(stage, {mac.TARGET}, complete=False, expected_commit=commit)
    for name in REPORTS:
        mac.test_report((stage / name).read_bytes(), name)
    if (stage / "darwin-arm64.commit").read_text().strip() != commit:
        raise ValueError("Node addon revision differs from the candidate")
    if not (stage / "darwin-arm64.node").stat().st_size or TRIPLE not in (stage / "darwin-arm64.toolchain").read_text():
        raise ValueError("Missing native Apple Silicon addon or compiler identity")
    files = inventory(version) | set(NODE_FILES) | set(REPORTS)
    return {"commit": commit, "tree": mac.approved_tree(ROOT, commit), "version": version,
            "files": {name: adapters.digest(stage / name) for name in sorted(files)}}


def verify(path, sha256, commit, *, wheels=None, node=None):
    if path.stat().st_size > mac.MAX_ARCHIVE_BYTES or adapters.digest(path) != sha256:
        raise ValueError("Apple Silicon archive size or SHA-256 mismatch")
    names = inventory(adapters.project_version())
    expected = names | set(NODE_FILES) | set(REPORTS) | {"handoff.json"}
    with TemporaryDirectory() as tmp, ZipFile(path) as archive:
        stage = Path(tmp)
        if (len(archive.infolist()) != len(expected) or set(archive.namelist()) != expected
                or sum(entry.file_size for entry in archive.infolist()) > mac.MAX_EXPANDED_BYTES):
            raise ValueError("Unexpected Apple Silicon archive contents")
        for name in expected:
            (stage / name).write_bytes(archive.read(name))
        if json.loads((stage / "handoff.json").read_bytes()) != validate(stage, commit):
            raise ValueError("Apple Silicon handoff evidence differs from the tested files")
        for dest, files in ((wheels, names), (node, NODE_FILES)):
            if dest is not None:
                dest.mkdir(parents=True, exist_ok=True)
                for name in files:
                    with (dest / name).open("xb") as output:
                        output.write((stage / name).read_bytes())


def build(commit, output):
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise ValueError("Use a native Apple Silicon Mac")
    if output.exists():
        raise ValueError("Use a new output archive")
    with TemporaryDirectory(prefix="licanius-arm64-") as tmp:
        work = Path(tmp)
        source, stage, interface = work / "source", work / "handoff", work / "interface"
        subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout", ROOT, source], check=True)
        subprocess.run(["git", "-C", source, "checkout", "--quiet", "--detach", commit], check=True)
        env = os.environ.copy()
        for key in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER",
                    "RUSTC", "RUSTUP_TOOLCHAIN", "CARGO_TARGET_DIR", "CARGO_BUILD_TARGET", "CARGO_BUILD_RUSTFLAGS",
                    "CARGO_TARGET_AARCH64_APPLE_DARWIN_RUSTFLAGS", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
            env.pop(key, None)
        env.update(MACOSX_DEPLOYMENT_TARGET="11.0", LICANIUS_TEST_REQUIRE_PARALLEL="1")

        def run(*args):
            subprocess.run(args, cwd=source, check=True, env=env)

        def environment(name, minor="3.11"):
            directory = work / name
            run("uv", "venv", "--python", minor, directory)
            python = directory / "bin/python"
            run(python, "-I", "-c", "import platform,sys,sysconfig; "
                "assert platform.machine() == 'arm64' and sys.implementation.name == 'cpython'; "
                f"assert sys.version_info[:2] == {tuple(map(int, minor.split('.')))!r}; "
                "assert not sysconfig.get_config_var('Py_GIL_DISABLED')")
            return python

        def install(python, *args):
            run("uv", "pip", "install", "--python", python, *args)

        def test(python, report, *tests):
            run(python, "-m", "pytest", "-q", f"--junitxml={stage / report}", *tests)

        builder = environment("build")
        install(builder, "pip", "-r", "requirements-build.txt", "typing_extensions==4.15.0")
        run(builder, "scripts/build_adapter_wheels.py", "--record-provenance", "--native-only",
            "--target", TRIPLE, "--out", stage)
        run(builder, "scripts/build_adapter_wheels.py", "--interface-only", "--out", interface)
        run(builder, "scripts/check_distribution_layout.py", interface, stage)
        links = ("--no-index", "--find-links", interface, "--find-links", stage)
        version = adapters.project_version()
        for project in adapters.ADAPTERS:
            name = project.removeprefix("licanius-")
            only = environment(name)
            install(only, "typing_extensions==4.15.0")
            install(only, *links, f"licanius.{name}=={version}")
            run(only, "scripts/check_adapter_only_install.py", name)
        for minor in mac.TEST_MINORS:
            python = environment(f"py-{minor}", minor)
            if minor == "3.11":
                install(python, "pytest==9.1.1", "typing_extensions==4.15.0", "-r", "requirements-properties.txt")
                install(python, *links, f"licanius[json,csv]=={version}", f"licanius.arrow=={version}")
                run(python, "-I", "-c", "import importlib.util; assert importlib.util.find_spec('pyarrow') is None")
                test(python, "no-arrow.xml", "tests/test_phase_12_arrow.py", "tests/test_phase_12_records.py",
                     "tests/test_phase_12_json.py", "tests/test_phase_12_checker.py", "tests/test_phase_06.py",
                     "tests/test_phase_07_json.py")
                test(python, "properties.xml", "tests/properties", "--ignore-glob=*arrow*.py")
            install(python, "-r", "requirements-test.txt")
            install(python, *links, f"licanius[arrow,json,csv]=={version}")
            run("uv", "pip", "check", "--python", python)
            run(python, "-I", "-c", "import licanius,sys; from pathlib import Path; "
                "assert Path(licanius.__file__).is_relative_to(Path(sys.prefix)); print(licanius.__file__)")
            test(python, f"python-{minor}.xml", "tests")
            if minor == "3.11":
                test(python, "stress.xml", "tests/stress/stress_rows.py", "tests/stress/stress_arrow.py")

        env["MACOSX_DEPLOYMENT_TARGET"] = "15.0"
        run("cargo", "build", "--release", "--locked", "--target", TRIPLE, "-p", "licanius-node")
        binary = stage / "darwin-arm64.node"
        shutil.copyfile(source / "target" / TRIPLE / "release/liblicanius_node.dylib", binary)
        run("lipo", binary, "-verify_arch", "arm64")
        run("node", "-e", "require(process.argv[1])", binary)
        (stage / "darwin-arm64.commit").write_text(commit + "\n")
        (stage / "darwin-arm64.toolchain").write_bytes(subprocess.check_output(
            ["rustc", "--version", "--verbose"], cwd=source, env=env))
        record = validate(stage, commit)
        with ZipFile(output, "x", compression=ZIP_DEFLATED) as archive:
            for name in record["files"]:
                archive.write(stage / name, name)
            archive.writestr("handoff.json", json.dumps(record, indent=2, sort_keys=True) + "\n")
        digest = adapters.digest(output)
        verify(output, digest, commit)
        print(f"{digest}  {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("build")
    create.add_argument("--commit", required=True)
    create.add_argument("--output", type=Path, required=True)
    check = commands.add_parser("verify")
    check.add_argument("archive", type=Path)
    check.add_argument("--commit", required=True)
    check.add_argument("--sha256", required=True)
    check.add_argument("--wheels", type=Path)
    check.add_argument("--node", type=Path)
    args = parser.parse_args()
    if mac.git(ROOT, "rev-parse", "HEAD") != args.commit:
        parser.error("Check out the exact candidate commit first")
    if args.command == "build":
        if mac.git(ROOT, "status", "--porcelain"):
            parser.error("Build from a clean checkout")
        build(args.commit, args.output.resolve())
    else:
        verify(args.archive, args.sha256, args.commit, wheels=args.wheels, node=args.node)


if __name__ == "__main__":
    main()
