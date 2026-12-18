"""Exercise the interface using replaceable, source-free provider preparations."""

from _legacy import legacy
from dataclasses import FrozenInstanceError
from importlib import import_module
from inspect import Parameter, signature
import sys
from types import ModuleType, SimpleNamespace
from typing import Annotated

import pytest

import licanius as lc
import licanius_arrow as lca
from licanius_api import _providers
from licanius_api._adapter_protocol import ADAPTER_PROTOCOL, Adapter, Failure


class Model(lca.Model):
    qty: Annotated[lc.Int64, lc.Alias("order qty")]


def _validation():
    return {
        "rows_examined": 1, "error_count": 0, "errors": (),
        "managed_bytes": 8, "capacities": (("report", 8),),
        "requested_workers": 1, "effective_workers": 1, "simd_backends": (),
        "failure_summary": None,
    }


@pytest.fixture
def substitute(monkeypatch):
    def install(name, validate, **operations):
        module = ModuleType(f"licanius_{name}")
        module.ADAPTER = SimpleNamespace(name=name, version=ADAPTER_PROTOCOL, validate=validate, **operations)
        module.check_schema_description = lambda *args: None
        monkeypatch.setitem(sys.modules, module.__name__, module)
        _providers.adapter_for.cache_clear()
        return module

    install("records", lambda *_: lambda source: _validation())
    Model.clear_schema_cache()
    yield install
    _providers.adapter_for.cache_clear()
    Model.clear_schema_cache()


def test_interface_checks_identity_lazily_and_preserves_import_errors(substitute, monkeypatch):
    imports = []

    def load(name):
        imports.append(name)
        if name == "licanius_records":
            return import_module(name)
        if name == "licanius_arrow":
            raise ModuleNotFoundError("missing internal library", name="adapter_internal")
        raise ModuleNotFoundError("missing json adapter", name=name)

    monkeypatch.setattr(_providers, "import_module", load)
    schema = Model.compile()
    assert set(imports) == {"licanius_records"}
    imports.clear()
    with pytest.raises(TypeError, match="mode"):
        legacy(schema).estimate_workspace()
    with pytest.raises(lc.InvalidOptionError, match="unknown workspace mode"):
        legacy(schema).estimate_workspace(mode="mystery")
    with pytest.raises(lc.InvalidOptionError, match="unknown adapter"):
        legacy(schema).check_support(adapter="parquet")
    with pytest.raises(lc.InvalidOptionError, match="unknown adapter operation"):
        legacy(schema).check_support(adapter="json", operation="inspect")
    with pytest.raises(lc.InvalidOptionError, match="unknown option"):
        legacy(schema).check_support(adapter="json", summarize=False)
    with pytest.raises(lc.InvalidOptionError, match="max_errors"):
        legacy(schema).check_support(adapter="json", max_errors=2**32)
    assert imports == []
    with pytest.raises(ImportError, match=r"licanius\[json\]") as absent:
        legacy(schema).json.validate(object())
    assert absent.value.__cause__.name == "licanius_json"
    with pytest.raises(ModuleNotFoundError, match="missing internal library") as broken:
        legacy(schema).arrow.validate(object())
    assert broken.value.name == "adapter_internal"
    assert imports == ["licanius_json", "licanius_arrow"]


def test_invalid_options_cannot_reuse_the_default_plan(substitute):
    schema = Model.compile()
    assert legacy(schema).records.validate([]).valid
    with pytest.raises(lc.InvalidOptionError, match="coerce"):
        legacy(schema).records.validate([], coerce=0)
    with pytest.raises(lc.InvalidOptionError, match="max_errors"):
        legacy(schema).records.validate([], max_errors=100.0)

    substitute("arrow", lambda *_: lambda source: _validation())
    assert legacy(schema).arrow.validate(object()).valid
    with pytest.raises(lc.InvalidOptionError, match="workers"):
        legacy(schema).arrow.validate(object(), workers=True)


@pytest.mark.parametrize(("name", "version", "message"), [
    ("json", ADAPTER_PROTOCOL, "expected Licanius adapter"),
    ("arrow", ADAPTER_PROTOCOL + 1, "requires version"),
    ("arrow", True, "exact integer"),
])
def test_incompatible_provider_fails_before_preparation(substitute, name, version, message):
    def fail(*args):
        pytest.fail("incompatible provider was prepared")

    module = substitute("arrow", fail)
    module.ADAPTER = Adapter(name, version, fail)
    with pytest.raises(ImportError, match=message):
        legacy(Model.compile()).check_support(adapter="arrow")


def test_inspection_and_execution_share_a_cached_source_free_operation(substitute):
    preparations = []
    sources = []

    def prepare(description, options):
        assert description.fields[0][0] == "order qty"
        with pytest.raises(TypeError):
            options["coerce"] = True
        preparations.append(dict(options))

        def execute(source):
            sources.append(source)
            return _validation()

        return execute

    substitute("records", prepare, validate_one=prepare)
    schema = Model.compile()
    assert legacy(schema).check_support(adapter="records").supported
    assert not sources
    value = object()
    assert legacy(schema).records.validate(value).valid
    assert legacy(schema).validate_rows(value).valid
    assert sources == [value, value]
    assert len(preparations) == 1 and preparations[0]["coerce"] is False
    assert legacy(schema).records.validate_one(value, coerce=True).valid
    assert len(preparations) == 2 and preparations[-1]["coerce"] is True


