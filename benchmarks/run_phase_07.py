"""Measure the installed Phase 0.7 candidate on deterministic nested workloads."""

import argparse
import hashlib
import importlib.metadata
import itertools
import json
import os
import platform
import selectors
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from random import Random
from types import SimpleNamespace
from typing import Annotated, NamedTuple

from zipfile import BadZipFile

if __package__:
    from .benchmark_wheels import (
        require_licanius_installation,
        snapshot_environment,
        snapshot_licanius,
        verified_revision,
    )
else:
    from benchmark_wheels import (
        require_licanius_installation,
        snapshot_environment,
        snapshot_licanius,
        verified_revision,
    )

CAP = 100
FIRST_ID = 9007199254740993
MAX_UINT64 = 2**64 - 1
ORDER_PATH = ("products", 9, "quantity")
PYTHON_PEERS = (
    "pydantic_model",
    "pydantic_dict",
    "msgspec",
)
PEER_ENGINES = (*PYTHON_PEERS, "msgspec_typed_dict")
ACCEPTANCE_WORKLOADS = {"json_accept", "python_accept"}
SINGLE_FAILURE_VARIANTS = {"early_invalid", "middle_invalid", "late_invalid"}
HIGH_CARDINALITY_JSON_OUTPUT = (
    "unique_text", "unique_prices", "unique_all_text", "unique_after_warmup", "unique_mixed_lengths",
)
COMPARABLE_WORK = {
    "json_accept": {
        "result": "Boolean acceptance on the shared fixture",
        "native_json": "Strict native JSON validation with a complete scan and zero retained findings",
        "msgspec_typed_dict": "Typed dictionary decode and discard, with first-error rejection",
    },
    "python_accept": {
        "result": "Boolean acceptance on the shared prepared dictionaries",
        "native_rows": "Strict row validation with a complete scan and zero retained findings",
        "msgspec_typed_dict": "Bulk typed dictionary conversion and discard, with first-error rejection",
    },
    "json_output": {
        "result": "Retained dictionaries with matching nested values, types and key order on valid input",
        "native_json": "JSON validation, coercion to dictionaries, and a report",
        "msgspec_typed_dict": "Typed dictionary decode",
    },
    "json_scan": {
        "result": "Exact finding count and ordered capped prefix on a shared unique-key fixture",
        "native_json": "Strict native JSON validation and report",
        "decoded_rows": "Standard-library JSON decode followed by strict Licanius row validation and report",
        "msgspec_decoded_rows": "Untyped msgspec JSON decode followed by strict Licanius row validation and report",
    },
}
ENGINE_CHOICES = (
    "native_json",
    "decoded_rows",
    "msgspec_decoded_rows",
    "decoded_output",
    "native_rows",
    "native_arrow",
    "pyarrow",
    "polars",
    *PEER_ENGINES,
)


class Case(NamedTuple):
    workload: str
    rows: int
    variant: str = "valid"
    width: int = 10
    depth: int = 1
    max_errors: int = CAP


def require(condition, context):
    if not condition:
        raise RuntimeError(f"Benchmark oracle mismatch: {context}")


def parse_sha256(value: str) -> str:
    if len(value) != 64 or any(
        character not in "0123456789abcdefABCDEF" for character in value
    ):
        raise argparse.ArgumentTypeError("expected a 64-character SHA-256 hex digest")
    return value.lower()


def flagged(index, variant):
    return variant in {"all_invalid", "strings"} or (
        variant in {"sparse", "sparse_strings", "mixed"} and index % 1000 == 999
    )


def reorder_nested(value, variant, seed, depth=0):
    if isinstance(value, dict):
        items = list(value.items())
        if variant == "reversed":
            items.reverse()
        else:
            Random(seed + depth).shuffle(items)
        return {
            key: reorder_nested(item, variant, seed, depth + 1)
            for key, item in items
        }
    if isinstance(value, list):
        return [reorder_nested(item, variant, seed, depth) for item in value]
    return value


