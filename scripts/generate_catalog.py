"""Generate the checked-in report enums, outcome lookup and payload layouts.

Usage: ``python scripts/generate_catalog.py`` rewrites
``api/licanius_api/_generated.py``. ``--check`` fails when the checked-in file
differs from a fresh generation. The catalog is checked completely before any
file is written.
"""

from __future__ import annotations

import argparse
import keyword
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "api" / "catalog" / "diagnostics.toml"
PAYLOADS = ROOT / "api" / "catalog" / "payloads.toml"
OUTPUT = ROOT / "api" / "licanius_api" / "_generated.py"

_SNAKE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
_OWNERS = ("field", "unbound")
_FIELD_TYPES = {
    "identifier": "str",
    "optional_path": "tuple[str | int, ...] | None",
    "optional_rule_id": "str | None",
    "u64": "int",
    "issues": "tuple[IssueData, ...]",
    "size": "int",
    "optional_size": "int | None",
    "capacities": "tuple[tuple[str, int], ...]",
    "workers": "int",
    "backends": "tuple[str, ...]",
    "optional_summary": "tuple[SummaryData, ...] | None",
    "failure_detail": "object",
    "optional_exception": "BaseException | None",
}
_RESERVED_PAYLOAD_FIELDS = {"operation", "stage", "status", "valid", "truncated", "kind"}


class CatalogError(ValueError):
    pass


def _member(value: object, where: str) -> str:
    if type(value) is not str or not _SNAKE.fullmatch(value):
        raise CatalogError(f"{where}: {value!r} is not lowercase ASCII snake case")
    name = value.upper()
    if not name.isidentifier() or keyword.iskeyword(name):
        raise CatalogError(f"{where}: {value!r} does not produce a valid member name")
    return name


def _nonempty_list(value: object, where: str) -> list[str]:
    if type(value) is not list or not value:
        raise CatalogError(f"{where} must be a nonempty list")
    if len(set(value)) != len(value):
        raise CatalogError(f"{where} contains a duplicate entry")
    return value


