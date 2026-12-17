"""Internal provider for raw UTF-8 JSON documents."""

from . import _json_native as _native


def _rejection(feature, path=None, rule_id=None):
    return {"unsupported": feature, "path": path, "rule_id": rule_id}


def _plan(schema):
    scalar = [dict(rule) if rule is not None else None for rule in schema.scalar_rules]
    predicates = [
        (rule_id, path, fail_null, list(steps))
        for rule_id, path, fail_null, steps in schema.predicates
    ]
    return _native.JsonPlan(
        schema.fields, schema.storage, scalar if any(scalar) else None, schema.nested_tree,
        list(schema.exact_rules) if any(schema.exact_rules) else None, predicates or None,
    )


def _prepare(schema, options, operation, coerce):
    if schema.dataset_rules:
        return _rejection("ordered_dataset", rule_id=schema.dataset_rules[0][1])
    plan = _plan(schema)
    rejection = plan.capability(coerce)
    if rejection is not None:
        feature, path = rejection
        return _rejection(feature, tuple(path))
    kwargs = dict(options)
    method = getattr(plan, operation)

    def run(*source):
        try:
            result = method(*source, **kwargs)
        except MemoryError:
            raise
        except Exception as error:
            return _native.failure_data(error)
        if operation == "estimate_workspace":
            return _native.workspace_data(result, "json")
        if operation == "coerce_json":
            data, output = result
            return _native.validation_data(data, "json"), output
        return _native.validation_data(result, "json")

    return run


class _Provider:
    name = "json"
    version = 1

    @staticmethod
    def validate(schema, options):
        return _prepare(schema, options, "validate_json", options["coerce"])

    @staticmethod
    def coerce(schema, options):
        return _prepare(schema, options, "coerce_json", True)

    @staticmethod
    def estimate_workspace(schema, options):
        json_options = {key: options[key] for key in ("mode", "max_errors", "large_string_cache")}
        return _prepare(schema, json_options, "estimate_workspace", options["mode"] != "json")


ADAPTER = _Provider()
