"""Export and verify the shared 14B contract from an installed candidate."""

from __future__ import annotations

import argparse
import inspect
import json
import tomllib
from hashlib import file_digest
from importlib.metadata import distribution
from pathlib import Path
from typing import Annotated

import licanius as lc
import pyarrow as pa


class Item(lc.ValidationModel):
    quantity: Annotated[int, lc.Gt(0)]


class Order(lc.ValidationModel):
    order_id: Annotated[lc.UInt64, lc.Eq(9007199254740993)]
    note: str | None
    items: list[Item]


def digest(path: Path) -> str:
    with path.open("rb") as contents:
        return file_digest(contents, "sha256").hexdigest()


def write_ipc(path: Path, schema: pa.Schema, groups: tuple[list[dict], ...]) -> None:
    with pa.OSFile(str(path), "wb") as output, pa.ipc.new_stream(output, schema) as writer:
        for rows in groups:
            writer.write_batch(pa.RecordBatch.from_pylist(rows, schema=schema))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    project = Path(__file__).resolve().parents[1] / "pyproject.toml"
    expected_version = tomllib.loads(project.read_text(encoding="utf-8"))["project"]["version"]
    if lc.__version__ != expected_version:
        raise SystemExit(f"expected installed {expected_version}, got {lc.__version__}")
    installed = {}
    for package in ("licanius", "licanius.api", "licanius.records", "licanius.columns", "licanius.arrow"):
        dist = distribution(package)
        if dist.version != expected_version:
            raise SystemExit(f"{package} has mismatched version {dist.version}")
        stem = package.replace(".", "_")
        wheels = sorted(args.wheel_dir.glob(f"{stem}-{expected_version}-*.whl"))
        if len(wheels) != 1:
            raise SystemExit(f"provide one candidate wheel for {package}")
        installed[package] = {"version": dist.version, "wheel": wheels[0].name, "sha256": digest(wheels[0])}

    # The Arrow layout and expected findings are authored independently of
    # schema export and validation.
    schema = pa.schema([
        pa.field("order_id", pa.uint64(), nullable=False),
        pa.field("note", pa.string()),
        pa.field("items", pa.list_(pa.field("item", pa.struct([
            pa.field("quantity", pa.int64(), nullable=False),
        ]), nullable=False)), nullable=False),
    ])
    n = 9007199254740993
    rows = [
        {"order_id": value, "note": None, "items": [{"quantity": quantity}]}
        for value, quantity in [(n, 1), (n - 1, 1), (n, 0), (n + 1, 1)]
    ]
    findings = [
        [1, ["order_id"], "not_equal"],
        [2, ["items", 0, "quantity"], "lower_bound"],
        [3, ["order_id"], "not_equal"],
    ]
    args.out.mkdir(parents=True, exist_ok=False)
    artifact = args.out / "order.contract.json"
    valid = args.out / "valid.arrow"
    invalid = args.out / "invalid.arrow"
    artifact.write_bytes(lc.export_contract(Order.compile()))
    write_ipc(valid, schema, (rows[:1],))
    write_ipc(invalid, schema, (rows[:2], rows[2:]))
    (args.out / "model.py").write_text(
        "from typing import Annotated\nimport licanius as lc\n\n"
        + inspect.getsource(Item) + "\n\n" + inspect.getsource(Order),
        encoding="utf-8",
    )
    loaded = lc.load_contract(artifact.read_bytes())
    if lc.export_contract(loaded) != artifact.read_bytes():
        raise SystemExit("contract bytes changed during a round trip")

    for path, data, expected in ((valid, rows[:1], []), (invalid, rows, findings)):
        columns = {key: [row[key] for row in data] for key in data[0]}
        for cap in (0, 1, 100, 101):
            options = lc.ValidationOptions(max_errors=cap)
            with pa.ipc.open_stream(str(path)) as stream:
                reports = (
                    lc.arrow.read(stream).validate(loaded, options=options),
                    lc.records.read(data).validate(loaded, options=options),
                    lc.columns.read(columns).validate(loaded, options=options),
                )
            for report in reports:
                actual = [[issue.row, list(issue.path), issue.code.value] for issue in report.errors]
                if report.error_count != len(expected) or actual != expected[:cap]:
                    raise SystemExit(f"{path.name}, cap {cap} produced {report!r}")

    manifest = {
        "artifact": {"path": artifact.name, "sha256": digest(artifact)},
        "exporter_version": lc.__version__,
        "wheels": installed,
        "cases": [
            {"path": valid.name, "sha256": digest(valid), "batches": [1], "findings": []},
            {"path": invalid.name, "sha256": digest(invalid), "batches": [2, 2], "findings": findings},
        ],
        "caps": [0, 1, 100, 101],
    }
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