def order(index, variant):
    quantity = 1
    if flagged(index, variant):
        quantity = "1" if variant.endswith("strings") else 0
    text_length = int(variant.removeprefix("text_")) if variant.startswith("text_") else 0
    if text_length == 9:
        name = "é" * text_length
    elif text_length == 64:
        name = "😀" * text_length
    elif text_length == 128:
        name = "界" * text_length
    else:
        name = "x" * text_length if text_length else ""
    row = {
        "id": FIRST_ID + index,
        "shipping_address": {
            "street": "1 Main",
            "city": "Albany",
            "postalCode": "12207",
        },
        "billing_address": {
            "street": "2 Main",
            "city": "Albany",
            "postalCode": "12207",
        },
        "products": [
            {
                "name": name or f"product-{i}",
                "price": 1.5,
                "quantity": quantity if i == 9 else 1,
            }
            for i in range(10)
        ],
        "tags": [],
        "quantities": [[], [0, 2]],
    }
    if variant == "mixed" and flagged(index, variant):
        kind = (index // 1000) % 4
        if kind == 0:
            row["products"] = []
        elif kind == 1:
            row["products"] = {}
        elif kind == 2:
            row["shipping_address"] = None
            row["products"][9]["quantity"] = 1
    if variant == "escaped":
        row["shipping_address"]["city"] = 'Albany 🗽 "NY"'
        row["billing_address"] = None
        row["tags"] = ["a\nb"]
        row["products"] = row["products"][: (1, 10)[index % 2]]
    if variant == "unique_text":
        for i, product in enumerate(row["products"]):
            product["name"] = f"order-{index}-product-{i}"
    if variant == "unique_all_text" or (variant == "unique_after_warmup" and index >= 100):
        # Equal first and last four bytes force cache fingerprint collisions.
        for side, key in enumerate(("shipping_address", "billing_address")):
            for i, field in enumerate(row[key]):
                row[key][field] = f"head-{index:05d}-a{side}{i}-tail"
        for i, product in enumerate(row["products"]):
            product["name"] = f"head-{index:05d}-p{i}-tail"
    if variant == "unique_mixed_lengths":
        byte_lengths = (7, 8, 15, 16, 31, 63, 64, 65, 100, 120)
        for i, product in enumerate(row["products"]):
            prefix = f"{index:05d}{i:02d}"
            remaining = byte_lengths[i] - len(prefix)
            # Alternate ASCII and multibyte names at fixed UTF-8 byte lengths.
            suffix = "a" * remaining
            if i % 2:
                suffix = "é" * (remaining // 2) + "a" * (remaining % 2)
            product["name"] = prefix + suffix
    if variant == "unique_prices":
        for i, product in enumerate(row["products"]):
            product["price"] = 1.5 + index * 10 + i
    if variant in {"reversed", "shuffled"}:
        return reorder_nested(row, variant, index)
    return row


def encode_record(case, index):
    if case.variant in SINGLE_FAILURE_VARIANTS:
        failure = single_failure_row(case)
        return encode_order(index, "all_invalid" if index == failure else "valid")
    if case.workload == "json_siblings":
        items = b','.join(b'{"label":"same"}' for _ in range(case.width))
        return b'{"items":[' + items + b"]}"
    if case.workload == "json_wide":
        fields = b",".join(f'"field_{i}":1'.encode() for i in range(case.width))
        if case.variant == "unknown":
            return b'{"items":[],"unknown":{' + fields + b"}}"
        if case.variant == "reversed":
            fields = b",".join(reversed(fields.split(b",")))
            return b'{"items":[],' + fields + b"}"
        return b"{" + fields + b',"items":[]}'
    if case.workload == "json_arrays":
        row = order(index, "valid")
        # products, tags and quantities account for three arrays before the
        # innermost quantity lists.
        row["quantities"] = [[0, 2] for _ in range(case.width - 3)]
        return json.dumps(row, separators=(",", ":")).encode()
    if case.workload == "json_bad_lists":
        return b'{"items":[' + b",".join([b"[0,0]"] * case.width) + b"]}"
    if case.variant == "escaped_keys":
        return encode_order(index, "valid").replace(b'"quantity":', br'"qu\u0061ntity":')
    return encode_order(index, case.variant)


def single_failure_row(case):
    return {"early_invalid": 0, "middle_invalid": case.rows // 2, "late_invalid": case.rows - 1}.get(
        case.variant
    )


def expected_findings(case):
    cap = case.max_errors
    if case.variant in SINGLE_FAILURE_VARIANTS:
        row = single_failure_row(case)
        return 1, [(row, ORDER_PATH, "lower_bound")] if cap else []
    if case.workload == "json_bad_lists":
        count = case.rows * (1 + case.width * 3)
        if cap == 0:
            return count, []
        prefix = []
        for row in range(case.rows):
            prefix.append((row, ("items",), "max_length"))
            for index in range(case.width):
                path = ("items", index)
                prefix.extend((
                    (row, path, "max_length"),
                    (row, (*path, 0), "lower_bound"),
                    (row, (*path, 1), "lower_bound"),
                ))
                if len(prefix) >= cap:
                    return count, prefix[:cap]
        return count, prefix
    if case.workload == "json_wide" and case.variant == "unknown":
        return case.rows, [(i, (), "extra_field") for i in range(min(case.rows, cap))]
    if case.variant not in {"sparse", "all_invalid", "mixed"}:
        return 0, []
    failures = (
        range(case.rows)
        if case.variant == "all_invalid"
        else range(999, case.rows, 1000)
    )
    prefix = []
    for index in failures[:cap]:
        path, code = ORDER_PATH, "lower_bound"
        if case.workload == "flat":
            path = ("quantity",)
        elif case.variant == "mixed":
            path, code = (
                (("products",), "min_length"),
                (("products",), "type_mismatch"),
                (("shipping_address",), "null_not_allowed"),
                (ORDER_PATH, "lower_bound"),
            )[(index // 1000) % 4]
        prefix.append((index, path, code))
    return len(failures), prefix


def logical_work(case):
    if case.workload == "json_bad_lists":
        return {
            "child_models": 0,
            "list_elements": 3 * case.width * case.rows,
            "scalar_leaves": 2 * case.width * case.rows,
        }
    if case.workload == "json_wide":
        return {"child_models": 0, "list_elements": 0, "scalar_leaves": case.width * case.rows}
    if case.workload == "json_arrays":
        return {
            "child_models": 12 * case.rows,
            "list_elements": (10 + 3 * (case.width - 3)) * case.rows,
            "scalar_leaves": (37 + 2 * (case.width - 3)) * case.rows,
        }
    if case.workload == "json_siblings":
        children = case.rows * case.width
        return {
            "child_models": children,
            "list_elements": children,
            "scalar_leaves": children,
        }
    if case.workload == "flat":
        return {"child_models": 0, "list_elements": 0, "scalar_leaves": 2 * case.rows}
    if case.workload == "compact":
        return {
            "child_models": 0,
            "list_elements": case.width * case.depth * case.rows,
            "scalar_leaves": case.width * case.rows,
        }
    products = 10 * case.rows
    addresses = 2 * case.rows
    tags = 0
    if case.workload == "arrow_predicate":
        return {
            "child_models": products,
            "list_elements": products,
            "scalar_leaves": products,
        }
    if case.variant == "escaped":
        products = (case.rows + 1) // 2 + (case.rows // 2) * 10
        addresses = case.rows
        tags = case.rows
    elif case.variant == "mixed":
        period = case.rows // 1000
        products -= 10 * ((period + 3) // 4 + (period + 2) // 4)
        addresses -= (period + 1) // 4
    return {
        "child_models": products + addresses,
        "list_elements": products + tags + 4 * case.rows,
        "scalar_leaves": 3 * (products + addresses) + tags + 3 * case.rows,
    }


def encode_order(index, variant):
    return json.dumps(
        order(index, variant), separators=(",", ":"), ensure_ascii=variant == "escaped"
    ).encode()


def write_payload(path, case):
    with path.open("wb") as target:
        target.write(b"[")
        for offset in range(0, case.rows, 4096):
            end = min(offset + 4096, case.rows)
            if offset:
                target.write(b",")
            target.write(
                b",".join(encode_record(case, i) for i in range(offset, end))
            )
        target.write(b"]")


def arrow_input(case):
    import pyarrow as pa

    pa.set_cpu_count(1)
    if case.workload == "flat":
        ids = pa.array(range(FIRST_ID, FIRST_ID + case.rows), type=pa.uint64())
        quantity = pa.array(
            (0 if flagged(i, case.variant) else 1 for i in range(case.rows)),
            type=pa.int64(),
        )
        return pa.RecordBatch.from_arrays([ids, quantity], names=["id", "quantity"])
    if case.workload == "compact":
        import numpy as np

        values = pa.array(np.ones(case.rows * case.width, dtype=np.int64))
        for _ in range(case.depth - 1):
            offsets = pa.array(np.arange(len(values) + 1, dtype=np.int32))
            values = pa.ListArray.from_arrays(offsets, values)
        offsets = pa.array(np.arange(case.rows + 1, dtype=np.int32) * case.width)
        return pa.RecordBatch.from_arrays(
            [pa.ListArray.from_arrays(offsets, values)], names=["items"]
        )
    if case.workload == "arrow_predicate":
        values = pa.array(
            (
                0 if child == 9 and flagged(i, case.variant) else 1
                for i in range(case.rows)
                for child in range(10)
            ),
            type=pa.int64(),
        )
        offsets = pa.array(range(0, case.rows * 10 + 1, 10), type=pa.int32())
        products = pa.StructArray.from_arrays([values], names=["quantity"])
        return pa.RecordBatch.from_arrays(
            [pa.ListArray.from_arrays(offsets, products)], names=["products"]
        )
    address = pa.struct(
        [(key, pa.string()) for key in ("street", "city", "postalCode")]
    )
    product = pa.struct(
        [("name", pa.string()), ("price", pa.float64()), ("quantity", pa.int64())]
    )
    layout = pa.struct(
        [
            ("id", pa.uint64()),
            ("shipping_address", address),
            ("billing_address", address),
            ("products", pa.list_(product)),
            ("tags", pa.list_(pa.string())),
            ("quantities", pa.list_(pa.list_(pa.int64()))),
        ]
    )
    values = pa.array((order(i, case.variant) for i in range(case.rows)), type=layout)
    return pa.RecordBatch.from_struct_array(values)


def arrow_peer(engine, batch):
    if engine == "pyarrow":
        import pyarrow.compute as pc

        products = batch.column(0)

        def scan():
            quantities = pc.struct_field(pc.list_flatten(products), "quantity")
            bad = pc.indices_nonzero(pc.less_equal(quantities, 0))
            # Fixture offsets are exactly 10 * row and every struct is present.
            prefix = [divmod(i, 10) for i in bad.slice(0, CAP).to_pylist()]
            return len(bad), prefix

        return scan, batch.get_total_buffer_size()

    import polars as pl

    frame = pl.from_arrow(batch)
    query = (
        frame.lazy()
        .with_row_index("row")
        .with_columns(child=pl.int_ranges(0, pl.col("products").list.len()))
        .explode("products", "child")
        .filter(pl.col("products").struct.field("quantity") <= 0)
        .select("row", "child")
    )

    def scan():
        bad = query.collect()
        return bad.height, bad.head(CAP).rows()

    return scan, frame.estimated_size()


def typed_peer(engine):
    if engine in {"msgspec", "msgspec_typed_dict"}:
        import msgspec

        if engine == "msgspec":

            class PeerAddress(msgspec.Struct, forbid_unknown_fields=True):
                street: str
                city: str
                postalCode: str

            class PeerProduct(msgspec.Struct, forbid_unknown_fields=True):
                name: Annotated[str, msgspec.Meta(min_length=1)]
                price: Annotated[float, msgspec.Meta(gt=0)]
                quantity: Annotated[int, msgspec.Meta(gt=0, le=2**63 - 1)]

            class PeerOrder(msgspec.Struct, forbid_unknown_fields=True):
                # All fixture IDs fit in signed 64 bits. msgspec's constraint is signed.
                id: Annotated[int, msgspec.Meta(ge=0, le=2**63 - 1)]
                shipping_address: PeerAddress
                billing_address: PeerAddress | None
                products: Annotated[list[PeerProduct], msgspec.Meta(min_length=1)]
                tags: list[str]
                quantities: list[
                    list[Annotated[int, msgspec.Meta(ge=0, le=2**63 - 1)]]
                ]

            to_row = msgspec.to_builtins
        else:
            from typing_extensions import TypedDict

            class PeerAddress(TypedDict):
                street: str
                city: str
                postalCode: str

            class PeerProduct(TypedDict):
                name: Annotated[str, msgspec.Meta(min_length=1)]
                price: Annotated[float, msgspec.Meta(gt=0)]
                quantity: Annotated[int, msgspec.Meta(gt=0, le=2**63 - 1)]

            class PeerOrder(TypedDict):
                id: Annotated[int, msgspec.Meta(ge=0, le=2**63 - 1)]
                shipping_address: PeerAddress
                billing_address: PeerAddress | None
                products: Annotated[list[PeerProduct], msgspec.Meta(min_length=1)]
                tags: list[str]
                quantities: list[
                    list[Annotated[int, msgspec.Meta(ge=0, le=2**63 - 1)]]
                ]

            to_row = dict

        decoder = msgspec.json.Decoder(list[PeerOrder])
        lax_decoder = msgspec.json.Decoder(list[PeerOrder], strict=False)
        return (
            lambda row: msgspec.convert(row, PeerOrder, strict=True),
            lambda rows, strict: msgspec.convert(rows, list[PeerOrder], strict=strict),
            lambda payload, strict: (decoder if strict else lax_decoder).decode(
                payload
            ),
            msgspec.ValidationError,
            to_row,
        )

    from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
    from typing_extensions import TypedDict

    config = ConfigDict(strict=True, extra="forbid")
    Price = Annotated[float, Field(gt=0)]
    Qty = Annotated[int, Field(gt=0, le=2**63 - 1)]
    Nonnegative = Annotated[int, Field(ge=0, le=2**63 - 1)]
    OrderId = Annotated[int, Field(ge=0, le=MAX_UINT64)]
    Name = Annotated[str, Field(min_length=1)]

    if engine == "pydantic_model":

        class StrictModel(BaseModel):
            model_config = config

        class ModelAddress(StrictModel):
            street: str
            city: str
            postalCode: str

        class ModelProduct(StrictModel):
            name: Name
            price: Price
            quantity: Qty

        class ModelOrder(StrictModel):
            id: OrderId
            shipping_address: ModelAddress
            billing_address: ModelAddress | None
            products: Annotated[list[ModelProduct], Field(min_length=1)]
            tags: list[str]
            quantities: list[list[Nonnegative]]

        row_adapter = TypeAdapter(ModelOrder)
        bulk_adapter = TypeAdapter(list[ModelOrder])

        def to_row(row):
            return row.model_dump()
    else:

        class DictAddress(TypedDict):
            __pydantic_config__ = config
            street: str
            city: str
            postalCode: str

        class DictProduct(TypedDict):
            __pydantic_config__ = config
            name: Name
            price: Price
            quantity: Qty

        class DictOrder(TypedDict):
            __pydantic_config__ = config
            id: OrderId
            shipping_address: DictAddress
            billing_address: DictAddress | None
            products: Annotated[list[DictProduct], Field(min_length=1)]
            tags: list[str]
            quantities: list[list[Nonnegative]]

        row_adapter = TypeAdapter(DictOrder)
        bulk_adapter = TypeAdapter(list[DictOrder])

        def to_row(row):
            return row

    return (
        row_adapter.validate_python,
        lambda rows, strict: bulk_adapter.validate_python(rows, strict=strict),
        lambda payload, strict: bulk_adapter.validate_json(payload, strict=strict),
        ValidationError,
        to_row,
    )


def same_ordered_value(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return tuple(actual) == tuple(expected) and all(
            same_ordered_value(actual[key], value) for key, value in expected.items()
        )
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(
            same_ordered_value(value, reference)
            for value, reference in zip(actual, expected, strict=True)
        )
    return actual == expected


def check_result(case, engine, result, to_row, full):
    if case.workload in ACCEPTANCE_WORKLOADS:
        accepted = single_failure_row(case) is None
        require(result is accepted, "shared Boolean acceptance")
        return {"accepted": accepted}

    count, prefix = expected_findings(case)
    if engine in {"pyarrow", "polars"}:
        require(
            result == (count, [(row, path[1]) for row, path, _ in prefix]),
            "Arrow quantity report",
        )
        return {}
    if engine in PEER_ENGINES and case.workload == "python_scan":
        require(result == (count, [row for row, _, _ in prefix]), "peer row decisions")
        return {}

    output_case = case.workload.endswith("_output")
    if output_case:
        report, output = (None, result) if engine in PEER_ENGINES else result
    else:
        report = result

    if output_case and count:
        require(output is None, "no partial output after a validation failure")
    elif output_case:
        require(output is not None and len(output) == case.rows, "output row count")
        matching_dictionaries = (
            case.workload == "json_output"
            and case.variant in ("valid", *HIGH_CARDINALITY_JSON_OUTPUT)
            and engine in {"native_json", "msgspec_typed_dict"}
        )
        if matching_dictionaries:
            require(type(output) is list, "dictionary output list")
        indices = range(case.rows) if full else (0, case.rows - 1)
        for i in indices:
            expected = order(
                i, case.variant if case.variant in ("escaped", *HIGH_CARDINALITY_JSON_OUTPUT) else "valid"
            )
            if matching_dictionaries:
                require(
                    same_ordered_value(output[i], expected),
                    "ordered dictionary output with exact nested values and types",
                )
                continue
            got = to_row(output[i])
            require(
                got == expected and type(got["id"]) is int,
                "normalized row values and exact IDs",
            )
            require(
                type(got["products"][-1]["quantity"]) is int, "normalized quantity type"
            )
        if report is None:
            return {"output_rows": len(output)}
    if case.workload == "flat":
        require(all(item.field_index == 1 for item in report.errors), "flat field index")
    if case.workload == "json_wide" and case.variant == "unknown":
        require(all(item.source_name == "unknown" for item in report.errors), "unknown source name")
    observed = [(item.row, item.path, item.code) for item in report.errors]
    require(
        report.rows_examined == case.rows and report.error_count == count,
        "row/finding totals",
    )
    require(
        observed == prefix and report.truncated == (count > case.max_errors),
        "ordered capped prefix",
    )
    require(report.valid == (count == 0), "overall result")
    checked = {
        "findings": count,
        "retained_findings": observed,
        "managed_bytes": report.workspace.managed_bytes,
        "capacities": dict(report.workspace.categories),
    }
    if output_case:
        checked["output_rows"] = None if output is None else len(output)
    return checked


def prepare(case, engine, path, *, large_string_cache=False):
    payload = path.read_bytes() if path else None
    input_bytes = len(payload) if payload is not None else None
    fixture_sha256 = hashlib.sha256(payload).hexdigest() if payload is not None else None
    fixture_kind = "canonical_json_fixture" if payload is not None else None
    source = None
    cap = case.max_errors
    to_row = dict
    arrow_engines = {"native_arrow", "pyarrow", "polars"}
    if engine in arrow_engines:
        source = arrow_input(case)
        input_bytes = source.get_total_buffer_size()
        fixture_sha256 = digest_arrow(source)
        fixture_kind = "prepared_arrow_buffers"
    elif case.workload == "compact":
        if engine == "native_json":
            token = b"[" * (case.depth - 1) + b"1" + b"]" * (case.depth - 1)
            record = b'{"items":[' + b",".join([token] * case.width) + b"]}"
            source = b"[" + (record + b",") * (case.rows - 1) + record + b"]"
            input_bytes = len(source)
        else:
            value = 1
            for _ in range(case.depth - 1):
                value = [value]
            source = [{"items": [value] * case.width}] * case.rows
    elif case.workload == "flat":
        source = [
            {"id": FIRST_ID + i, "quantity": 0 if flagged(i, case.variant) else 1}
            for i in range(case.rows)
        ]
        if engine == "native_json":
            source = json.dumps(source, separators=(",", ":")).encode()
            input_bytes = len(source)
    elif case.workload.startswith("python_"):
        source = json.loads(payload)
        input_bytes = None
        del payload
    else:
        source = payload
    if engine == "polars":
        os.environ["POLARS_MAX_THREADS"] = "1"
    started = time.perf_counter_ns()
    if engine in {"pyarrow", "polars"}:
        call, input_bytes = arrow_peer(engine, source)
    elif engine in PEER_ENGINES:
        row_call, bulk_call, json_call, rejected, to_row = typed_peer(engine)
        strict = not case.variant.endswith("strings")

        def scan_rows():
            count = 0
            prefix = []
            for i, row in enumerate(source):
                try:
                    row_call(row)
                except rejected:
                    count += 1
                    if len(prefix) < cap:
                        prefix.append(i)
            return count, prefix

        if case.workload in ACCEPTANCE_WORKLOADS:
            peer_call = json_call if case.workload == "json_accept" else bulk_call

            def call():
                try:
                    peer_call(source, strict)
                except rejected:
                    return False
                return True
        elif case.workload == "python_scan":
            call = scan_rows
        elif case.workload == "python_output":

            def call():
                return bulk_call(source, strict)
        else:

            def call():
                return json_call(source, strict)
    else:
        import licanius as lc
        if __package__:
            from . import phase_07_models as models
        else:
            import phase_07_models as models

        model = {
            "arrow_predicate": models.QuantityOrder,
            "compact": models.Compact if case.depth == 1 else None,
            "flat": models.Flat,
            "json_siblings": models.JsonSiblingOrder,
            "json_bad_lists": models.JsonBadLists,
        }.get(case.workload, models.Order)
        if case.workload == "json_wide":
            model = models.Compact if case.variant == "unknown" else type(
                "WideRecord",
                (models.ValidationModel,),
                {"__annotations__": {f"field_{i}": int for i in range(case.width)} | {"items": list[int]}},
            )
        schema = (model or models.compact_schema(case.depth)).compile()
        if engine == "native_arrow":

            def call():
                return lc.arrow.read(source, workers=1).validate(schema, options=lc.ValidationOptions(max_errors=cap))
        elif engine == "msgspec_decoded_rows":
            from msgspec.json import decode

            def call():
                return lc.records.read(decode(source)).validate(schema, options=lc.ValidationOptions(max_errors=cap))
        elif engine == "decoded_rows":

            def call():
                if case.workload == "json_coerce":
                    return lc.records.read(json.loads(source)).validate(
                        schema, coerce=True, options=lc.ValidationOptions(max_errors=cap)
                    )
                return lc.records.read(json.loads(source)).validate(
                    schema, options=lc.ValidationOptions(max_errors=cap)
                )
        elif engine == "decoded_output":

            def call():
                return lc.records.read(json.loads(source)).normalize(
                    schema, names="alias", coerce=True, options=lc.ValidationOptions(max_errors=cap)
                )
        elif case.workload in ACCEPTANCE_WORKLOADS:
            validate = (
                lc.json.read if case.workload == "json_accept" else lc.records.read
            )

            def call():
                return validate(source).validate(schema, options=lc.ValidationOptions(max_errors=0)).valid
        elif case.workload == "json_output":
            cache_options = {"large_string_cache": True} if large_string_cache else {}

            def call():
                return lc.json.read(source, **cache_options).normalize(
                    schema, names="alias", coerce=True, options=lc.ValidationOptions(max_errors=cap)
                )
        elif case.workload == "python_output":

            def call():
                return lc.records.read(source).normalize(
                    schema, names="alias", coerce=True, options=lc.ValidationOptions(max_errors=cap)
                )
        elif engine == "native_json":

            def call():
                if case.workload == "json_coerce":
                    return lc.json.read(source).validate(
                        schema, coerce=True, options=lc.ValidationOptions(max_errors=cap)
                    )
                return lc.json.read(source).validate(schema, options=lc.ValidationOptions(max_errors=cap))
        else:

            def call():
                return lc.records.read(source).validate(schema, options=lc.ValidationOptions(max_errors=cap))

    setup_ns = time.perf_counter_ns() - started
    if case.workload in {"flat", "compact"}:
        fixture_case = case._asdict()
        del fixture_case["max_errors"]
        fixture_spec = json.dumps(
            {"generator": "phase-0.7-case-v1", "case": fixture_case},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        fixture_sha256 = hashlib.sha256(fixture_spec).hexdigest()
        fixture_kind = "deterministic_case_spec"
    return call, to_row, input_bytes, setup_ns, fixture_sha256, fixture_kind


def preflight():
    import licanius as lc
    from licanius import JsonDocumentError, LimitExceededError

    if __package__:
        from .phase_07_models import Order
    else:
        from phase_07_models import Order

    schema = Order.compile()
    valid = encode_order(0, "valid")
    for payload, error, options in (
        (b'[{"id":1,"id":2}]', JsonDocumentError, {}),
        (b"[" + valid + b",", JsonDocumentError, {}),
        (b"[" + valid + b"]", LimitExceededError, {"max_rows": 0}),
    ):
        try:
            lc.json.read(payload, **options).validate(schema)
        except error:
            continue
        raise RuntimeError(f"expected {error.__name__} before timing")
    row = order(0, "strings")
    source = [row, order(1, "valid")]
    report, output = lc.records.read(source).normalize(schema, names="alias", coerce=True)
    require(report.valid and output is not None, "normalization preflight")
    require(output[1] is not source[1] and output[0] is not row, "independent row identity")
    require(
        output[0]["shipping_address"] is not row["shipping_address"],
        "independent subtree identity",
    )
    require(row["products"][-1]["quantity"] == "1", "input quantity preserved")
    for case, issue in (
        (
            Case("flat", 1000, "sparse"),
            SimpleNamespace(
                row=999,
                field_index=1,
                field="quantity",
                path=("quantity",),
                code="lower_bound",
            ),
        ),
        (
            Case("python_scan", 1000, "sparse"),
            SimpleNamespace(
                row=999,
                field_index=2,
                field=None,
                path=ORDER_PATH,
                code="lower_bound",
            ),
        ),
    ):
        report = SimpleNamespace(
            errors=(issue,),
            rows_examined=case.rows,
            error_count=1,
            truncated=False,
            valid=False,
            workspace=SimpleNamespace(managed_bytes=0, categories=()),
        )
        check_result(case, "native_rows", report, None, full=True)


def worker(args, parser):
    import resource

    case = Case(*json.loads(args.worker[0]))
    engine = args.worker[1]
    if args.large_string_cache and not uses_nested_json_output(case, engine):
        parser.error("--large-string-cache requires a native nested JSON output case")
    path = Path(args.worker[2]) if args.worker[2] else None
    call, to_row, input_bytes, setup_ns, fixture_sha256, fixture_kind = prepare(
        case, engine, path, large_string_cache=args.large_string_cache
    )
    print("ready", flush=True)
    if sys.stdin.readline().strip() != "start":
        raise RuntimeError("RSS sampler did not signal readiness")

    def measure(full):
        cpu_start = time.process_time_ns()
        start = time.perf_counter_ns()
        result = call()
        elapsed = time.perf_counter_ns() - start
        cpu_ns = time.process_time_ns() - cpu_start
        if full:
            print("measured", flush=True)
            if sys.stdin.readline().strip() != "continue":
                raise RuntimeError("RSS sampler did not acknowledge result")
        checked = check_result(case, engine, result, to_row, full)
        return elapsed, cpu_ns, checked

    warmup_ns, _, checked = measure(full=True)
    samples, cpu_samples = [], []
    for _ in range(args.reps):
        elapsed, cpu_ns, _ = measure(full=False)
        samples.append(elapsed)
        cpu_samples.append(cpu_ns)
    hwm = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(
        json.dumps(
            {
                **checked,
                "large_string_cache": args.large_string_cache,
                "fixture_sha256": fixture_sha256,
                "fixture_kind": fixture_kind,
                "source_buffer_bytes": input_bytes,
                "engine_setup_ns": setup_ns,
                "warmup_ns": warmup_ns,
                "samples_ns": samples,
                "cpu_samples_ns": cpu_samples,
                "process_hwm_bytes": hwm if sys.platform == "darwin" else hwm * 1024,
            }
        )
    )


def run_worker(case, engine, path, python, reps, *, env, package_path, large_string_cache=False):
    import psutil

    command = [
        str(python),
        str(Path(__file__).resolve()),
        "--reps",
        str(reps),
        "--worker",
        json.dumps(case),
        engine,
        str(path) if path else "",
    ]
    if large_string_cache:
        command.append("--large-string-cache")
    command.extend(("--package-path", str(package_path)))
    with subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env
    ) as child:
        if child.stdout.readline().strip() != "ready":
            raise RuntimeError(f"{case} {engine}: input setup failed ({child.wait()})")
        proc = psutil.Process(child.pid)
        baseline = proc.memory_info().rss
        peak = baseline
        child.stdin.write("start\n")
        child.stdin.flush()
        # The child holds its first result until acknowledged; polling the pipe
        # also allows independent RSS sampling while the validator holds the GIL.
        with selectors.DefaultSelector() as selector:
            selector.register(child.stdout, selectors.EVENT_READ)
            while not selector.select(timeout=0.001):
                peak = max(peak, proc.memory_info().rss)
        if child.stdout.readline().strip() != "measured":
            raise RuntimeError(f"{case} {engine}: sampled call failed ({child.wait()})")
        peak = max(peak, proc.memory_info().rss)
        child.stdin.write("continue\n")
        child.stdin.flush()
        result = child.stdout.readline()
        if child.wait() != 0:
            raise RuntimeError(f"{case} {engine}: timed calls failed")
    return {
        **json.loads(result),
        "input_ready_rss_bytes": baseline,
        "sampled_first_call_peak_rss_bytes": peak,
        "sampled_rss_increase_bytes": peak - baseline,
    }


def work_items(suite):
    if suite in {"msgspec", "output-work"}:
        acceptance_variants = ("valid", "early_invalid", "late_invalid")
        if suite == "output-work":
            acceptance_variants = ("valid", "early_invalid", "middle_invalid", "late_invalid")
        for workload, native in (
            ("json_accept", "native_json"),
            ("python_accept", "native_rows"),
        ):
            for variant in acceptance_variants:
                yield Case(workload, 10_000, variant, max_errors=0), (native, "msgspec_typed_dict")
        yield Case("json_output", 10_000), ("native_json", "msgspec_typed_dict")
    if suite == "msgspec":
        for variant in ("sparse", "all_invalid"):
            yield Case("json_scan", 10_000, variant), (
                "native_json", "decoded_rows", "msgspec_decoded_rows"
            )
    if suite == "output-work":
        for cap in (0, 1, CAP):
            for variant in ("valid", "sparse", "all_invalid", "late_invalid"):
                routes = ("native_json",)
                if cap == CAP and variant in {"sparse", "all_invalid"}:
                    routes += ("decoded_rows", "msgspec_decoded_rows")
                yield Case("json_scan", 10_000, variant, max_errors=cap), routes
        yield Case("json_scan", 100, "all_invalid", max_errors=101), ("native_json", "decoded_rows")
        yield Case("json_scan", 500_000, "sparse"), ("native_json", "decoded_rows")
        yield Case("json_coerce", 10_000, "sparse_strings", max_errors=0), ("native_json",)
        for variant in HIGH_CARDINALITY_JSON_OUTPUT:
            yield Case("json_output", 10_000, variant), ("native_json", "msgspec_typed_dict")
        for variant in ("sparse_strings", "escaped", "reversed", "shuffled", "late_invalid"):
            yield Case("json_output", 10_000, variant), ("native_json",)
        yield Case("json_bad_lists", 1000, "all_invalid", 16), ("native_json", "decoded_rows")
        yield Case("python_scan", 100_000), ("native_rows",)
        yield Case("python_scan", 500_000), ("native_rows",)
        yield Case("python_scan", 10_000, "all_invalid", max_errors=0), ("native_rows",)
        yield Case("python_output", 10_000, "sparse_strings"), ("native_rows",)
        yield Case("arrow_full", 100_000, "sparse"), ("native_arrow",)
        yield Case("flat", 100_000, "sparse"), ("native_json", "native_rows", "native_arrow")
    if suite in {"json", "all"}:
        for variant in ("valid", "sparse", "reversed", "shuffled", "escaped_keys", "all_invalid"):
            yield Case("json_scan", 10_000, variant), ("native_json", "decoded_rows")
        yield Case("json_scan", 100_000, "sparse"), ("native_json", "decoded_rows")
        yield Case("json_coerce", 10_000, "sparse_strings"), ("native_json", "decoded_rows")
        yield Case("json_output", 10_000, "valid"), ("native_json", "decoded_output", "msgspec_typed_dict")
        for variant in ("escaped", "escaped_keys", "reversed", "shuffled"):
            yield Case("json_output", 10_000, variant), ("native_json", "decoded_output")
        for width in (16, 64, 256, 1024):
            for variant in ("valid", "reversed", "unknown"):
                yield Case("json_wide", 100, variant, width), ("native_json",)
        for width in (31, 32, 33, 40):
            yield Case("json_arrays", 1000, width=width), ("native_json",)
        yield Case("json_bad_lists", 1000, "all_invalid", 16), ("native_json", "decoded_rows")
    if suite in {"primary", "all"}:
        for size in (100, 10_000, 100_000, 500_000):
            yield Case("json_scan", size, "sparse"), ("native_json", "decoded_rows")
    if suite in {"peers", "all"}:
        for size in (100, 10_000, 100_000, 500_000):
            yield Case("python_scan", size), ("native_rows", *PYTHON_PEERS)
            yield Case("arrow_full", size, "sparse"), ("native_arrow",)
            yield (
                Case("arrow_predicate", size, "sparse"),
                ("native_arrow", "pyarrow", "polars"),
            )
        for variant in ("sparse", "all_invalid", "mixed", "escaped"):
            yield Case("python_scan", 10_000, variant), ("native_rows", *PYTHON_PEERS)
        for variant in ("reversed", "shuffled"):
            yield Case("python_scan", 10_000, variant), ("native_rows", *PYTHON_PEERS)
            yield Case("json_scan", 10_000, variant), ("native_json", "decoded_rows")
        for length in (1, 9, 64, 65, 128):
            yield Case("python_scan", 10_000, f"text_{length}"), ("native_rows",)
            yield Case("json_scan", 10_000, f"text_{length}"), ("native_json",)
        for variant in ("valid", "all_invalid"):
            yield (
                Case("arrow_predicate", 10_000, variant),
                ("native_arrow", "pyarrow", "polars"),
            )
        for variant in ("valid", "sparse_strings", "strings", "escaped"):
            yield Case("python_output", 10_000, variant), ("native_rows", *PEER_ENGINES)
            yield (
                Case("json_output", 10_000, variant),
                ("native_json", "decoded_output", *PEER_ENGINES),
            )
        for variant in ("valid", "all_invalid", "mixed", "escaped"):
            yield Case("json_scan", 10_000, variant), ("native_json", "decoded_rows")
        for rows, width in ((10_000, 10), (1_000, 100), (100, 1000)):
            yield Case("json_siblings", rows, width=width), ("native_json", "decoded_rows")
    if suite in {"controls", "all"}:
        for size in (100_000, 1_000_000, 5_000_000):
            yield (
                Case("compact", size, width=1),
                ("native_json", "native_rows", "native_arrow"),
            )
        for width in (0, 10, 100):
            yield (
                Case("compact", 10_000, width=width),
                ("native_json", "native_rows", "native_arrow"),
            )
        # The root struct occupies one of the 16 schema levels.
        for depth in (2, 8, 15):
            yield (
                Case("compact", 10_000, width=1, depth=depth),
                ("native_json", "native_rows", "native_arrow"),
            )
    if suite in {"flat", "controls", "all"}:
        for size in (100, 100_000):
            yield (
                Case("flat", size, "sparse"),
                ("native_json", "native_rows", "native_arrow"),
            )


def summary(samples):
    values = sorted(samples)
    result = {
        "min_ns": values[0],
        "median_ns": statistics.median(values),
        "max_ns": values[-1],
    }
    if len(values) >= 10:
        result["p90_ns"] = statistics.quantiles(values, n=10, method="inclusive")[8]
    return result


def selected_work_items(suite, max_rows, cases, engines):
    seen = set()
    for case, routes in work_items(suite):
        if case in seen:
            continue
        seen.add(case)
        if case.rows > max_rows:
            continue
        case_ids = {
            f"{case.workload}:{case.rows}:{case.variant}",
            f"{case.workload}:{case.rows}:{case.variant}:{case.width}",
            f"{case.workload}:{case.rows}:{case.variant}:{case.width}:{case.depth}",
            ":".join(map(str, case)),
        }
        if cases and case_ids.isdisjoint(cases):
            continue
        selected = tuple(route for route in routes if not engines or route in engines)
        if selected:
            yield case, selected


def uses_nested_json_output(case, engine):
    return case.workload == "json_output" and engine == "native_json"


def digest(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def digest_arrow(batch):
    digest_ = hashlib.sha256(batch.schema.serialize().to_pybytes())
    for column in batch.columns:
        digest_.update(str(column.type).encode())
        for buffer in column.buffers():
            if buffer is None:
                digest_.update(b"\xff")
                continue
            digest_.update(b"\x00")
            digest_.update(len(buffer).to_bytes(8, "little"))
            digest_.update(memoryview(buffer))
    return digest_.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--suite",
        choices=("all", "primary", "peers", "controls", "flat", "json", "msgspec", "output-work"),
        default="all",
    )
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--reps", type=int, default=5)
    parser.add_argument(
        "--round-offset", type=int, default=0, help="rotate which engine runs first in the initial round"
    )
    parser.add_argument("--max-rows", type=int, default=5_000_000)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--baseline-python", type=Path)
    parser.add_argument("--baseline-wheel", type=Path)
    parser.add_argument("--previous-python", type=Path)
    parser.add_argument("--previous-wheel", type=Path)
    parser.add_argument("--previous-revision")
    parser.add_argument("--previous-source-patch-sha256", type=parse_sha256)
    parser.add_argument(
        "--previous-engine",
        action="append",
        choices=ENGINE_CHOICES,
        help="measure this engine on the predecessor. Repeat to select several",
    )
    parser.add_argument("--wheel-source-revision")
    parser.add_argument("--wheel-source-patch-sha256", type=parse_sha256)
    parser.add_argument("--build-flags", default="python scripts/build_adapter_wheels.py")
    parser.add_argument(
        "--large-string-cache",
        action="store_true",
        help="enable the larger cache for the candidate's native nested JSON output cases",
    )
    parser.add_argument(
        "--case",
        action="append",
        metavar="WORKLOAD:ROWS:VARIANT[:WIDTH[:DEPTH[:MAX_ERRORS]]]",
        help="run only this case; repeat to select several cases",
    )
    parser.add_argument(
        "--engine",
        action="append",
        choices=ENGINE_CHOICES,
        help="run only this engine; repeat to select several engines",
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--worker", nargs=3, help=argparse.SUPPRESS)
    parser.add_argument("--preflight", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--package-path", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker or args.preflight:
        if args.package_path is None:
            parser.error("benchmark workers require a verified installation path")

        require_licanius_installation(args.package_path, "json")
        if args.preflight:
            preflight()
        else:
            worker(args, parser)
        return
    if (
        not args.output
        or not args.wheel
        or min(args.reps, args.rounds, args.max_rows) < 1
    ):
        parser.error("--wheel, --output and positive run sizes are required")
    if bool(args.baseline_python) != bool(args.baseline_wheel):
        parser.error("--baseline-python and --baseline-wheel must be provided together")
    if bool(args.previous_python) != bool(args.previous_wheel):
        parser.error("--previous-python and --previous-wheel must be provided together")
    if args.previous_wheel and not args.previous_revision:
        parser.error("--previous-revision is required with --previous-wheel")
    if args.previous_engine and not args.previous_wheel:
        parser.error("--previous-engine requires --previous-wheel")
    selected = list(selected_work_items(args.suite, args.max_rows, args.case, args.engine))
    if args.large_string_cache and not any(
        uses_nested_json_output(case, engine)
        for case, engines in selected
        for engine in engines
    ):
        parser.error("--large-string-cache requires a selected native nested JSON output case")
    if not selected:
        parser.error("no benchmark cases match the selected suite, rows, cases, and engines")
    with tempfile.TemporaryDirectory(prefix="licanius-phase-07-wheels-") as directory:
        run_cases(args, parser, selected, Path(directory))


def run_cases(args, parser, selected, directory):
    import psutil

    repo = Path(__file__).resolve().parents[1]
    source_revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=repo, text=True
    ).strip()
    source_patch = subprocess.check_output(
        [
            "git",
            "diff",
            "--binary",
            "HEAD",
            "--",
            "crates",
            "api",
            "python",
        ],
        cwd=repo,
    )
    installations = {}
    for label, python, wheel in (
        ("candidate", sys.executable, args.wheel),
        ("previous_phase_0_7_candidate", args.previous_python, args.previous_wheel),
        ("baseline", args.baseline_python, args.baseline_wheel),
    ):
        if wheel is not None:
            snapshot = directory / label / "site"
            try:
                artifact = snapshot_licanius(python, wheel, snapshot)
            except (OSError, ValueError, BadZipFile, subprocess.CalledProcessError) as error:
                parser.error(str(error))
            installations[label] = (snapshot, snapshot_environment(snapshot), artifact)

    candidate = {
        **installations["candidate"][2],
        "source_revision": args.wheel_source_revision or source_revision,
        "source_patch_sha256": args.wheel_source_patch_sha256
        or hashlib.sha256(source_patch).hexdigest(),
        "build_flags": args.build_flags,
    }
    previous = None
    if args.previous_wheel:
        previous = {
            **installations["previous_phase_0_7_candidate"][2],
            "source_revision": args.previous_revision,
            "source_patch_sha256": args.previous_source_patch_sha256
            or hashlib.sha256(b"").hexdigest(),
            "build_flags": args.build_flags,
        }
    baseline = None
    if args.baseline_wheel:
        baseline = installations["baseline"][2]
        baseline["source_commit"] = verified_revision(args.baseline_wheel, baseline)
    snapshot, env, _ = installations["candidate"]
    subprocess.run(
        [sys.executable, __file__, "--preflight", "--package-path", str(snapshot)],
        env=env, check=True,
    )
    evidence = {
        "complete": False,
        "suite": args.suite,
        "rounds": args.rounds,
        "reps": args.reps,
        "max_rows": args.max_rows,
        "cap": CAP,
        "workers": 1,
        "source_commit": source_revision,
        "runner_sha256": digest(Path(__file__)),
        "candidate": candidate,
        "previous_phase_0_7_candidate": previous,
        "baseline": baseline,
        "host": {
            "platform": platform.platform(),
            "cpu": platform.processor(),
            "logical_cpus": psutil.cpu_count(),
            "ram_bytes": psutil.virtual_memory().total,
            "available_ram_bytes_at_start": psutil.virtual_memory().available,
            "load_at_start": os.getloadavg(),
        },
        "python": sys.version,
        "dependencies": {
            package: importlib.metadata.version(package)
            for package in (
                "pydantic",
                "pydantic-core",
                "msgspec",
                "pyarrow",
                "polars",
                "psutil",
                "typing-extensions",
            )
        },
        "command": [sys.executable, *sys.argv],
        "cases": [],
        "comparison_criteria": {
            "primary": "Exact findings; compare medians and spread at 500K rows without a speed multiplier.",
            "flat_regression_investigation_threshold_percent": 15,
            "workspace": "Exact managed-byte equality at fixed schema, cap, and workers as row counts grow.",
            "release_gate_evidence": False,
        },
        "toolchain": subprocess.check_output(
            ["rustc", "-Vv"], cwd=repo, text=True
        ).strip(),
    }
    if args.suite in {"msgspec", "output-work"}:
        evidence["comparison_criteria"] = {
            "scope": "Shared fixture and observable result per case; validation policies can differ outside the fixture.",
            "acceptance": "Report latency per decision. A first-error decoder may consume only part of the input.",
            "release_gate_evidence": False,
        }
    args.output.parent.mkdir(parents=True, exist_ok=True)

    def save():
        staging = args.output.with_suffix(args.output.suffix + ".tmp")
        staging.write_text(json.dumps(evidence, indent=2) + "\n")
        staging.replace(args.output)

    with tempfile.TemporaryDirectory(prefix="licanius-07-bench-") as temp:
        for case, engines in selected:
            path = None
            work = logical_work(case)
            entry = {**case._asdict(), **work, "runs": {}}
            if args.suite in {"msgspec", "output-work"} and (
                case.workload in ACCEPTANCE_WORKLOADS or "msgspec_typed_dict" in engines
                or case.workload == "json_scan"
            ):
                comparison = COMPARABLE_WORK[case.workload]
                entry["comparison"] = {
                    "observable_result": comparison["result"],
                    "timed_routes": {engine: comparison[engine] for engine in engines},
                }
                if case.workload in ACCEPTANCE_WORKLOADS:
                    entry["fixture_failure_row"] = single_failure_row(case)
                elif case.workload == "json_scan":
                    entry["comparison"]["direct_msgspec"] = "Unavailable for this report contract"
            if case.workload.startswith(("python_", "json_")):
                path = Path(temp) / "orders.json"
                write_payload(path, case)
                entry["fixture"] = {
                    "kind": "canonical_json_fixture",
                    "json_bytes": path.stat().st_size,
                    "sha256": digest(path),
                }
            source = [("candidate", sys.executable)]
            if previous:
                source.append(("previous_phase_0_7_candidate", args.previous_python))
            if baseline and case.workload == "flat":
                source.append(("baseline", args.baseline_python))
            tasks = [
                (label, python, engine)
                for label, python in source
                for engine in engines
                if label != "previous_phase_0_7_candidate"
                or not args.previous_engine or engine in args.previous_engine
            ]
            for round_index in range(args.rounds):
                shift = (round_index + args.round_offset) % len(tasks)
                for label, python, engine in tasks[shift:] + tasks[:shift]:
                    key = f"{label}/{engine}"
                    runs = entry["runs"].setdefault(key, [])
                    snapshot, env, _ = installations[label]
                    run = run_worker(
                        case, engine, path, python, args.reps, env=env, package_path=snapshot,
                        large_string_cache=(
                            args.large_string_cache and label == "candidate"
                            and uses_nested_json_output(case, engine)
                        ),
                    )
                    fixture_hash = run.pop("fixture_sha256")
                    fixture_kind = run.pop("fixture_kind")
                    fixture = entry.get("fixture")
                    if fixture is None:
                        entry["fixture"] = {
                            "kind": fixture_kind,
                            "sha256": fixture_hash,
                        }
                    else:
                        require(fixture["sha256"] == fixture_hash, "fixture hash consistency")
                    runs.append(run)
            for key, runs in entry["runs"].items():
                result = summary(
                    list(
                        itertools.chain.from_iterable(run["samples_ns"] for run in runs)
                    )
                )
                result["large_string_cache"] = runs[0]["large_string_cache"]
                if case.workload not in ACCEPTANCE_WORKLOADS:
                    rate = 1e9 / result["median_ns"]
                    result["rows_per_second"] = case.rows * rate
                    result["child_models_per_second"] = work["child_models"] * rate
                    source_bytes = runs[0]["source_buffer_bytes"]
                    if source_bytes is not None:
                        result["source_bytes_per_second"] = source_bytes * rate
                entry.setdefault("summary", {})[key] = result
            evidence["cases"].append(entry)
            save()
            print(
                f"{case.workload} {case.rows:,} {case.variant} "
                f"width={case.width} depth={case.depth} max_errors={case.max_errors}",
                flush=True,
            )
    evidence["complete"] = True
    save()


if __name__ == "__main__":
    main()
