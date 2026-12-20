from argparse import Namespace
from contextlib import nullcontext
from hashlib import sha256
import importlib.metadata
from importlib.machinery import EXTENSION_SUFFIXES
from importlib.util import cache_from_source
from io import StringIO
import json
from pathlib import Path
import py_compile
import signal
import subprocess
import sys
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from benchmarks.benchmark_wheels import check_artifact

import licanius


@pytest.fixture
def benchmark(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    import run_phase_03

    return run_phase_03


def test_unknown_row_pattern_is_rejected_before_allocating_rows(benchmark, monkeypatch):
    def unexpected_input(*args):
        pytest.fail("invalid benchmark scenarios should be rejected before preparing rows")

    monkeypatch.setattr(benchmark, "make_rows", unexpected_input)
    with pytest.raises(ValueError, match="unknown Python record pattern: misssing"):
        benchmark.rows_case(101, "misssing+iterable", 100, "candidate-1")


@pytest.mark.parametrize("mode", [("--case", "compile-fresh"), ("--profile-ledger", "100000")])
def test_phase_08_rejects_modified_python_source(benchmark, monkeypatch, tmp_path, capsys, mode):
    pytest.importorskip("resource")
    import run_phase_08

    site = tmp_path / "installed"
    wheel = benchmark_install(site, "licanius")
    source = site / "licanius" / "__init__.py"
    source.write_text("modified = True\n", encoding="utf-8")
    output = tmp_path / "evidence.json"
    monkeypatch.setattr(run_phase_08, "find_spec", lambda name: SimpleNamespace(origin=str(source)))
    monkeypatch.setattr(sys, "argv", [
        "run_phase_08.py", *mode, "--wheel", str(wheel),
        "--revision", "test", "--output", str(output),
    ])

    with pytest.raises(SystemExit) as error:
        run_phase_08.main()
    assert error.value.code == 2
    assert "differs from" in capsys.readouterr().err
    assert not output.exists()


@pytest.mark.parametrize("missing_path", [False, True])
def test_phase_08_profile_requires_wheel(benchmark, monkeypatch, tmp_path, capsys, missing_path):
    pytest.importorskip("resource")
    import run_phase_08

    args = ["run_phase_08.py", "--profile-ledger", "100000"]
    if missing_path:
        args.extend(["--wheel", str(tmp_path / "missing.whl")])
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(SystemExit) as error:
        run_phase_08.main()
    assert error.value.code == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert ("missing.whl" if missing_path else "--wheel") in captured.err


@pytest.mark.parametrize("profile", [False, True])
def test_phase_08_workers_use_verified_snapshot(benchmark, monkeypatch, tmp_path, profile):
    pytest.importorskip("resource")
    import run_phase_08

    site = tmp_path / "installed"
    wheel = benchmark_install(site, "licanius")
    source = site / "licanius" / "__init__.py"
    output = tmp_path / "evidence.json"
    monkeypatch.setattr(run_phase_08, "find_spec", lambda name: SimpleNamespace(origin=str(source)))
    mode = ["--profile-ledger", "100000"] if profile else ["--case", "compile-fresh"]
    monkeypatch.setattr(sys, "argv", [
        "run_phase_08.py", *mode, "--wheel", str(wheel),
        "--revision", "test", "--output", str(output),
    ])
    original = "pass\n"
    worker_sites = []
    real_check_output = subprocess.check_output

    def check_output(command, **kwargs):
        if command == ["rustc", "--version"]:
            return "rustc test"
        if "--worker" not in command:
            return real_check_output(command, **kwargs)
        worker_site = Path(command[command.index("--package-path") + 1])
        assert (worker_site / "licanius" / source.name).read_text(encoding="utf-8") == original
        distributions = importlib.metadata.distributions(name="licanius", path=[str(worker_site)])
        assert [dist.version for dist in distributions] == ["0.13.0"]
        worker_sites.append(worker_site)
        if len(worker_sites) == 1:
            source.write_text("modified = True\n", encoding="utf-8")
        if profile:
            assert command[command.index("--profile-ledger") + 1] == "100000"
            return json.dumps({"rows": 100000, "managed_bytes": 56792})
        return json.dumps({"samples_ns": [100] * 5, "logical_input_bytes": None, "expected": None})

    monkeypatch.setattr(run_phase_08.subprocess, "check_output", check_output)
    run_phase_08.main()

    record = json.loads(output.read_text(encoding="utf-8"))
    assert record["wheel_sha256"] == sha256(wheel.read_bytes()).hexdigest()
    assert record["wheel"] == wheel.name
    assert record["revision"] == "test"
    if profile:
        assert record["rows"] == 100000 and record["managed_bytes"] == 56792
    assert len(worker_sites) == (1 if profile else 3)
    assert len(set(worker_sites)) == 1
    assert not worker_sites[0].exists()


@pytest.mark.parametrize("alternate", [None, "0.12.2", "0.13.0"])
def test_assembly_requires_exactly_one_matching_adapter(tmp_path, alternate):
    from benchmarks.benchmark_wheels import distribution_wheels

    wheel = benchmark_install(tmp_path / "site", "licanius")
    paths = distribution_wheels(wheel)
    adapter = paths["licanius_arrow"]
    if alternate == "0.13.0":
        adapter.with_name("licanius_arrow-0.13.0-other.whl").write_bytes(adapter.read_bytes())
    else:
        adapter.rename(adapter.with_name(f"licanius_arrow-{alternate}-test.whl"))
    with pytest.raises(ValueError, match="expected one licanius_arrow wheel"):
        distribution_wheels(wheel)


def benchmark_install(site, name, module=None):
    if name == "licanius":
        benchmark_install(site, "licanius_api")
        for adapter in ("records", "arrow", "json"):
            benchmark_install(site, f"licanius_{adapter}", f"_{adapter}_native")
    package = site / name
    package.mkdir(parents=True)
    wheel = site / f"{name}-0.13.0-test.whl"
    members = {
        "__init__.py": "pass\n",
        "_bridge.py": "original = True\n",
    }
    if module:
        members[f"{module}.abi3.so"] = "original extension"
    with ZipFile(wheel, "w") as archive:
        for filename, content in members.items():
            (package / filename).write_text(content, encoding="utf-8")
            archive.writestr(f"{name}/{filename}", content)
        archive.writestr(f"{name}-0.13.0.dist-info/METADATA", f"Name: {name}\nVersion: 0.13.0\n")
    return wheel


def test_benchmark_snapshot_uses_wheel_source_even_with_stale_bytecode(benchmark, tmp_path):
    pytest.importorskip("resource")
    from benchmark_wheels import snapshot_environment, snapshot_package

    site = tmp_path / "installed"
    wheel = benchmark_install(site, "licanius")
    module = site / "licanius/_bridge.py"
    original = module.read_text(encoding="utf-8")
    module.write_text("original = False\n", encoding="utf-8")
    py_compile.compile(str(module), invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
    module.write_text(original, encoding="utf-8")

    snapshot = tmp_path / "verified" / "site"
    snapshot_package(site, wheel, snapshot)
    module.write_text("original = False\n", encoding="utf-8")
    assert not (snapshot / "licanius/__pycache__").exists()
    output = subprocess.check_output(
        [sys.executable, "-c", "from licanius._bridge import original; print(original)"],
        cwd=tmp_path, env=snapshot_environment(snapshot), text=True,
    )
    assert output.strip() == "True"


def test_phase_07_replay_rejects_modified_bridge(benchmark, monkeypatch, tmp_path, capsys):
    pytest.importorskip("resource")
    import replay_phase_07

    reference = tmp_path / "reference"
    candidate = tmp_path / "candidate"
    reference_wheel = benchmark_install(reference, "licanius")
    candidate_wheel = benchmark_install(candidate, "licanius")
    (candidate / "licanius/_bridge.py").write_text("original = False\n", encoding="utf-8")
    output = tmp_path / "evidence.json"
    monkeypatch.setattr(sys, "argv", [
        "replay_phase_07.py", "--reference", str(reference_wheel), str(reference),
        "--candidate", str(candidate_wheel), str(candidate), "--output", str(output),
        "--revision", "test",
    ])

    with pytest.raises(SystemExit) as error:
        replay_phase_07.main()
    assert error.value.code == 2
    message = capsys.readouterr().err
    assert "differs from" in message and "licanius/_bridge.py" in message
    assert not output.exists()


@pytest.mark.parametrize("package,module", [("licanius_arrow", "_arrow_native"), ("datafusion", "_internal")])
def test_datafusion_comparison_rejects_shadow_extension(
    benchmark, monkeypatch, tmp_path, capsys, package, module,
):
    pytest.importorskip("resource")
    pytest.importorskip("pyarrow")
    pytest.importorskip("psutil")
    import compare_phase_08_datafusion as comparison

    site = tmp_path / "installed"
    licanius_wheel = benchmark_install(site, "licanius")
    datafusion_wheel = benchmark_install(site, "datafusion", "_internal")
    extension_suffix = next(suffix for suffix in EXTENSION_SUFFIXES if suffix != ".abi3.so")
    shadow = site / package / (module + extension_suffix)
    shadow.write_bytes(b"extension from a different wheel")
    monkeypatch.setattr(comparison, "find_spec", lambda name: SimpleNamespace(origin=site / name / "__init__.py"))
    output = tmp_path / "evidence.json"
    monkeypatch.setattr(sys, "argv", [
        "compare_phase_08_datafusion.py", "--licanius-wheel", str(licanius_wheel),
        "--datafusion-wheel", str(datafusion_wheel), "--output", str(output),
        "--revision", "test", "--cpu-model", "test",
    ])

    with pytest.raises(SystemExit) as error:
        comparison.main()
    assert error.value.code == 2
    message = capsys.readouterr().err
    assert "contains a package path absent from" in message and shadow.name in message
    assert not output.exists()


def test_original_phase_07_rejects_modified_bridge(benchmark, tmp_path, monkeypatch, capsys):
    import run_phase_07

    site = tmp_path / "installed"
    wheel = benchmark_install(site, "licanius")
    (site / "licanius/_bridge.py").write_text("modified = True\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(site))
    output = tmp_path / "evidence.json"
    monkeypatch.setattr(sys, "argv", [
        "run_phase_07.py", "--wheel", str(wheel), "--output", str(output),
        "--suite", "flat", "--max-rows", "100",
    ])
    pytest.importorskip("psutil")
    with pytest.raises(SystemExit) as error:
        run_phase_07.main()
    assert error.value.code == 2
    message = capsys.readouterr().err
    assert "differs from" in message and "licanius/_bridge.py" in message
    assert not output.exists()


@pytest.mark.parametrize(("pause_at", "stage"), [
    (0, "READY"),
    (1, "MEASURED"),
    (2, "verified report"),
    (3, None),
])
def test_datafusion_rss_worker_times_out_and_reaps_child(benchmark, monkeypatch, tmp_path, pause_at, stage):
    pytest.importorskip("resource")
    pytest.importorskip("pyarrow")
    psutil = pytest.importorskip("psutil")
    import compare_phase_08_datafusion as comparison

    script = """
import os, sys, time
from pathlib import Path
pid_file, pause_at = Path(sys.argv[1]), int(sys.argv[2])
pid_file.write_text(str(os.getpid()))
for index, (request, response) in enumerate((
    (None, "READY"), ("START", "MEASURED"), ("VERIFY", "{}"),
)):
    if request is not None:
        assert input() == request
    if pause_at == index:
        print(response[:1], end="", flush=True)
        time.sleep(10)
    print(response, flush=True)
if pause_at == 3:
    time.sleep(10)
"""
    pid_file = tmp_path / "worker.pid"
    monkeypatch.setattr(comparison, "RSS_STAGE_TIMEOUT", 0.5)
    command = [sys.executable, "-c", script, str(pid_file), str(pause_at)]
    if stage is None:
        with pytest.raises(subprocess.TimeoutExpired):
            comparison.run_rss_worker(command, "test", None)
    else:
        with pytest.raises(TimeoutError, match=f"timed out waiting for {stage}"):
            comparison.run_rss_worker(command, "test", None)
    assert not psutil.pid_exists(int(pid_file.read_text()))


@pytest.mark.parametrize("fail_at", ["construction", "registration"])
def test_datafusion_rss_reaps_child_if_selector_setup_fails(benchmark, monkeypatch, fail_at):
    pytest.importorskip("resource")
    pytest.importorskip("pyarrow")
    pytest.importorskip("psutil")
    import compare_phase_08_datafusion as comparison

    processes = []
    popen = subprocess.Popen

    def spawn(*args, **kwargs):
        child = popen(*args, **kwargs)
        processes.append(child)
        return child

    def fail(*args, **kwargs):
        raise OSError("selector setup failed")

    if fail_at == "construction":
        monkeypatch.setattr(comparison.selectors, "DefaultSelector", fail)
    else:
        monkeypatch.setattr(comparison.selectors.DefaultSelector, "register", fail)
    monkeypatch.setattr(comparison.subprocess, "Popen", spawn)

    command = [sys.executable, "-c", "import time; time.sleep(1)"]
    with pytest.raises(OSError, match="selector setup failed"):
        comparison.run_rss_worker(command, "test", None)
    assert len(processes) == 1
    assert processes[0].returncode == -signal.SIGKILL


def test_datafusion_rss_propagates_sampling_failure(benchmark, monkeypatch):
    pytest.importorskip("resource")
    pytest.importorskip("pyarrow")
    psutil = pytest.importorskip("psutil")
    import compare_phase_08_datafusion as comparison

    processes = []

    class BrokenSampler:
        def __init__(self, pid):
            processes.append(pid)
            self.sampled_baseline = False

        def memory_info(self):
            if self.sampled_baseline:
                raise OSError("RSS sampling failed")
            self.sampled_baseline = True
            return SimpleNamespace(rss=0)

    monkeypatch.setattr(comparison.psutil, "Process", BrokenSampler)
    script = "import time; print('READY', flush=True); input(); time.sleep(10)"
    with pytest.raises(OSError, match="RSS sampling failed"):
        comparison.run_rss_worker([sys.executable, "-c", script], "test", None)
    assert len(processes) == 1
    assert not psutil.pid_exists(processes[0])


def test_phase_05_records_runner_and_wheel_revisions_separately(benchmark, monkeypatch, tmp_path):
    import run_phase_05

    root = run_phase_05.ROOT
    published_name = "licanius-0.13.0-py3-none-any.whl"
    published_hash = "b" * 64
    (tmp_path / "wheel-manifest.json").write_text(json.dumps({
        "commit": "c" * 40, "distributions": {published_name: published_hash},
    }))
    candidate_commit = "a" * 40
    output = tmp_path / "evidence.json"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", [
        "run_phase_05.py", "--candidate-site", "candidate", "--candidate-wheel", "candidate.whl",
        "--candidate-commit", candidate_commit, "--published-site", "published",
        "--published-wheel", published_name, "--output", str(output),
    ])
    monkeypatch.setattr(
        run_phase_05,
        "check_artifact",
        lambda site, wheel: {
            "distributions": {
                "licanius": {
                    "filename": wheel.name,
                    "sha256": published_hash if site.name == "published" else "candidate-hash",
                }
            },
        },
    )
    monkeypatch.setattr(run_phase_05, "cases", lambda groups: [("test", ("candidate",))])
    monkeypatch.setattr(run_phase_05, "parent_run", lambda *args, **kwargs: {})
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "test")
    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace(virtual_memory=lambda: SimpleNamespace(total=0)))

    def revision(command):
        if command == ["git", "-C", str(root), "rev-parse", "HEAD"]:
            return "runner-revision"
        return None

    monkeypatch.setattr(run_phase_05, "command_version", revision)
    run_phase_05.main()
    evidence = json.loads(output.read_text())
    assert evidence["runner_commit"] == "runner-revision"
    assert evidence["runner_cargo_lock_sha256"] == run_phase_05.file_sha256(root / "Cargo.lock")
    assert evidence["artifacts"]["candidate"]["source_commit"] == candidate_commit


