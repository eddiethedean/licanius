"""Verify installed benchmark wheels and select the checked package in each worker."""

from contextlib import contextmanager
from email.parser import BytesHeaderParser
import hashlib
from importlib import import_module
from importlib.machinery import EXTENSION_SUFFIXES, PathFinder
from importlib.util import source_from_cache
import os
from pathlib import Path
from shutil import copyfile, copytree, ignore_patterns
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo

NATIVE_MODULE_FILES = tuple(f"_native{suffix}" for suffix in EXTENSION_SUFFIXES)


def digest_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _matches_wheel_member(archive: ZipFile, member: ZipInfo, path: Path) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as installed, archive.open(member) as packaged:
        if os.fstat(installed.fileno()).st_size != member.file_size:
            return False
        while chunk := packaged.read(64 * 1024):
            if installed.read(len(chunk)) != chunk:
                return False
        return not installed.read(1)


def _check_package_paths(site_root: Path, wheel: Path, files: set[str], package: str) -> None:
    package_root = site_root / package
    if package_root.is_symlink():
        raise ValueError(f"{package_root} must be a package directory inside the installation")
    directories = [package_root]
    while directories:
        for path in directories.pop().iterdir():
            relative = path.relative_to(site_root)
            if path.is_dir() and not path.is_symlink():
                directories.append(path)
                continue
            if relative.as_posix() in files:
                continue
            # Pip creates bytecode caches for Python sources during installation.
            if path.suffix == ".pyc" and path.is_file() and not path.is_symlink():
                try:
                    source = source_from_cache(str(relative))
                except ValueError:
                    pass
                else:
                    if Path(source).as_posix() in files:
                        continue
            raise ValueError(f"{site_root} contains a package path absent from {wheel}: {relative.as_posix()!r}")


def check_artifact(site, wheel, *, package="licanius"):
    site_root = site.resolve()
    files = set()
    with ZipFile(wheel) as archive:
        for member in archive.infolist():
            if member.is_dir():
                continue
            name = member.orig_filename
            parts = name.split("/")
            if any(part in ("", ".", "..") for part in parts) or any(c in name for c in "\\:\0"):
                raise ValueError(f"invalid wheel member path: {name!r}")
            scheme = None
            if parts[0].endswith(".data"):
                if len(parts) < 3:
                    raise ValueError(f"invalid wheel relocation path: {name!r}")
                scheme = parts[1]
                parts = parts[2:]
            if len(parts) < 2 or parts[0] != package:
                continue
            # The supplied site covers the wheel root and both library schemes.
            if scheme not in (None, "purelib", "platlib"):
                raise ValueError(f"wheel member uses an installation scheme outside the supplied site: {name!r}")
            destination = "/".join(parts)
            if destination in files:
                raise ValueError(f"duplicate installed wheel member path: {destination!r}")
            installed = site_root.joinpath(*parts).resolve()
            if not installed.is_relative_to(site_root):
                raise ValueError(f"wheel member resolves outside the installation: {name!r}")
            if not _matches_wheel_member(archive, member, installed):
                raise ValueError(f"{site} differs from {wheel}: {name!r}")
            files.add(destination)
        if not files:
            raise ValueError(f"{site} differs from {wheel}")
    _check_package_paths(site_root, wheel, files, package)
    return {"filename": wheel.name, "sha256": digest_file(wheel)}


def copy_wheel_metadata(wheel: Path, snapshot: Path, package: str = "licanius") -> None:
    with ZipFile(wheel) as archive:
        paths = [
            path for path in archive.namelist()
            if path.startswith(f"{package}-") and path.endswith(".dist-info/METADATA")
            and path.count("/") == 1
        ]
        if len(paths) != 1:
            raise ValueError(f"the {package} wheel must contain exactly one METADATA file")
        path = paths[0]
        contents = archive.read(path)
    metadata = BytesHeaderParser().parsebytes(contents)
    versions = metadata.get_all("Version", [])
    if metadata.get_all("Name") != [package] or len(versions) != 1 or not versions[0].strip():
        raise ValueError(f"the wheel must declare {package} distribution metadata with a version")
    target = snapshot / path
    target.parent.mkdir()
    target.write_bytes(contents)


def snapshot_package(site: Path, wheel: Path, snapshot: Path, *, package="licanius"):
    """Copy an installed package after checking it against a private copy of its wheel."""
    wheel_dir = snapshot.parent / f"{package}-wheel"
    wheel_dir.mkdir(parents=True)
    copied_wheel = wheel_dir / wheel.name
    copyfile(wheel, copied_wheel)
    check_artifact(site, copied_wheel, package=package)
    copytree(site / package, snapshot / package, symlinks=True,
             ignore=ignore_patterns("__pycache__"))
    artifact = check_artifact(snapshot, copied_wheel, package=package)
    copy_wheel_metadata(copied_wheel, snapshot, package)
    return artifact


