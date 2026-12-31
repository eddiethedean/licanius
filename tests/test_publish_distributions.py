import json

import pytest

from scripts import publish_distributions as publisher


def test_resume_uploads_only_missing_files_in_dependency_order(monkeypatch, tmp_path):
    version = "0.14.0"
    inventory = {}
    for project in publisher.ORDER:
        if project in publisher.CRATES:
            inventory[project] = {f"{project}-{version}.crate": {"kind": "crate", "sha256": project}}
        else:
            inventory[project] = {
                f"{project}-{version}.whl": {"kind": "wheel", "sha256": project},
                f"{project}-{version}.tar.gz": {"kind": "sdist", "sha256": project},
            }

    existing = {f"licanius-engine-{version}.crate", f"licanius-api-{version}.tar.gz"}
    uploads = []
    verified = []

    def uploaded(path):
        uploads.append(path.name)

    def crate_url(project, version, digest):
        filename = f"{project}-{version}.crate"
        return filename if filename in uploads else None

    def pypi_urls(project, version, files):
        return {filename: filename for filename in files if filename in uploads}

    monkeypatch.setattr(publisher, "upload_crate", lambda token, metadata, path: uploaded(path))
    monkeypatch.setattr(publisher, "upload_python", uploaded)
    monkeypatch.setattr(publisher, "crate_url", crate_url)
    monkeypatch.setattr(publisher, "pypi_urls", pypi_urls)
    monkeypatch.setattr(publisher, "verify_download", lambda url, digest, filename: verified.append(filename))

    metadata = dict.fromkeys(publisher.CRATES)
    publisher.publish(tmp_path, version, inventory, metadata, existing, "test-token")

    assert uploads == verified == [
        "licanius-core-0.14.0.crate",
        "licanius-pyo3-0.14.0.crate",
        "licanius-api-0.14.0.whl",
        "licanius-records-0.14.0.tar.gz",
        "licanius-records-0.14.0.whl",
        "licanius-columns-0.14.0.tar.gz",
        "licanius-columns-0.14.0.whl",
        "licanius-json-0.14.0.tar.gz",
        "licanius-json-0.14.0.whl",
        "licanius-arrow-0.14.0.tar.gz",
        "licanius-arrow-0.14.0.whl",
        "licanius-csv-0.14.0.tar.gz",
        "licanius-csv-0.14.0.whl",
        "licanius-0.14.0.tar.gz",
        "licanius-0.14.0.whl",
    ]


def test_reconciliation_rejects_a_different_public_checksum(monkeypatch):
    project = "licanius-columns"
    filename = "licanius_columns-0.14.0-cp311-abi3-win_arm64.whl"
    expected = {project: {filename: {"sha256": "approved"}}}
    response = {
        "info": {"name": "licanius.columns", "version": "0.14.0"},
        "urls": [{
            "filename": filename,
            "yanked": False,
            "digests": {"sha256": "other"},
            "url": f"https://files.pythonhosted.org/{filename}",
        }],
    }
    monkeypatch.setattr(publisher, "fetch", lambda url: json.dumps(response).encode())

    with pytest.raises(ValueError, match="Public PyPI index hash differs"):
        publisher.reconcile("0.14.0", expected)


def test_reconciliation_downloads_and_checks_existing_cargo_archive(monkeypatch):
    project = "licanius-core"
    filename = "licanius-core-0.14.0.crate"
    approved = publisher.sha256(b"approved").hexdigest()
    index_url = f"https://index.crates.io/li/ca/{project}"
    public_files = {
        index_url: json.dumps({"vers": "0.14.0", "cksum": approved}).encode(),
        f"https://static.crates.io/crates/{project}/{filename}": b"incorrect archive",
    }
    monkeypatch.setattr(publisher, "fetch", public_files.__getitem__)

    with pytest.raises(ValueError, match="Public download differs"):
        publisher.reconcile("0.14.0", {project: {filename: {"sha256": approved}}})


def test_final_verification_retries_a_stale_registry_index(monkeypatch):
    inventory = {"licanius": {"licanius-0.14.0.tar.gz": {}, "licanius-0.14.0-py3-none-any.whl": {}}}
    snapshots = iter([
        {"licanius-0.14.0.tar.gz"},
        {"licanius-0.14.0.tar.gz", "licanius-0.14.0-py3-none-any.whl"},
    ])
    waits = []
    monkeypatch.setattr(publisher, "reconcile", lambda version, inventory: next(snapshots))
    monkeypatch.setattr(publisher.time, "sleep", waits.append)
    publisher.verify_publication("0.14.0", inventory)
    assert waits == [5]