@pytest.mark.parametrize("package_matches", [False, True], ids=["python-package", "native-extension"])
def test_worker_rejects_a_preloaded_install(benchmark, monkeypatch, tmp_path, package_matches):
    previous_cache = sys.pycache_prefix
    previous_write = sys.dont_write_bytecode
    if package_matches:
        monkeypatch.setattr(licanius, "__file__", str(tmp_path / "licanius" / "__init__.py"))
    module = "licanius_arrow._arrow_native" if package_matches else "licanius"
    if package_matches:
        import licanius_api
        import licanius_arrow

        for package in (licanius_api, licanius_arrow):
            monkeypatch.setattr(package, "__file__", str(tmp_path / package.__name__ / "__init__.py"))
    with pytest.raises(RuntimeError, match=f"expected {module} in"):
        benchmark.worker(Namespace(package_path=str(tmp_path)))
    assert sys.pycache_prefix == previous_cache
    assert sys.dont_write_bytecode == previous_write


def test_worker_reads_verified_source_with_an_empty_bytecode_cache(benchmark, monkeypatch, tmp_path):
    package = tmp_path / "licanius"
    monkeypatch.setattr(licanius, "__file__", str(package / "__init__.py"))
    import licanius_api
    import licanius_arrow
    from licanius_arrow import _arrow_native

    for package in (licanius_api, licanius_arrow):
        monkeypatch.setattr(package, "__file__", str(tmp_path / package.__name__ / "__init__.py"))
    monkeypatch.setattr(
        _arrow_native, "__file__", str(tmp_path / "licanius_arrow" / benchmark.NATIVE_MODULE_FILES[0])
    )
    previous_cache = sys.pycache_prefix

    class ReachedPreparation(Exception):
        pass

    def prepare_case(scenario, engine):
        assert sys.pycache_prefix != previous_cache
        assert not list(Path(sys.pycache_prefix).iterdir())
        assert sys.dont_write_bytecode
        raise ReachedPreparation

    args = Namespace(package_path=str(tmp_path), scenario="fixture", engine="candidate")
    with pytest.raises(ReachedPreparation):
        benchmark.worker(args, prepare_case)


