"""Record validation differences for the Phase 0.7 msgspec peers."""

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import json
import sys
from pathlib import Path

from msgspec.json import decode

from phase_07_models import Order
from run_phase_07 import encode_order, typed_peer


def outcome(call):
    try:
        result = call()
    except Exception as error:
        return {"accepted": False, "exception": type(error).__name__}
    if hasattr(result, "errors"):
        return {
            "accepted": result.valid,
            "finding_count": result.error_count,
            "findings": [
                {"path": list(item.path), "code": item.code} for item in result.errors
            ],
        }
    if isinstance(result, tuple) and result and hasattr(result[0], "errors"):
        report, output = result
        return {
            "accepted": report.valid,
            "finding_count": report.error_count,
            "has_output": output is not None,
        }
    return {"accepted": True}


def fixtures():
    record = encode_order(0, "valid")
    base = b"[" + record + b"]"
    parsed = json.loads(base)[0]
    cases = {
        "valid": base,
        "missing_required": json.dumps(
            [{key: value for key, value in parsed.items() if key != "id"}],
            separators=(",", ":"),
        ).encode(),
        "unknown_root_key": json.dumps(
            [{**parsed, "extra": 1}], separators=(",", ":")
        ).encode(),
        "unknown_nested_key": json.dumps(
            [
                {
                    **parsed,
                    "products": [
                        {**parsed["products"][0], "extra": 1},
                        *parsed["products"][1:],
                    ],
                }
            ],
            separators=(",", ":"),
        ).encode(),
        "duplicate_known_key": b"[" + record.replace(
            b'"id":9007199254740993,',
            b'"id":9007199254740993,"id":9007199254740994,',
            1,
        ) + b"]",
        "escaped_equivalent_duplicate": b"[" + record.replace(
            b'"id":9007199254740993,',
            b'"id":9007199254740993,"i\\u0064":9007199254740994,',
            1,
        ) + b"]",
        "integer_token_for_float": base.replace(b'"price":1.5', b'"price":1', 1),
        "unsigned_64_max": base.replace(
            b'"id":9007199254740993', b'"id":18446744073709551615', 1
        ),
        "multiple_field_errors": base.replace(
            b'"id":9007199254740993', b'"id":-1', 1
        ).replace(b'"quantity":1', b'"quantity":0', 1),
        "malformed_tail": b"[" + base[1:-1] + b",",
    }
    return cases


def main():
    struct_peer = typed_peer("msgspec")
    typed_dict_peer = typed_peer("msgspec_typed_dict")
    schema = Order.compile()
    results = {}
    for name, payload in fixtures().items():
        case = {"payload_bytes": len(payload)}
        case["licanius_native_json"] = outcome(
            lambda: legacy(schema).validate_json(payload, max_errors=100)
        )
        case["msgspec_struct_json"] = outcome(
            lambda: struct_peer[2](payload, True)
        )
        case["msgspec_typed_dict_json"] = outcome(
            lambda: typed_dict_peer[2](payload, True)
        )
        case["msgspec_decode_plus_licanius_rows"] = outcome(
            lambda: legacy(schema).validate_rows(decode(payload), max_errors=100)
        )
        if name != "malformed_tail":
            decoded = json.loads(payload)
            case["stdlib_decode_plus_licanius_rows"] = outcome(
                lambda: legacy(schema).validate_rows(decoded, max_errors=100)
            )
        else:
            try:
                json.loads(payload)
            except json.JSONDecodeError as error:
                case["stdlib_decode_plus_licanius_rows"] = {
                    "accepted": False,
                    "exception": type(error).__name__,
                }
            else:
                raise RuntimeError("malformed-tail fixture unexpectedly decoded")
        results[name] = case

    encoded = json.dumps(results, indent=2, sort_keys=True) + "\n"
    if len(sys.argv) == 2:
        Path(sys.argv[1]).write_text(encoded)
    else:
        sys.stdout.write(encoded)


if __name__ == "__main__":
    main()
