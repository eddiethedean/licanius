#!/usr/bin/env python3
"""Copy locked Rust dependency license and notice files into the project."""

from __future__ import annotations

import json
import hashlib
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LICENSE_DIR = ROOT / "LICENSES" / "third_party"
NOTICE_FILE = ROOT / "LICENSES" / "THIRD-PARTY-NOTICES.md"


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

    if LICENSE_DIR.exists():
        shutil.rmtree(LICENSE_DIR)
    LICENSE_DIR.mkdir(parents=True)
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
            raise SystemExit(
                f"No upstream license or notice file found for {package['name']} {package['version']}"
            )

        copied: list[str] = []
        for source in package_files:
            content = source.read_bytes()
            digest = hashlib.sha256(content).hexdigest()
            target = LICENSE_DIR / f"{digest[:16]}-{source.name}"
            if target.exists() and target.read_bytes() != content:
                raise SystemExit(f"License hash collision at {target}")
            if not target.exists():
                target.write_bytes(content)
            copied.append(target.relative_to(ROOT).as_posix())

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
        "Each dependency's upstream license and notice files are copied into the adjacent crate/version directory.",
        "For SPDX expressions with alternatives, this project selects MIT when available; mandatory `AND` terms are retained.",
        "The inventory is for the 0.1 release graph and must be regenerated when `Cargo.lock` changes.",
        "",
        "| Crate | Version | Cargo license expression | Selected option | Included upstream files |",
        "|---|---:|---|---|---|",
    ]
    for name, version, expression, selection, files in rows:
        file_links = ", ".join(f"[`{Path(file).name}`]({file})" for file in files)
        lines.append(
            f"| `{name}` | `{version}` | `{expression}` | `{selection}` | {file_links} |"
        )
    NOTICE_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Copied license/notice files for {len(registry_packages)} locked registry packages.")


if __name__ == "__main__":
    main()