def test_wheel_check_rejects_an_extra_native_module(benchmark, tmp_path):
    shadow, expected = benchmark.NATIVE_MODULE_FILES[:2]
    package = tmp_path / "site" / "licanius"
    package.mkdir(parents=True)
    (package / expected).write_bytes(b"packaged extension")
    (package / shadow).write_bytes(b"extension from a different build")
    wheel = tmp_path / "test.whl"
    with ZipFile(wheel, "w") as archive:
        archive.write(package / expected, f"licanius/{expected}")

    with pytest.raises(ValueError, match="contains a package path absent from"):
        check_artifact(package.parent, wheel)


@pytest.mark.parametrize(
    "extra",
    ["_bridge/__init__.py", "_bridge.pyc", "__pycache__/unrelated.cpython-311.pyc"],
)
def test_wheel_check_rejects_extra_files_in_the_package(benchmark, tmp_path, extra):
    package = tmp_path / "site" / "licanius"
    package.mkdir(parents=True)
    source = package / "_bridge.py"
    source.write_text("status = 'from wheel'\n", encoding="utf-8")
    wheel = tmp_path / "test.whl"
    with ZipFile(wheel, "w") as archive:
        archive.write(source, "licanius/_bridge.py")

    cache = Path(cache_from_source(str(source)))
    cache.parent.mkdir(exist_ok=True)
    cache.touch()
    assert check_artifact(package.parent, wheel)["filename"] == "test.whl"

    stale = package / extra
    stale.parent.mkdir(exist_ok=True)
    stale.touch()
    with pytest.raises(ValueError, match="contains a package path absent from"):
        check_artifact(package.parent, wheel)


