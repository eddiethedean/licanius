"""Private protocol 2 provider for exact Python records."""

from functools import cache, partial

from . import _records_native as _native

check_schema_description = _native.check_schema_description
prepare_settings = _native.prepare_settings
build_output = _native.build_output
render_issue_path = _native.render_issue_path
capability_path_fits = _native.capability_path_fits
check_validation_wire = _native.check_validation_wire
new_embedded_json_parser = _native.EmbeddedJsonParser
embedded_json_workspace = _native.embedded_json_workspace
supports_repeat_output = _native.RecordPlan.SUPPORTS_REPEAT_OUTPUT
supports_strict_output = _native.RecordPlan.SUPPORTS_STRICT_OUTPUT


def _rejection(feature, path=None, rule_id=None):
    return {"kind": "unsupported", "feature": feature, "path": path, "rule_id": rule_id}


def _failure(error):
    data = _native.failure_data(error)
    return {"kind": "failure", "code": data["failure"], "detail": data["detail"], "cause": data["cause"]}


def decode_embedded_json(value, budget, parser):
    try:
        return parser.decode(value, budget)
    except MemoryError:
        raise
    except Exception as error:
        return _failure(error)


def open_rows(source):
    try:
        return _native.open_rows(source)
    except MemoryError:
        raise
    except Exception as error:
        return _failure(error)


def _plan(schema, interval_types):
    scalar = [dict(rule) if rule is not None else None for rule in schema.scalar_rules]
    predicates = [
        (rule_id, path, fail_null, list(steps))
        for rule_id, path, fail_null, steps in schema.predicates
    ]
    return _native.RecordPlan(
        schema.fields, schema.storage, scalar if any(scalar) else None, schema.nested_tree,
        list(schema.exact_rules) if any(schema.exact_rules) else None, predicates or None, interval_types,
        list(schema.rejected_names) or None,
    )


def _prepare(schema, options, name, get_plan):
    if schema.dataset_rules:
        return _rejection("ordered_dataset", rule_id=schema.dataset_rules[0][1])
    plan = get_plan(schema)
    rejection = plan.capability()
    if rejection is not None:
        feature, path = rejection
        return _rejection(feature, tuple(path))
    kwargs = dict(options)
    method = getattr(plan, name)

    # Bind the validation arguments once. The general keyword call
    # remains available for other operations and option sets.
    if name == "validate_rows" and kwargs.keys() == {
        "max_errors", "memory_budget", "max_rows", "coerce", "summarize",
    }:
        max_errors = kwargs["max_errors"]
        memory_budget = kwargs["memory_budget"]
        max_rows = kwargs["max_rows"]
        coerce = kwargs["coerce"]
        summarize = kwargs["summarize"]

        def validate(source):
            try:
                return method(source, max_errors, memory_budget, max_rows, coerce, summarize)
            except MemoryError:
                raise
            except Exception as error:
                return _failure(error)

        return validate

    invoke = partial(method, **kwargs)

    def run(*source, **execution):
        try:
            result = invoke(*source, **execution)
        except MemoryError:
            raise
        except Exception as error:
            return _failure(error)
        if name == "estimate_workspace":
            return {"kind": "estimate", **_native.workspace_data(result)}
        return result

    return run


class _Provider:
    name = "records"
    version = 2

    def __init__(self, interval_types=None, schema=None):
        self._interval_types = interval_types
        self._bound_plan = cache(lambda: _plan(schema, interval_types)) if schema is not None else None

    def bind_schema(self, schema):
        return type(self)(self._interval_types, schema)

    def _get_plan(self, schema):
        if self._bound_plan is not None:
            return self._bound_plan()
        return _plan(schema, self._interval_types)

    def retained_rule_bytes(self):
        plan = self._bound_plan
        if plan is None or plan.cache_info().currsize == 0:
            return 0
        return plan().retained_rule_bytes

    def bind_interval_types(self, interval_types):
        return type(self)(interval_types)

    def validate(self, schema, options):
        return _prepare(schema, options, "validate_rows", self._get_plan)

    def validate_one(self, schema, options):
        return _prepare(schema, options, "validate_row", self._get_plan)

    def coerce(self, schema, options):
        return _prepare(schema, options, "coerce_rows", self._get_plan)

    def normalize_stream(self, schema, options):
        return _prepare(schema, options, "normalize_stream", self._get_plan)

    def estimate_workspace(self, schema, options):
        row_options = {key: options[key] for key in ("mode", "max_errors", "summarize")}
        return _prepare(schema, row_options, "estimate_workspace", self._get_plan)


ADAPTER = _Provider()