def test_first_blocker_is_reused_for_direct_execution_without_touching_source(substitute):
    class Untouched:
        def __iter__(self):
            pytest.fail("iterated unsupported source")

    def prepare(description, options):
        return {"unsupported": "ordered_dataset", "path": None, "rule_id": description.dataset_rules[0][1]}

    substitute("records", prepare, coerce=prepare)
    schema = Model.compile(dataset_rules=(
        lc.Monotonic("first", lc.FieldRef("order qty")),
        lc.SequenceStep("second", lc.FieldRef("order qty")),
    ))
    report = legacy(schema).records.validate(Untouched(), max_errors=0)
    support = legacy(schema).check_support(adapter="records", max_errors=0)
    assert not support.supported and report.unsupported == support.reason
    assert support.reason.rule_id == "first"
    assert report.status == "unsupported" and report.error_count is None
    assert not report.errors and report.managed_bytes == 0
    with pytest.raises(FrozenInstanceError):
        support.supported = True
    report, output = legacy(schema).records.coerce(Untouched())
    assert report.status == "unsupported" and output is None


def test_typed_failure_preserves_cause_and_preparation_can_retry(substitute):
    attempts = 0
    cause = RuntimeError("adapter setup failed")

    def prepare(description, options):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return Failure("invalid_option", "adapter option rejected", cause)
        return lambda source: {"failure": "limit", "detail": ("max_rows", 1), "cause": cause}

    substitute("records", prepare)
    schema = Model.compile()
    with pytest.raises(lc.InvalidOptionError) as invalid:
        legacy(schema).records.validate([])
    assert invalid.value.__cause__ is cause
    assert legacy(schema).check_support(adapter="records").supported
    with pytest.raises(lc.LimitExceededError) as limit:
        legacy(schema).records.validate([])
    assert limit.value.limit_name == "max_rows" and limit.value.limit == 1
    assert limit.value.__cause__ is cause
    assert attempts == 2


def test_all_workspace_modes_and_typed_routes(substitute):
    seen = []

    def estimate(description, options):
        seen.append(dict(options))
        return lambda: {
            "required_bytes": 8, "capacities": (("report", 8),),
            "estimate": "exact", "effective_workers_upper_bound": 1,
        }

    for name in ("records", "json", "arrow"):
        substitute(name, lambda *_: lambda source: _validation(), estimate_workspace=estimate)
    schema = Model.compile()
    for mode in (
        "rows", "rows_coerce", "rows_output", "json", "json_coerce", "json_output",
        "arrow", "arrow_text", "arrow_text_output",
    ):
        options = {"text_sources": {"order qty": lc.Utf8}} if mode.startswith("arrow_text") else {}
        assert legacy(schema).estimate_workspace(mode=mode, **options).required_bytes == 8
        assert seen[-1]["mode"] == mode
        if options:
            assert seen[-1]["text_sources"] == (("order qty", "Utf8"),)
    for options in (
        {"mode": "rows", "workers": 2},
        {"mode": "json", "summarize": True},
        {"mode": "json_output", "large_string_cache": True},
        {"mode": "arrow_text"},
        {"mode": "arrow_text", "text_sources": {"qty": lca.LargeUtf8}},
        {"mode": "arrow", "text_sources": {"order qty": lca.LargeUtf8}},
    ):
        with pytest.raises(lc.InvalidOptionError):
            legacy(schema).estimate_workspace(**options)
    for legacy, typed in (
        (legacy(schema).validate_rows, schema.records.validate),
        (legacy(schema).validate_row, schema.records.validate_one),
        (legacy(schema).coerce_rows, schema.records.coerce),
        (legacy(schema).validate_many, schema.arrow.validate),
        (schema.check_schema, schema.arrow.check_schema),
        (legacy(schema).validate_arrow_text, schema.arrow.validate_text),
        (legacy(schema).coerce_arrow_text, schema.arrow.coerce_text),
        (legacy(schema).validate_json, schema.json.validate),
        (legacy(schema).coerce_json, schema.json.coerce),
    ):
        assert [
            item.replace(annotation=Parameter.empty)
            for item in signature(legacy).parameters.values()
        ] == [
            item.replace(annotation=Parameter.empty)
            for item in signature(typed).parameters.values()
        ]


@pytest.mark.parametrize("binding", ["bind_interval_types", "bind_schema"])
@pytest.mark.parametrize(("name", "version", "message"), [
    ("json", 1, "expected Licanius adapter"),
    ("records", 2, "requires version"),
])
def test_invalid_bound_provider_is_rejected(substitute, binding, name, version, message):
    def unexpected(*args):
        pytest.fail("prepared an incompatible bound provider")

    bound = SimpleNamespace(name=name, version=version, validate=unexpected)
    substitute("records", unexpected, **{binding: lambda _: bound})
    schema = Model.compile()
    with pytest.raises(ImportError, match=message):
        legacy(schema).check_support(adapter="records")
    with pytest.raises(ImportError, match=message):
        legacy(schema).records.validate(object())


def test_capability_path_with_validation_only_provider(substitute, monkeypatch):
    monkeypatch.setattr(_providers, "schema_checker", lambda _: None)
    rejection = {"unsupported": "test_rule", "path": ('a"b',), "rule_id": None}
    substitute("records", lambda *_: rejection)
    schema = Model.compile()
    inspected = legacy(schema).check_support(adapter="records")
    assert not inspected.supported and inspected.reason.path == ('a"b',)
    assert legacy(schema).records.validate(object()).unsupported == inspected.reason


@pytest.mark.parametrize(("adapter", "options", "message"), [
    ("arrow", {"workers": 3}, "requested workers"),
    ("records", {"summarize": True}, "summary availability"),
])
def test_route_rejects_execution_metadata_that_disagrees_with_request(
    substitute, adapter, options, message,
):
    substitute(adapter, lambda *_: lambda source: tuple(_validation().values()))
    schema = Model.compile()
    with pytest.raises(TypeError, match=message):
        getattr(schema, adapter).validate(object(), **options)