@pytest.mark.parametrize(
    ("known_baseline", "same_artifact", "message"),
    [
        (False, True, "baseline does not match the coordinated wheel manifest"),
        (True, True, "candidate and published baseline must be different wheels"),
        (True, False, None),
    ],
    ids=["local-build-as-baseline", "published-wheel-as-both", "verified-pair"],
)
def test_phase04_cli_checks_published_baseline(
    benchmark, monkeypatch, tmp_path, capsys, known_baseline, same_artifact, message,
):
    import run_phase_04

    filename = "licanius-0.13.0-py3-none-any.whl"
    published = "b" * 64
    (tmp_path / "wheel-manifest.json").write_text(json.dumps({
        "commit": "c" * 40, "distributions": {filename: published},
    }))
    local = "a" * 64
    artifacts = {
        "published": published if known_baseline else local,
        "candidate": published if known_baseline and same_artifact else local,
    }

    def check_artifact(site, wheel):
        assert wheel.name == filename
        return {"distributions": {"licanius": {"filename": wheel.name, "sha256": artifacts[site.name]}}}

    class ReadyToRun(Exception):
        pass

    def cases(*args):
        if message is not None:
            pytest.fail("unverified wheel pair was accepted")
        raise ReadyToRun

    monkeypatch.setattr(run_phase_04, "check_artifact", check_artifact)
    monkeypatch.setattr(run_phase_04, "cases", cases)
    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace())
    args = ["run_phase_04.py", "--output", str(tmp_path / "output.json")]
    for variant in artifacts:
        args.extend((f"--{variant}-site", variant, f"--{variant}-wheel", str(tmp_path / filename)))
    monkeypatch.setattr(sys, "argv", args)

    if message is None:
        with pytest.raises(ReadyToRun):
            run_phase_04.main()
    else:
        with pytest.raises(SystemExit) as error:
            run_phase_04.main()
        assert error.value.code == 2
        assert message in capsys.readouterr().err