def snapshot_environment(snapshot: Path) -> dict[str, str]:
    """Run workers from a verified snapshot and a fresh bytecode cache path."""
    dependencies = os.environ.get("PYTHONPATH")
    return {
        **os.environ,
        "PYTHONPATH": os.pathsep.join((str(snapshot), dependencies)) if dependencies else str(snapshot),
        "PYTHONPYCACHEPREFIX": str(snapshot.parent / "bytecode"),
        "PYTHONDONTWRITEBYTECODE": "1",
    }


@contextmanager
def use_verified_installation(site: Path, adapter="arrow"):
    """Select a wheel-checked installation before importing its Python and native modules."""
    expected = site.resolve() / "licanius"
    # Measure the verified sources even if a reused installation has stale bytecode.
    with TemporaryDirectory(prefix="licanius-benchmark-") as cache:
        previous_cache = sys.pycache_prefix
        previous_write = sys.dont_write_bytecode
        sys.pycache_prefix = cache
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(expected.parent))
        try:
            require_licanius_installation(site, adapter)
            yield
        finally:
            sys.path.remove(str(expected.parent))
            sys.pycache_prefix = previous_cache
            sys.dont_write_bytecode = previous_write


def _require_module(module, expected: Path, names):
    loaded_from = getattr(module, "__file__", None)
    if loaded_from is None or Path(loaded_from).resolve() not in {expected / name for name in names}:
        raise RuntimeError(f"expected {module.__name__} in {expected}, loaded from {loaded_from}")


def require_loaded_package(package, native, site: Path):
    """Check that imports came from the wheel snapshot before measuring."""
    expected = site.resolve() / package.__name__
    native_name = native.__name__.rsplit(".", 1)[-1]
    _require_module(package, expected, ("__init__.py",))
    _require_module(native, expected, tuple(f"{native_name}{suffix}" for suffix in EXTENSION_SUFFIXES))


def licanius_native_module(adapter):
    import licanius

    # Published comparison wheels before 0.12 use the combined namespace.
    loaded = getattr(licanius, "_native", None)
    if loaded is not None:
        return loaded
    if PathFinder.find_spec("licanius._native", licanius.__path__) is not None:
        return import_module("licanius._native")
    return import_module(f"licanius_{adapter}._{adapter}_native")


def require_licanius_installation(site: Path, adapter):
    import licanius

    _require_module(licanius, site.resolve() / "licanius", ("__init__.py",))
    native = licanius_native_module(adapter)
    package = import_module(native.__name__.rsplit(".", 1)[0])
    require_loaded_package(package, native, site)


def prepared_rule_bytes(schema):
    if hasattr(schema, "_wire"):
        # 0.13 keeps one lowered description per wire mode.
        from licanius_records._provider import _plan

        description = schema._wire(schema._preferred_mode).description
        return _plan(description, None).prepared_scalar_bytes
    if hasattr(schema, "_description"):
        from licanius_records import _plan

        return _plan(schema._description, None).prepared_scalar_bytes
    return schema._native_schema.prepared_scalar_bytes


def prepared_predicate_bytes(schema):
    """Retained predicate bytes for a compiled 0.13 schema, or 0 when absent."""
    if hasattr(schema, "_wire"):
        from licanius_records._provider import _plan

        description = schema._wire(schema._preferred_mode).description
        return _plan(description, None).prepared_predicate_bytes
    return getattr(schema._native_schema, "prepared_predicate_bytes", 0)


def snapshot_licanius(python, wheel: Path, snapshot: Path, *, site: Path | None = None):
    """Resolve the install with the same interpreter that will run the benchmark."""
    if site is None:
        origin = subprocess.check_output(
            [
                str(python), "-c",
                "from importlib.util import find_spec; print(find_spec('licanius').origin)",
            ],
            text=True,
        ).strip()
        site = Path(origin).parent.parent
    artifact = snapshot_package(site, wheel, snapshot)
    # Use the worker interpreter's extension suffixes when reporting the digest.
    native = Path(subprocess.check_output(
        [
            str(python), "-c",
            "import sys; from importlib.machinery import PathFinder; "
            "print(PathFinder.find_spec('licanius._native', [sys.argv[1]]).origin)",
            str(snapshot / "licanius"),
        ],
        text=True, env=snapshot_environment(snapshot),
    ).strip()).resolve()
    if native.parent != (snapshot / "licanius").resolve() or not native.is_file():
        raise ValueError(f"expected a native Licanius module in {snapshot}, resolved {native}")
    return {**artifact, "native_module_sha256": digest_file(native)}
