"""Internal provider for exact Python records."""

from . import _records_native as _native

check_schema_description = _native.check_schema_description
render_issue_path = _native.render_issue_path
check_issue_prefix = _native.check_issue_prefix


def _rejection(feature, path=None, rule_id=None):
    return {"unsupported": feature, "path": path, "rule_id": rule_id}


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


def _prepare(schema, options, name, interval_types):
    if schema.dataset_rules:
        return _rejection("ordered_dataset", rule_id=schema.dataset_rules[0][1])
    plan = _plan(schema, interval_types)
    rejection = plan.capability()
    if rejection is not None:
        feature, path = rejection
        return _rejection(feature, tuple(path))
    kwargs = dict(options)
    method = getattr(plan, name)

    def run(*source):
        try:
            result = method(*source, **kwargs)
        except MemoryError:
            raise
        except Exception as error:
            return _native.failure_data(error)
        if name == "estimate_workspace":
            return _native.workspace_data(result, "rows")
        if name == "coerce_rows":
            data, output = result
            return _native.validation_data(data, "rows"), output
        return _native.validation_data(result, "rows")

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