@pytest.mark.parametrize("matching", [True, False], ids=["matching", "different-final-chunk"])
def test_wheel_check_compares_contents_across_chunks(benchmark, tmp_path, matching):
    package = tmp_path / "site" / "licanius"
    package.mkdir(parents=True)
    payload = b"a" * (128 * 1024) + b"original"
    installed = payload if matching else b"a" * (128 * 1024) + b"modified"
    (package / "data.bin").write_bytes(installed)
    wheel = tmp_path / "test.whl"
    with ZipFile(wheel, "w") as archive:
        archive.writestr("licanius/data.bin", payload)

    if matching:
        assert check_artifact(package.parent, wheel)["filename"] == "test.whl"
    else:
        with pytest.raises(ValueError, match="differs from"):
            check_artifact(package.parent, wheel)


@pytest.mark.parametrize("scheme", ["purelib", "platlib"])
def test_wheel_check_compares_relocated_package_files(benchmark, tmp_path, scheme):
    package = tmp_path / "site" / "licanius"
    package.mkdir(parents=True)
    (package / "__init__.py").write_bytes(b"")
    installed = package / "data.bin"
    installed.write_bytes(b"original fixture")
    wheel = tmp_path / "test.whl"
    with ZipFile(wheel, "w") as archive:
        archive.writestr("licanius/__init__.py", b"")
        archive.writestr(f"licanius-0.0.0.data/{scheme}/licanius/data.bin", b"original fixture")

    assert check_artifact(package.parent, wheel)["filename"] == "test.whl"
    installed.write_bytes(b"modified fixture")
    with pytest.raises(ValueError, match="differs from.*data[.]bin"):
        check_artifact(package.parent, wheel)


