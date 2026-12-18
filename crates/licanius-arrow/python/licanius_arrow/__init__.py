"""Internal provider for Arrow C Data and C Stream producers."""

from functools import cache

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


def _unsupported(feature, path=None, rule_id=None):
    return {"unsupported": feature, "path": path, "rule_id": rule_id}


def _prepare(schema, options, operation, get_plan, *, text=False):
    if "max_output_bytes" in options:
        _native.require_pyarrow()
    if text and schema.dataset_rules:
        return _unsupported("ordered_dataset", rule_id=schema.dataset_rules[0][1])
    kwargs = dict(options)
    plan = get_plan(schema)
    if text:
        layouts = dict(kwargs["text_sources"])
        kwargs["text_sources"] = layouts
        blocker = plan.text_capability(layouts)
        if blocker is not None:
            feature, path = blocker
            return _unsupported(feature, tuple(path) if path else None)
    else:
        path = plan.field_name_blocker()
        if path is not None:
            return _unsupported("arrow_field_name", tuple(path) or None)
    method = getattr(plan, operation)

    def run(*source):
        try:
            result = method(*source, **kwargs)
        except MemoryError:
            raise
        except ImportError as error:
            if text:
                raise
            return _native.failure_data(error)
        except Exception as error:
            return _native.failure_data(error)
        if operation in ("estimate_workspace", "estimate_arrow_text"):
            return _native.workspace_data(result)
        if operation == "check_schema":
            return _native.schema_data(result)
        if operation == "arrow_text":
            if "max_output_bytes" in kwargs:
                return result
            return result[0]
        return result

    return run


class _Provider:
    name = "arrow"
    version = 1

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
        return _prepare(schema, options, "validate_many", self._get_plan)

    def check_schema(self, schema, options):
        return _prepare(schema, options, "check_schema", self._get_plan)

    def validate_text(self, schema, options):
        return _prepare(schema, options, "arrow_text", self._get_plan, text=True)

    def coerce_text(self, schema, options):
        return _prepare(schema, options, "arrow_text", self._get_plan, text=True)

    def estimate_workspace(self, schema, options):
        arrow_options = {key: options[key] for key in ("max_errors", "workers", "summarize")}
        if options["mode"] != "arrow":
            arrow_options.update(mode=options["mode"], text_sources=options["text_sources"])
            return _prepare(schema, arrow_options, "estimate_arrow_text", self._get_plan, text=True)
        return _prepare(schema, arrow_options, "estimate_workspace", self._get_plan)


ADAPTER = _Provider()
