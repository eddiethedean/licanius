"""Emit a deterministic digest of results from one installed Phase 0.6 wheel."""

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
from hashlib import sha256
import json
import random

from licanius import JsonDocumentError

from run_phase_06 import compile_schema


def documents(count, seed):
    rng = random.Random(seed)
    for number in range(count):
        rows = []
        for index in range(1 + number % 4):
            digits = rng.randrange(1, 22)
            identifier = rng.randrange(10 ** (digits - 1), 10**digits)
            if number % 7 == 0:
                identifier = rng.choice([0, -1, 2**64 - 1, 2**64, 2**63, 2**53 + 1, 1e27])
            fields = [
                ("order_id", identifier),
                ("quantity", rng.choice([0, 3, "003", 65535, 65536, 3.0, False])),
                ("expedited", bool(index % 2)),
                ("note", rng.choice(["café", "\\", '"', "hi", "x" * 65, "📦", "\ud800"])),
            ]
            rng.shuffle(fields)
            row = json.dumps(dict(fields), separators=(",", ":"), ensure_ascii=number % 2 == 0)
            raw = row.encode("utf-8", errors="backslashreplace")
            if number % 3 == 0:
                raw = raw.replace(b'"order_id"', br'"\u006frder_id"')
            if number % 5 == 0 and index == 0:
                raw = raw[:-1] + br',"order_id":3}'
            if number % 13 == 0 and index == 0:
                raw = raw[:-1] + b',"extra":{"note":1,"note":2}}'
            rows.append(raw)
        payload = b"[" + b",".join(rows) + b"]"
        if number % 11 == 0:
            offset = rng.randrange(len(payload))
            payload = payload[:offset] + bytes([rng.randrange(256)]) + payload[offset + 1:]
        yield payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents", type=int, default=100_000)
    parser.add_argument("--seed", type=int, default=859)
    args = parser.parse_args()
    schema = compile_schema(True)
    digest = sha256()
    for index, payload in enumerate(documents(args.documents, args.seed)):
        cap = (0, 1, 100)[index % 3]
        for coerce in (False, True):
            try:
                if coerce:
                    report, rows = legacy(schema).coerce_json(payload, max_errors=cap)
                else:
                    report = legacy(schema).validate_json(payload, max_errors=cap)
                    rows = None
                result = [
                    report.rows_examined, report.error_count, report.truncated,
                    [(issue.row, issue.field, issue.code) for issue in report.errors], rows,
                ]
            except JsonDocumentError as error:
                result = [error.code, error.byte_offset]
            digest.update((json.dumps(result, ensure_ascii=True) + "\n").encode())
    print(json.dumps({"documents": args.documents, "seed": args.seed, "sha256": digest.hexdigest()}))


if __name__ == "__main__":
    main()