def test_wheel_check_rejects_duplicate_installed_paths(benchmark, tmp_path):
    package = tmp_path / "site" / "licanius"
    package.mkdir(parents=True)
    (package / "data.bin").write_bytes(b"fixture")
    wheel = tmp_path / "test.whl"
    with ZipFile(wheel, "w") as archive:
        archive.writestr("licanius/data.bin", b"fixture")
        archive.writestr("licanius-0.0.0.data/platlib/licanius/data.bin", b"fixture")

    with pytest.raises(ValueError, match="duplicate installed wheel member path.*licanius/data[.]bin"):
        check_artifact(package.parent, wheel)


def test_wheel_check_detects_relocated_native_module(benchmark, tmp_path):
    package = tmp_path / "site" / "licanius"
    package.mkdir(parents=True)
    extension = benchmark.NATIVE_MODULE_FILES[0]
    (package / extension).write_bytes(b"packaged extension")
    wheel = tmp_path / "test.whl"
    with ZipFile(wheel, "w") as archive:
        archive.writestr(f"licanius-0.0.0.data/platlib/licanius/{extension}", b"packaged extension")

    assert check_artifact(package.parent, wheel)["filename"] == "test.whl"


def test_wheel_check_rejects_package_files_in_another_install_scheme(benchmark, tmp_path):
    package = tmp_path / "site" / "licanius"
    package.mkdir(parents=True)
    (package / "__init__.py").write_bytes(b"")
    wheel = tmp_path / "test.whl"
    with ZipFile(wheel, "w") as archive:
        archive.writestr("licanius/__init__.py", b"")
        archive.writestr("licanius-0.0.0.data/data/licanius/fixture.bin", b"fixture")

    with pytest.raises(ValueError, match="installation scheme outside the supplied site"):
        check_artifact(package.parent, wheel)


def test_wheel_check_rejects_a_member_outside_the_site(benchmark, tmp_path):
    package = tmp_path / "site" / "licanius"
    package.mkdir(parents=True)
    (tmp_path / "outside.bin").write_bytes(b"fixture")
    wheel = tmp_path / "test.whl"
    with ZipFile(wheel, "w") as archive:
        archive.writestr("licanius/../../outside.bin", b"fixture")

    with pytest.raises(ValueError, match="invalid wheel member path"):
        check_artifact(package.parent, wheel)


@pytest.mark.parametrize("prefix", ["", "licanius-0.0.0.data/purelib/"], ids=["root", "relocated"])
def test_wheel_check_rejects_a_symlink_outside_the_site(benchmark, tmp_path, prefix):
    package = tmp_path / "site" / "licanius"
    package.mkdir(parents=True)
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"fixture")
    try:
        (package / "data.bin").symlink_to(outside)
    except OSError as error:
        if getattr(error, "winerror", None) != 1314:
            raise
        pytest.skip("Windows runner does not grant permission to create symlinks")
    wheel = tmp_path / "test.whl"
    with ZipFile(wheel, "w") as archive:
        archive.writestr(f"{prefix}licanius/data.bin", b"fixture")

    with pytest.raises(ValueError, match="resolves outside the installation"):
        check_artifact(package.parent, wheel)


@pytest.mark.parametrize(
    ("scenario", "engine"),
    [
        ("rows:100:valid:100", "typo-engine"),
        ("arrow:100:valid:100", "pyarrow"),
        ("arrow:100:unknown:100", "candidate-1"),
        ("rows:100:valid:100", "candidate-4"),
        ("width:100:0:range", "candidate-1"),
    ],
)
def test_refactor_cli_rejects_invalid_cases_before_opening_wheels(benchmark, monkeypatch, tmp_path, scenario, engine):
    import run_refactor_comparison

    def unexpected_artifact(*args):
        pytest.fail("invalid benchmark cases should be rejected before checking wheels")

    monkeypatch.setattr(run_refactor_comparison, "check_artifact", unexpected_artifact)
    output = tmp_path / "evidence.json"
    args = ["run_refactor_comparison.py", "--output", str(output)]
    for build in ("baseline", "candidate"):
        args.extend((f"--{build}-wheel", "missing.whl", f"--{build}-site", "missing", f"--{build}-commit", "test"))
    monkeypatch.setattr(sys, "argv", [*args, "--case", scenario, engine])

    with pytest.raises(SystemExit) as error:
        run_refactor_comparison.main()
    assert error.value.code == 2
    assert not output.exists()


