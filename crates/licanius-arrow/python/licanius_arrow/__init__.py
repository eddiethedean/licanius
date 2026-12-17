"""Internal provider for Arrow C Data and C Stream producers."""

from . import _arrow_native as _native


def _plan(schema):
    scalar = [dict(rule) if rule is not None else None for rule in schema.scalar_rules]
    predicates = [
        (rule_id, path, fail_null, list(steps))
        for rule_id, path, fail_null, steps in schema.predicates
    ]
    return _native.ArrowPlan(
        schema.fields, schema.storage, scalar if any(scalar) else None, schema.nested_tree,
        list(schema.exact_rules) if any(schema.exact_rules) else None, predicates or None,
        list(schema.dataset_rules) or None,
    )


def _prepare(schema, options, operation):
    method = getattr(_plan(schema), operation)
    kwargs = dict(options)

    def run(*source):
        try:
            result = method(*source, **kwargs)
        except MemoryError:
            raise
        except Exception as error:
            return _native.failure_data(error)
        if operation == "estimate_workspace":
            return _native.workspace_data(result, "arrow")
        if operation == "check_schema":
            return _native.schema_data(result)
        return _native.validation_data(result, "arrow")

    return run


class _Provider:
    name = "arrow"
    version = 1

    @staticmethod
    def validate(schema, options):
        return _prepare(schema, options, "validate_many")

    @staticmethod
    def check_schema(schema, options):
        return _prepare(schema, options, "check_schema")

    @staticmethod
    def estimate_workspace(schema, options):
        if options["mode"] != "arrow":
            return {"unsupported": "operation", "path": None, "rule_id": None}
        arrow_options = {key: options[key] for key in ("max_errors", "workers", "summarize")}
        return _prepare(schema, arrow_options, "estimate_workspace")


ADAPTER = _Provider()