def load(catalog: Path = CATALOG, payloads: Path = PAYLOADS) -> dict[str, object]:
    data = tomllib.loads(catalog.read_text("utf-8"))
    report = data.get("report")
    if type(report) is not dict or set(report) != {"operations", "statuses", "stages"}:
        raise CatalogError("[report] must define operations, statuses and stages")
    operations = _nonempty_list(report["operations"], "report.operations")
    statuses = _nonempty_list(report["statuses"], "report.statuses")
    stages = _nonempty_list(report["stages"], "report.stages")
    scopes = data.get("scopes")
    if type(scopes) is not dict or not scopes:
        raise CatalogError("[scopes] must be a nonempty table")
    for scope, stage in scopes.items():
        if stage not in stages:
            raise CatalogError(f"scopes.{scope}: unknown stage {stage!r}")
    diagnostics = data.get("diagnostics")
    if type(diagnostics) is not dict or not diagnostics:
        raise CatalogError("[diagnostics] must be a nonempty table")

    # Each exact string belongs to one member across the five public classes.
    seen: dict[str, str] = {}
    classes = {
        "ValidationOperation": operations,
        "ValidationStatus": statuses,
        "ValidationStage": stages,
        "DiagnosticScope": list(scopes),
        "DiagnosticCode": list(diagnostics),
    }
    for class_name, values in classes.items():
        for value in values:
            where = f"{class_name}.{value}"
            _member(value, where)
            if value in seen:
                raise CatalogError(f"{value!r} is defined by both {seen[value]} and {where}")
            seen[value] = where

    outcomes = data.get("outcomes")
    if type(outcomes) is not dict or set(outcomes) != set(operations):
        raise CatalogError("[outcomes] needs exactly one table per operation")
    permitted: list[tuple[str, str, str | None]] = []
    for operation in operations:
        table = outcomes[operation]
        if type(table) is not dict or "unstaged" not in table:
            raise CatalogError(f"outcomes.{operation} needs an unstaged entry")
        for stage, results in table.items():
            if stage != "unstaged" and stage not in stages:
                raise CatalogError(f"outcomes.{operation}: unknown stage {stage!r}")
            results = _nonempty_list(results, f"outcomes.{operation}.{stage}")
            for status in results:
                if status not in statuses:
                    raise CatalogError(f"outcomes.{operation}.{stage}: unknown status {status!r}")
                if (stage == "unstaged") != (status == "unsupported"):
                    raise CatalogError(
                        f"outcomes.{operation}.{stage}: unsupported is the only unstaged result"
                    )
                permitted.append((operation, status, None if stage == "unstaged" else stage))
    used_statuses = {status for _, status, _ in permitted}
    used_stages = {stage for _, _, stage in permitted if stage is not None}
    if used_statuses != set(statuses) or used_stages != set(stages):
        raise CatalogError("[outcomes] must cover every declared status and stage")

    bits: dict[tuple[str, str], int] = {}
    owners_by_bit: dict[int, tuple[str, str]] = {}
    uses: list[tuple[str, str, str, str, str | None]] = []
    for code, definition in diagnostics.items():
        if type(definition) is not dict or set(definition) != {"bits", "uses"}:
            raise CatalogError(f"diagnostics.{code} needs bits and uses")
        declared = definition["bits"]
        if type(declared) is not dict or not declared or not set(declared) <= set(_OWNERS):
            raise CatalogError(f"diagnostics.{code}.bits must name field or unbound owners")
        for owner, bit in declared.items():
            if type(bit) is not int or not 0 <= bit <= 63:
                raise CatalogError(f"diagnostics.{code}.bits.{owner} must be within 0..63")
            if bit in owners_by_bit:
                raise CatalogError(f"bit {bit} is shared by {owners_by_bit[bit]} and {(code, owner)}")
            owners_by_bit[bit] = (code, owner)
            bits[code, owner] = bit
        entries = definition["uses"]
        if type(entries) is not list or not entries:
            raise CatalogError(f"diagnostics.{code}.uses must be a nonempty list")
        local: set[tuple[str, str]] = set()
        for entry in entries:
            if type(entry) is not dict or not {"scope", "owner", "message"} <= set(entry) or not set(entry) <= {
                "scope", "owner", "message", "recipe",
            }:
                raise CatalogError(f"diagnostics.{code}: malformed use {entry!r}")
            scope, owner, message = entry["scope"], entry["owner"], entry["message"]
            recipe = entry.get("recipe")
            if scope not in scopes:
                raise CatalogError(f"diagnostics.{code}: unknown scope {scope!r}")
            if owner not in declared:
                raise CatalogError(f"diagnostics.{code}: owner {owner!r} has no bit")
            if (scope, owner) in local:
                raise CatalogError(f"diagnostics.{code}: duplicate use {(scope, owner)!r}")
            if type(message) is not str or not message or "{" in message:
                raise CatalogError(f"diagnostics.{code}: messages are fixed text")
            if recipe is not None and type(recipe) is not str:
                raise CatalogError(f"diagnostics.{code}: recipe must be a name")
            local.add((scope, owner))
            uses.append((code, scope, owner, message, recipe))
        if {owner for _, owner in local} != set(declared):
            raise CatalogError(f"diagnostics.{code}: every owner bit needs a use")
    # Field owners take low positions and unbound owners take high positions.
    field_bits = [bit for (_, owner), bit in bits.items() if owner == "field"]
    unbound_bits = [bit for (_, owner), bit in bits.items() if owner == "unbound"]
    if field_bits and unbound_bits and max(field_bits) >= min(unbound_bits):
        raise CatalogError("field bits must precede every unbound bit")

    payload_data = tomllib.loads(payloads.read_text("utf-8"))
    field_types = payload_data.get("fields")
    layouts = payload_data.get("payload")
    if type(field_types) is not dict or type(layouts) is not dict:
        raise CatalogError("payloads need [fields] and [payload.*] tables")
    for name, kind in field_types.items():
        _member(name, f"fields.{name}")
        if name in _RESERVED_PAYLOAD_FIELDS:
            raise CatalogError(f"fields.{name} is a reserved derived field")
        if kind not in _FIELD_TYPES:
            raise CatalogError(f"fields.{name}: unknown type {kind!r}")
    payload_fields: dict[str, list[str]] = {}
    for tag, layout in layouts.items():
        _member(tag, f"payload.{tag}")
        if type(layout) is not dict or set(layout) != {"fields"}:
            raise CatalogError(f"payload.{tag} needs a fields list")
        names = _nonempty_list(layout["fields"], f"payload.{tag}.fields")
        for name in names:
            if name not in field_types:
                raise CatalogError(f"payload.{tag}: unknown field {name!r}")
        payload_fields[tag] = names
    if set(payload_fields) != {"unsupported", "metadata", "data", "estimate", "failure"}:
        raise CatalogError("payloads must define unsupported, metadata, data, estimate and failure")
    return {
        "classes": classes, "scopes": scopes, "permitted": permitted, "bits": bits,
        "uses": uses, "field_types": field_types, "payloads": payload_fields,
    }