def test_optimized_worker_still_checks_reports_and_waits_for_start(benchmark):
    code = r"""
import io
import sys
from argparse import Namespace
from contextlib import nullcontext
from hashlib import sha256
from types import SimpleNamespace

sys.path.insert(0, sys.argv[1])
from run_phase_03 import report_verifier, worker
import run_phase_03

report = SimpleNamespace(rows_examined=1, error_count=7, valid=False, truncated=True,
                         errors=(), capacities=(), managed_bytes=0)
try:
    report_verifier(1, {}, [], 1, ("x",), False)(report)
except RuntimeError:
    pass
else:
    sys.exit("optimized verifier accepted the wrong error count")

def unexpected_call():
    sys.exit("optimized worker started timing without START")

run_phase_03.prepare = lambda *args: (unexpected_call, None, {"rows": 1}, None)
sys.stdin = io.StringIO("STOP\n")
try:
    worker(Namespace(package_path=None, scenario="rows:1:valid:1",
                     engine="candidate-1", warmups=0, repetitions=1))
except RuntimeError as error:
    if "did not release" not in str(error):
        raise
else:
    sys.exit("optimized worker accepted an invalid start command")
"""
    subprocess.run([sys.executable, "-O", "-c", code, str(Path(benchmark.__file__).parent)], check=True)


def test_concurrent_worker_records_timings_outside_verification(benchmark, monkeypatch, capsys):
    report_fields = {"error_count": 1, "second_call": {"error_count": 1}}

    def verify(pair):
        return {**report_fields, "individual_ns": pair}

    monkeypatch.setattr(benchmark, "prepare", lambda *args: (lambda: [10, 20], verify, {"rows": 1}, None))
    monkeypatch.setattr(sys, "stdin", StringIO("START\n"))
    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace(
        Process=lambda: SimpleNamespace(memory_info=lambda: SimpleNamespace(peak_wset=1024)),
    ))
    benchmark.worker(Namespace(package_path=None, scenario="arrow:1:valid:1",
                               engine="candidate-4-concurrent", warmups=0, repetitions=2))
    result = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert result["verification"] == report_fields
    assert result["concurrent_individual_ns"] == [[10, 20], [10, 20]]

def test_first_call_rss_excludes_verification(benchmark, monkeypatch, capsys):
    events = []
    input_lines = iter(("START", "VERIFY"))

    def reply():
        command = next(input_lines)
        if command == "VERIFY":
            assert capsys.readouterr().out.splitlines()[-1] == "MEASURED"
            events.append("sampling stopped")
        return command

    def call():
        events.append("compile")
        return object()

    def high_water_mark():
        events.append("read peak")
        return 4096

    def verify(schema):
        assert schema is not None
        events.append("verify")
        return {"valid": True}

    monkeypatch.setattr(benchmark, "_rss_hwm", high_water_mark)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(readline=reply))
    args = Namespace(package_path=None, scenario="compile:2", engine="candidate",
                     warmups=0, repetitions=1, sample_before_verification=True)
    benchmark.worker(args, lambda *_: (call, verify, {"rows": 0}, None), verify_every_call=True)
    result = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert events == ["read peak", "compile", "read peak", "sampling stopped", "verify"]
    assert result["rss_hwm_bytes"] == 4096
    assert result["verification"] == {"valid": True}


def test_optimized_phase_05_worker_rejects_incorrect_results(benchmark):
    pytest.importorskip("numpy")
    pytest.importorskip("pyarrow")
    code = """
import sys
from types import SimpleNamespace

sys.path.insert(0, sys.argv[1])
import licanius as lc
from run_phase_05 import compile_schema, prepare

for scenario, engine, bad_result, message in (
    ("text:100:unicode:sparse:32:100:1:combined", "pyarrow", ({}, []),
     "PyArrow result differs"),
    ("records:10:ascii:sparse:32:100:1:output", "candidate", None,
     "normalized record differs"),
    ("compile:2", "candidate", compile_schema((lc.OneOf("other"),), 32),
     "compiled schema rejected"),
):
    call, verify, _, _ = prepare(scenario, engine)
    if bad_result is None:
        report, output = call()
        output[0]["number"] = -1
        bad_result = report, output
    try:
        verify(bad_result)
    except RuntimeError as error:
        if message not in str(error):
            raise
    else:
        sys.exit(f"optimized worker accepted an incorrect result for {scenario}")
"""
    subprocess.run(
        [sys.executable, "-O", "-c", code, str(Path(benchmark.__file__).parent)],
        check=True,
    )


