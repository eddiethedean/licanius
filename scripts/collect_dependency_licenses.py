#!/usr/bin/env python3
"""Copy locked Rust dependency license and notice files into the project."""

from __future__ import annotations

import json
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LICENSE_DIR = ROOT / "LICENSES" / "third_party"
NOTICE_FILE = ROOT / "LICENSES" / "THIRD-PARTY-NOTICES.md"


# These exact Cargo archives omit the license from the upstream repository.
# See dependency_licenses/README.md for the source revisions.
UPSTREAM_LICENSES = {
    ("flatbuffers", "25.12.19"): "flatbuffers-25.12.19-LICENSE",
    ("napi", "3.16.3"): "napi-rs-7c3a649-LICENSE",
    ("napi-build", "2.7.0"): "napi-rs-7c3a649-LICENSE",
    ("napi-derive", "3.7.2"): "napi-rs-7c3a649-LICENSE",
    ("napi-derive-backend", "8.0.0"): "napi-rs-7c3a649-LICENSE",
    ("napi-sys", "3.4.1"): "napi-rs-7c3a649-LICENSE",
}


def selected_license(expression: str) -> str:
    """Choose a compatible SPDX option for each locked dependency."""
    if "Unicode-3.0" in expression:
        return "MIT AND Unicode-3.0"
    if "Apache-2.0 WITH LLVM-exception" in expression:
        return "Apache-2.0 WITH LLVM-exception"
    if "Apache-2.0 AND MIT" in expression or "MIT AND Apache-2.0" in expression:
        return "Apache-2.0 AND MIT"
    if "CC0-1.0" in expression:
        return "CC0-1.0"
    if "MIT" in expression:
        # When upstream provides an OR choice, prefer MIT. The sole slash
        # expression in this lockfile (version_check) is also dual licensed.
        return "MIT"
    return expression


def main() -> None:
    metadata = subprocess.run(
        ["cargo", "metadata", "--format-version", "1", "--locked"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    packages = json.loads(metadata.stdout)["packages"]
    registry_packages = sorted(
        (package for package in packages if (package.get("source") or "").startswith("registry+")),
        key=lambda package: (package["name"], package["version"]),
    )

    lock = LICENSE_DIR.parent / ".license-refresh"
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        lock.mkdir()
    except FileExistsError:
        raise SystemExit(f"License refresh is blocked by {lock}") from None

    staging = None
    retain_staging = False
    try:
        staging = Path(tempfile.mkdtemp(prefix=".license-refresh-", dir=ROOT))
        staged_licenses = staging / LICENSE_DIR.name
        staged_notice = staging / NOTICE_FILE.name
        previous_licenses = staging / "previous"
        _write_bundle(registry_packages, staged_licenses, staged_notice)
        try:
            if LICENSE_DIR.exists():
                LICENSE_DIR.rename(previous_licenses)
            staged_licenses.rename(LICENSE_DIR)
            staged_notice.replace(NOTICE_FILE)
        except BaseException:
            # The notice replacement commits the new bundle. Before that, restore the files
            # referenced by the previous notice. Keep recovery files if restoration fails.
            retain_staging = True
            if staged_notice.exists():
                if not staged_licenses.exists():
                    LICENSE_DIR.rename(staged_licenses)
                if previous_licenses.exists():
                    previous_licenses.rename(LICENSE_DIR)
            retain_staging = False
            raise
    finally:
        if retain_staging:
            print(f"License rollback failed. Recovery files are at {staging}.", file=sys.stderr)
        else:
            lock.rmdir()
            if staging is not None:
                try:
                    shutil.rmtree(staging)
                except OSError as error:
                    print(f"Could not remove license refresh files at {staging}: {error}", file=sys.stderr)

    print(f"Copied license/notice files for {len(registry_packages)} locked registry packages.")


def _write_bundle(registry_packages: list[dict], license_dir: Path, notice_file: Path) -> None:
    license_dir.mkdir()
    rows: list[tuple[str, str, str, str, list[str]]] = []

    for package in registry_packages:
        source_dir = Path(package["manifest_path"]).parent
        package_files = sorted(
            path
            for path in source_dir.iterdir()
            if path.is_file()
            and (
                path.name.lower().startswith("license")
                or path.name.lower().startswith("notice")
                or (package["name"] == "r-efi" and path.name == "AUTHORS")
            )
        )
        if not package_files:
            upstream = UPSTREAM_LICENSES.get((package["name"], package["version"]))
            if upstream is not None:
                package_files = [Path(__file__).with_name("dependency_licenses") / upstream]
            else:
                raise SystemExit(
                    f"No upstream license or notice file found for {package['name']} {package['version']}"
                )

        copied: list[str] = []
        for source in package_files:
            content = source.read_bytes()
            digest = hashlib.sha256(content).hexdigest()
            filename = f"{digest[:16]}-{source.name}"
            target = license_dir / filename
            if target.exists():
                if target.read_bytes() != content:
                    raise SystemExit(f"License hash collision at {target}")
            else:
                target.write_bytes(content)
            copied.append(target.relative_to(notice_file.parent).as_posix())

        expression = package.get("license") or "UNSPECIFIED"
        rows.append(
            (
                package["name"],
                package["version"],
                expression,
                selected_license(expression),
                copied,
            )
        )

    lines = [
        "# Third-party license and notice inventory",
        "",
        "Generated from the locked Cargo dependency graph by `scripts/collect_dependency_licenses.py`.",
        "Upstream license and notice files are stored by content hash in the adjacent third_party directory.",
        "For SPDX expressions with alternatives, this project selects MIT when available; mandatory `AND` terms are retained.",
        "Regenerate this inventory when `Cargo.lock` changes.",
        "",
        "| Crate | Version | Cargo license expression | Selected option | Included upstream files |",
        "|---|---:|---|---|---|",
    ]
    for name, version, expression, selection, files in rows:
        file_links = ", ".join(f"[`{Path(file).name}`]({file})" for file in files)
        lines.append(
            f"| `{name}` | `{version}` | `{expression}` | `{selection}` | {file_links} |"
        )
    notice_file.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
