"""Internal provider for exact Python records."""

from . import _records_native as _native

check_schema_description = _native.check_schema_description
render_issue_path = _native.render_issue_path


def _rejection(feature, path=None, rule_id=None):
    return {"unsupported": feature, "path": path, "rule_id": rule_id}


def _leaves(node, path=()):
    match node[0]:
        case "scalar":
            yield node[1], path
        case "list":
            yield from _leaves(node[3][2], path)
        case "struct":
            for name, child in node[1]:
                yield from _leaves(child[2], (*path, name))


def _name(segment):
    prefix = segment[:256].encode("utf-8")
    if len(segment) > 256 or len(prefix) > 256:
        return prefix[:253].decode("utf-8", errors="ignore") + "…"
    return segment


def _capability(schema):
    if schema.dataset_rules:
        return _rejection("ordered_dataset", rule_id=schema.dataset_rules[0][1])
    if not any(schema.exact_rules):
        return None
    leaves = (
        ((index, (field[0],)) for index, field in enumerate(schema.fields))
        if schema.nested_tree is None else _leaves(schema.nested_tree)
    )
    for index, path in leaves:
        rule = schema.exact_rules[index]
        if rule is None:
            continue
        layout = rule[0]
        if layout.startswith("ts") and layout[4:] not in ("", "UTC"):
            return _rejection("record_timestamp_timezone", tuple(_name(key) for key in path[:16]))
    return None


def _plan(schema, interval_types):
    scalar = [dict(rule) if rule is not None else None for rule in schema.scalar_rules]
    predicates = [
        (rule_id, path, fail_null, list(steps))
        for rule_id, path, fail_null, steps in schema.predicates
    ]
    return _native.RecordPlan(
        schema.fields, schema.storage, scalar if any(scalar) else None, schema.nested_tree,
        list(schema.exact_rules) if any(schema.exact_rules) else None, predicates or None, interval_types,
    )


def _capacities(data):
    result = [
        ("report", data["report_bytes"]),
        ("row_field_slots", data["field_view_bytes"]),
        ("sample_records", data["sample_bytes"]),
        ("extra_key_samples", data.get("extra_sample_bytes", 0)),
    ]
    if data.get("conversion_bytes"):
        result.append(("conversion_values", data["conversion_bytes"]))
    result.append(("schema_compatibility", data["schema_bytes"]))
    for key, label in (
        ("predicate_bytes", "predicates"),
        ("summary_bytes", "failure_summary"),
        ("exact_arithmetic_bytes", "exact_arithmetic"),
        ("text_scratch_bytes", "text_scratch"),
    ):
        if data.get(key):
            result.append((label, data[key]))
    return tuple(result)


def _issue(item):
    row, index, field, code, *details = item
    return {
        "row": row, "field_index": index, "field": field, "code": code,
        "path": details[0] if details else None,
        "path_truncated": details[1] if len(details) > 1 else False,
        "component": details[2] if len(details) > 2 else None,
        "rule_id": details[3] if len(details) > 3 else None,
    }


def _validation(data):
    summary = data.get("failure_summary")
    return {
        "rows_examined": data["rows_examined"], "error_count": data["error_count"],
        "errors": tuple(map(_issue, data["errors"])),
        "managed_bytes": data["managed_bytes"], "capacities": _capacities(data),
        "requested_workers": 1, "effective_workers": data["effective_workers"],
        "simd_backends": (), "failure_summary": None if summary is None else tuple(summary),
    }


def _workspace(data):
    return {
        "required_bytes": data["required_bytes"], "capacities": _capacities(data),
        "estimate": data["estimate"], "effective_workers_upper_bound": 1,
    }


def _failure(error):
    if isinstance(error, _native.NativeLimitExceededError):
        code, detail = "limit", (error.limit_name, error.limit)
    elif isinstance(error, _native.NativeMemoryBudgetError):
        code, detail = "memory_budget", (getattr(error, "required_bytes", None), error.budget_bytes)
    elif isinstance(error, _native.NativeUnsupportedInputError):
        code, detail = "unsupported_input", str(error)
    elif isinstance(error, _native.NativeInvalidOptionError):
        code, detail = "invalid_option", str(error)
    elif isinstance(error, _native.NativeCountOverflowError):
        code, detail = "count_overflow", str(error)
    elif isinstance(error, _native.NativeSchemaError):
        code, detail = "invalid_schema", str(error)
    elif isinstance(error, _native.NativeProducerError):
        code, detail = "producer", str(error)
    else:
        code, detail = "producer", "producer or export callback failed"
    return {"failure": code, "detail": detail, "cause": error}


def _prepare(schema, options, name, interval_types):
    rejection = _capability(schema)
    if rejection is not None:
        return rejection
    plan = _plan(schema, interval_types)
    method = getattr(plan, name)
    kwargs = dict(options)

    def run(*source):
        try:
            result = method(*source, **kwargs)
        except MemoryError:
            raise
        except Exception as error:
            return _failure(error)
        if name == "estimate_workspace":
            return _workspace(result)
        if name == "coerce_rows":
            data, output = result
            return _validation(data), output
        return _validation(result)

    return run


class _Provider:
    name = "records"
    version = 1

    def __init__(self, interval_types=None):
        self._interval_types = interval_types

    def bind_interval_types(self, interval_types):
        return type(self)(interval_types)

    def validate(self, schema, options):
        return _prepare(schema, options, "validate_rows", self._interval_types)

    def validate_one(self, schema, options):
        return _prepare(schema, options, "validate_row", self._interval_types)

    def coerce(self, schema, options):
        return _prepare(schema, options, "coerce_rows", self._interval_types)

    def estimate_workspace(self, schema, options):
        row_options = {key: options[key] for key in ("mode", "max_errors", "summarize")}
        return _prepare(schema, row_options, "estimate_workspace", self._interval_types)


ADAPTER = _Provider()