@pytest.mark.parametrize(("attribute", "value"), [
    ("valid", True), ("truncated", False), ("failure_summary", ()),
    ("field", "wrong"), ("path_truncated", True), ("component", "days"),
])
def test_phase_081_inherited_control_rejects_malformed_report(benchmark, monkeypatch, attribute, value):
    pytest.importorskip("resource")
    import run_phase_081

    issue = SimpleNamespace(row=1, field_index=0, field="posted", code="lower_bound",
                            path=(), path_truncated=False, component=None)
    report = SimpleNamespace(rows_examined=101, error_count=101, errors=[issue] + [
        SimpleNamespace(**(vars(issue) | {"row": row})) for row in range(2, 101)
    ],
                             valid=False, truncated=True, failure_summary=None)
    expected = (101, 101, [[row, 0, "lower_bound", [], None] for row in range(1, 101)])
    monkeypatch.setattr(
        run_phase_081.phase08, "prepare_case",
        lambda name, *, workspace: (lambda: report, expected, 0),
    )
    call, check, *_ = run_phase_081.prepare("ledger-python", 1_000_000)
    check(call())
    setattr(issue if hasattr(issue, attribute) else report, attribute, value)
    with pytest.raises(RuntimeError, match="ledger-python"):
        check(call())


@pytest.mark.parametrize(("key", "value"), [
    ("workspace_estimate_bytes", 11),
    ("workspace_estimate_categories", {"report": 6, "scratch": 4}),
    ("capacities", {"report": 6, "scratch": 4}),
    ("effective_workers", 2),
    ("managed_bytes", 11),
    ("managed_bytes", 0),
])
def test_phase_081_rejects_workspace_mismatch(benchmark, key, value):
    pytest.importorskip("resource")
    import run_phase_081

    baseline = {
        "workspace_estimate_bytes": 10,
        "workspace_estimate_categories": {"report": 5, "scratch": 5},
        "capacities": {"report": 5, "scratch": 5},
        "effective_workers": 1,
        "managed_bytes": 10,
    }
    run_phase_081.check_workspace("ledger-python", "candidate", baseline.copy(), baseline)
    with pytest.raises(RuntimeError, match="ledger-python candidate"):
        run_phase_081.check_workspace("ledger-python", "candidate", {**baseline, key: value}, baseline)


@pytest.mark.parametrize(("bad_index", "stage"), [
    (0, "first call"), (1, "warmup call 1"), (2, "warmup call 2"),
    (3, "timed call 1"), (7, "timed call 5"),
])
@pytest.mark.parametrize("change", [
    {"managed_bytes": 0},
    {"managed_bytes": 11, "capacities": (("report", 6), ("scratch", 5))},
    {"capacities": (("report", 4), ("scratch", 6))},
    {"effective_workers": 2},
])
def test_phase_081_worker_checks_each_workspace(benchmark, monkeypatch, bad_index, stage, change):
    pytest.importorskip("resource")
    import run_phase_081 as runner

    fields = {"errors": (), "managed_bytes": 10, "capacities": (("report", 5), ("scratch", 5)),
              "effective_workers": 1}
    def report(values):
        return SimpleNamespace(
            errors=values["errors"],
            workspace=SimpleNamespace(managed_bytes=values["managed_bytes"], categories=values["capacities"]),
            execution=SimpleNamespace(effective_workers=values["effective_workers"]),
        )
    first = report(fields)
    reports = [first] * 8
    reports[bad_index] = report(fields | change)
    calls = iter(reports)
    monkeypatch.setattr(runner, "use_verified_installation", lambda package: nullcontext())
    monkeypatch.setattr(runner, "prepare", lambda *args: (calls.__next__, lambda report: None, (), {}))
    monkeypatch.setattr(sys, "stdin", StringIO("start\ncontinue\n"))
    # An internally consistent first report becomes the reference. The first
    # warmup then exposes the difference, before the parent compares wheels.
    if bad_index == 0 and change != {"managed_bytes": 0}:
        stage = "warmup call 1"
    with pytest.raises(RuntimeError, match=stage):
        runner.worker("ledger-python", 5, 1, None)