def render(catalog: dict[str, object]) -> str:
    classes = catalog["classes"]
    scopes = catalog["scopes"]
    permitted = catalog["permitted"]
    bits = catalog["bits"]
    uses = catalog["uses"]
    field_types = catalog["field_types"]
    payloads = catalog["payloads"]
    assert isinstance(classes, dict) and isinstance(scopes, dict) and isinstance(permitted, list)
    assert isinstance(bits, dict) and isinstance(uses, list)
    assert isinstance(field_types, dict) and isinstance(payloads, dict)
    lines = [
        '"""Generated by scripts/generate_catalog.py from api/catalog. Do not edit."""',
        "",
        "from __future__ import annotations",
        "",
        "from enum import StrEnum, unique",
        "from typing import Final, Literal, TypeAlias, TypedDict",
        "",
        "IssueData: TypeAlias = tuple[object, ...]",
        "SummaryData: TypeAlias = tuple[int | None, str | None, str, int]",
        "",
    ]
    docs = {
        "ValidationOperation": "The method that produced a report.",
        "ValidationStatus": "Whether a completed check passed, failed or was unavailable.",
        "ValidationStage": "Which check determined a completed result.",
        "DiagnosticScope": "The kind of check that found an issue.",
        "DiagnosticCode": "A stable identifier for one kind of finding.",
    }
    for class_name, values in classes.items():
        lines += ["", "@unique", f"class {class_name}(StrEnum):", f'    """{docs[class_name]}"""', ""]
        lines += [f'    {value.upper()} = "{value}"' for value in values]
        lines.append("")
    operations = classes["ValidationOperation"]
    literal = ", ".join(f'"{name}"' for name in operations)
    lines += [
        "",
        f"OperationName: TypeAlias = Literal[{literal}]",
        "",
        "SCOPE_STAGES: Final[dict[DiagnosticScope, ValidationStage]] = {",
        *(f"    DiagnosticScope.{scope.upper()}: ValidationStage.{stage.upper()}," for scope, stage in scopes.items()),
        "}",
        "",
        "# The 11 permitted (operation, status, stage) triples. None means no stage.",
        "PERMITTED_OUTCOMES: Final[frozenset[tuple[ValidationOperation, ValidationStatus, ValidationStage | None]]] = frozenset({",
    ]
    for operation, status, stage in permitted:
        stage_text = "None" if stage is None else f"ValidationStage.{stage.upper()}"
        lines.append(
            f"    (ValidationOperation.{operation.upper()}, ValidationStatus.{status.upper()}, {stage_text}),"
        )
    lines += [
        "})",
        "",
        "# Internal owner/code bit positions. They never appear in public values.",
        "DIAGNOSTIC_BITS: Final[dict[tuple[DiagnosticCode, str], int]] = {",
        *(f'    (DiagnosticCode.{code.upper()}, "{owner}"): {bit},' for (code, owner), bit in bits.items()),
        "}",
        "",
        "# Permitted (code, scope, owner) uses with their generic message and recipe.",
        "DIAGNOSTIC_USES: Final[dict[tuple[DiagnosticCode, DiagnosticScope, str], tuple[str, str | None]]] = {",
    ]
    for code, scope, owner, message, recipe in uses:
        lines.append(
            f'    (DiagnosticCode.{code.upper()}, DiagnosticScope.{scope.upper()}, "{owner}"): '
            f"({message!r}, {recipe!r}),"
        )
    lines += ["}", ""]
    for tag in ("unsupported", "metadata", "data", "estimate", "failure"):
        names = payloads[tag]
        class_name = f"_{tag.capitalize()}Payload"
        lines += ["", f"class {class_name}(TypedDict):", f'    kind: Literal["{tag}"]']
        lines += [f"    {name}: {_FIELD_TYPES[field_types[name]]}" for name in names]
        lines.append("")
        slots = ", ".join(_FIELD_TYPES[field_types[name]] for name in names)
        lines.append(f'_{tag.capitalize()}Tuple: TypeAlias = tuple[Literal["{tag}"], {slots}]')
        lines.append("")
    lines += [
        "",
        "# Ordered compact layouts. Slot zero holds the exact tag string.",
        "PAYLOAD_FIELDS: Final[dict[str, tuple[str, ...]]] = {",
        *(f'    "{tag}": {tuple(names)!r},' for tag, names in payloads.items()),
        "}",
        "PAYLOAD_FIELD_TYPES: Final[dict[str, str]] = {",
        *(f'    "{name}": "{kind}",' for name, kind in field_types.items()),
        "}",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    options = parser.parse_args()
    try:
        text = render(load())
    except CatalogError as error:
        print(f"catalog error: {error}", file=sys.stderr)
        return 1
    if options.check:
        current = OUTPUT.read_text("utf-8") if OUTPUT.exists() else ""
        if current != text:
            print(f"{OUTPUT.relative_to(ROOT)} is stale; run scripts/generate_catalog.py", file=sys.stderr)
            return 1
        return 0
    OUTPUT.write_text(text, "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
