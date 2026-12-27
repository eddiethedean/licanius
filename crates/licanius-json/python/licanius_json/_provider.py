"""Private protocol 2 provider for raw UTF-8 JSON documents."""

from functools import cache, partial

from . import _json_native as _native

check_schema_description = _native.check_schema_description
prepare_settings = _native.prepare_settings
build_output = _native.build_output
check_validation_wire = _native.check_validation_wire


def _rejection(feature, path=None, rule_id=None):
    return {"kind": "unsupported", "feature": feature, "path": path, "rule_id": rule_id}


def _failure(error):
    data = _native.failure_data(error)
    return {"kind": "failure", "code": data["failure"], "detail": data["detail"], "cause": data["cause"]}


def _plan(schema):
    scalar = [dict(rule) if rule is not None else None for rule in schema.scalar_rules]
    predicates = [
        (rule_id, path, fail_null, list(steps))
        for rule_id, path, fail_null, steps in schema.predicates
    ]
    return _native.JsonPlan(
        schema.fields, schema.storage, scalar if any(scalar) else None, schema.nested_tree,
        list(schema.exact_rules) if any(schema.exact_rules) else None, predicates or None,
        list(schema.rejected_names) or None, schema.json_bindings,
    )


def _prepare(schema, options, operation, get_plan):
    if schema.dataset_rules:
        return _rejection("ordered_dataset", rule_id=schema.dataset_rules[0][1])
    plan = get_plan(schema)
    rejection = plan.capability()
    if rejection is not None:
        feature, path = rejection
        return _rejection(feature, tuple(path))
    kwargs = dict(options)
    method = getattr(plan, operation)

    # Bind the validation arguments once. The general keyword call
    # remains available for other operations and option sets.
    if operation == "validate_json" and kwargs.keys() == {
        "max_errors", "memory_budget", "max_rows", "coerce",
    }:
        max_errors = kwargs["max_errors"]
        memory_budget = kwargs["memory_budget"]
        max_rows = kwargs["max_rows"]
        coerce = kwargs["coerce"]

        def validate(source):
            try:
                return method(source, max_errors, memory_budget, max_rows, coerce)
            except MemoryError:
                raise
            except Exception as error:
                return _failure(error)

        return validate

    invoke = partial(method, **kwargs)

    def run(*source):
        try:
            result = invoke(*source)
        except MemoryError:
            raise
        except Exception as error:
            return _failure(error)
        if operation == "estimate_workspace":
            return {"kind": "estimate", **_native.workspace_data(result)}
        return result

    return run


class _Provider:
    name = "json"
    version = 2

    def __init__(self, schema=None):
        self._bound_plan = cache(lambda: _plan(schema)) if schema is not None else None

    def bind_schema(self, schema):
        return type(self)(schema)

    def _get_plan(self, schema):
        if self._bound_plan is not None:
            return self._bound_plan()
        return _plan(schema)

    def retained_rule_bytes(self):
        plan = self._bound_plan
        if plan is None or plan.cache_info().currsize == 0:
            return 0
        return plan().retained_rule_bytes

    def validate(self, schema, options):
        return _prepare(schema, options, "validate_json", self._get_plan)

    def coerce(self, schema, options):
        return _prepare(schema, options, "coerce_json", self._get_plan)

    def estimate_workspace(self, schema, options):
        json_options = {key: options[key] for key in ("mode", "max_errors", "large_string_cache")}
        json_options["summarize"] = options.get("summarize", False)
        return _prepare(schema, json_options, "estimate_workspace", self._get_plan)


ADAPTER = _Provider()
