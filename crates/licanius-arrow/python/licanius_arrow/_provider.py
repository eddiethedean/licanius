"""Private protocol 2 provider for Arrow C Data and C Stream producers."""

from functools import cache, partial

from . import _arrow_native as _native

check_schema_description = _native.check_schema_description
prepare_settings = _native.prepare_settings
build_output = _native.build_output
check_validation_wire = _native.check_validation_wire
check_arrow_wire = _native.check_arrow_wire
bind_protocol = _native.bind_protocol
NativeUnsupportedInputError = _native.NativeUnsupportedInputError
schema_probe = _native.schema_probe
NativeMemoryBudgetError = _native.NativeMemoryBudgetError
NativeProducerError = _native.NativeProducerError
own_schema = _native.own_schema
open_raw_array = _native.open_raw_array
open_raw_stream = _native.open_raw_stream
schema_column_names = _native.schema_column_names


def _plan(schema):
    scalar = [dict(rule) if rule is not None else None for rule in schema.scalar_rules]
    predicates = [
        (rule_id, path, fail_null, list(steps))
        for rule_id, path, fail_null, steps in schema.predicates
    ]
    return _native.ArrowPlan(
        schema.fields, schema.storage, scalar if any(scalar) else None, schema.nested_tree,
        list(schema.exact_rules) if any(schema.exact_rules) else None, predicates or None,
        list(schema.dataset_rules) or None, list(schema.rejected_names) or None,
    )


def _unsupported(feature, path=None, rule_id=None):
    return {"kind": "unsupported", "feature": feature, "path": path, "rule_id": rule_id}


def _metadata(data):
    return {
        "kind": "metadata", "error_count": data["issue_count"], "errors": tuple(data["issues"]),
        "managed_bytes": data["managed_bytes"], "capacities": data["capacities"],
        "failure_summary": data.get("failure_summary"),
    }


def _failure(error):
    data = _native.failure_data(error)
    if data["failure"] == "schema_mismatch":
        return _metadata(data["detail"])
    return {"kind": "failure", "code": data["failure"], "detail": data["detail"], "cause": data["cause"]}


def _prepare(schema, options, operation, get_plan, *, text=False):
    # Report unsupported requests first so they never depend on PyArrow.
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
    output = "max_output_bytes" in kwargs
    if output:
        _native.require_pyarrow()

    # Bind the validation arguments once. The general keyword call
    # remains available for other operations and option sets.
    if operation == "validate_many" and kwargs.keys() == {
        "max_errors", "memory_budget", "max_batches", "workers", "summarize",
    }:
        max_errors = kwargs["max_errors"]
        memory_budget = kwargs["memory_budget"]
        max_batches = kwargs["max_batches"]
        workers = kwargs["workers"]
        summarize = kwargs["summarize"]

        def validate(source, *, after_batch=None):
            try:
                if after_batch is not None:
                    return method(source, max_errors, memory_budget, max_batches, workers, summarize,
                                  after_batch=after_batch)
                return method(source, max_errors, memory_budget, max_batches, workers, summarize)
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
        except ImportError as error:
            if text:
                raise
            return _failure(error)
        except Exception as error:
            failure = _failure(error)
            if output and failure["kind"] == "metadata":
                return failure, None
            return failure
        if operation in ("estimate_workspace", "estimate_arrow_text"):
            return {"kind": "estimate", **_native.workspace_data(result)}
        if operation == "estimate_metadata":
            return {"kind": "estimate", **result}
        if operation == "check_schema":
            return _metadata(_native.schema_data(result))
        if operation == "arrow_text" and not output:
            return result[0]
        return result

    return run


class _Provider:
    name = "arrow"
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
        return _prepare(schema, options, "validate_many", self._get_plan)

    def next_checked_array(self, schema, options):
        return self._get_plan(schema).next_checked_array

    def check_schema(self, schema, options):
        return _prepare(schema, options, "check_schema", self._get_plan)

    def check_text_schema(self, schema, options):
        return _prepare(schema, options, "check_schema", self._get_plan, text=True)

    def validate_text(self, schema, options):
        return _prepare(schema, options, "arrow_text", self._get_plan, text=True)

    def coerce_text(self, schema, options):
        return _prepare(schema, options, "arrow_text", self._get_plan, text=True)

    def estimate_workspace(self, schema, options):
        if options["mode"] == "arrow_metadata":
            layouts = options["text_sources"]
            return _prepare(
                schema, {"max_errors": options["max_errors"], "text_sources": layouts},
                "estimate_metadata", self._get_plan, text=layouts is not None,
            )
        arrow_options = {key: options[key] for key in ("max_errors", "workers", "summarize")}
        if options["mode"] != "arrow":
            arrow_options.update(mode=options["mode"], text_sources=options["text_sources"])
            return _prepare(schema, arrow_options, "estimate_arrow_text", self._get_plan, text=True)
        return _prepare(schema, arrow_options, "estimate_workspace", self._get_plan)


ADAPTER = _Provider()
