"""Validation models and their immutable compiled snapshots."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from typing import TYPE_CHECKING, ClassVar, Literal, Never

from ._dataset import DatasetRule
from ._predicates import ItemPredicate, RowPredicate
from ._errors import SchemaError
from ._field import Projection, _Exclude, _Extend
from . import _schema_cache

if TYPE_CHECKING:
    from ._adapter_protocol import JsonBinding, SchemaDescription
    from ._compiled import StructBinding, WireMode, _Binder
    from ._model import ModelResolver
    from ._providers import PlanCache


def _json_bindings(root: StructBinding) -> tuple[JsonBinding, ...]:
    """Mirror the native tree's first visit to each shared struct definition."""
    result: list[JsonBinding] = []
    seen: set[StructBinding] = set()

    def visit(struct: StructBinding) -> None:
        if struct in seen:
            return
        seen.add(struct)
        result.append((
            struct.extra == "ignore",
            tuple((field.spellings, field.name if field.alias and not field.allow_name else None)
                  for field in struct.active),
            tuple((name, (field.if_present or struct.extra) == "ignore")
                  for field in struct.fields if not field.active for name in field.reserved),
        ))
        for field in struct.active:
            node = field.node
            while node.item is not None:
                node = node.item
            if node.struct is not None:
                visit(node.struct)

    visit(root)
    return tuple(result)


class _Wire:
    """One native lowering of a compiled model, keyed by its wire names."""

    __slots__ = ("description", "plans", "mode")

    def __init__(self, description: SchemaDescription, mode: WireMode):
        from ._providers import PlanCache

        self.description = description
        self.plans: PlanCache = PlanCache()
        self.mode = mode


class CompiledSchema:
    """Immutable compiled model. Construct instances with ``Model.compile()``."""

    __slots__ = (
        "_model_name", "_fields", "_binding", "_predicates", "_dataset_rules",
        "_wires", "_family", "_excluded_error", "_prepared", "__weakref__",
    )

    _model_name: str
    _fields: tuple[str, ...]
    if TYPE_CHECKING:
        _binding: StructBinding
    _predicates: tuple[RowPredicate | ItemPredicate, ...]
    _dataset_rules: tuple[DatasetRule, ...]
    _wires: dict[str, _Wire]
    _family: str | None
    # Why an excluded declaration cannot be stored in a portable contract.
    _excluded_error: str | None
    # Prepared reader operations, keyed by adapter, settings and request.
    _prepared: dict[object, object]

    if TYPE_CHECKING:
        def __init__(self, *, _private: Never) -> None: ...
    else:
        def __init__(self, *_: object, **__: object) -> None:
            raise TypeError("construct a CompiledSchema with Model.compile()")

    @classmethod
    def _create(
        cls, binding: StructBinding, predicates: tuple[RowPredicate | ItemPredicate, ...],
        dataset_rules: tuple[DatasetRule, ...], wires: dict[str, _Wire | SchemaError],
        excluded_error: str | None = None,
    ) -> CompiledSchema:
        schema = object.__new__(cls)
        setter = object.__setattr__
        setter(schema, "_model_name", binding.model_name)
        setter(schema, "_fields", tuple(item.name for item in binding.active))
        setter(schema, "_binding", binding)
        setter(schema, "_predicates", predicates)
        setter(schema, "_dataset_rules", dataset_rules)
        setter(schema, "_wires", wires)
        setter(schema, "_family", binding.family)
        setter(schema, "_excluded_error", excluded_error)
        setter(schema, "_prepared", {})
        return schema

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("CompiledSchema instances are immutable")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("CompiledSchema instances are immutable")

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def fields(self) -> tuple[str, ...]:
        """Active top-level Python field names in model order."""
        return self._fields

    def __repr__(self) -> str:
        return f"CompiledSchema({self._model_name}, fields={self.fields!r})"

    def _wire(self, mode: WireMode) -> _Wire:
        wire = self._wires.get(mode)
        if wire is None:
            # A simple binding spells every key the same way in both modes.
            wire = self._wires["direct"]
        if isinstance(wire, SchemaError):
            raise SchemaError(str(wire)) from wire
        return wire

    @property
    def _preferred_mode(self) -> WireMode:
        return "direct" if self._binding.simple else "canonical"


def _lower(
    model: type, binding: StructBinding, predicates: tuple[RowPredicate | ItemPredicate, ...],
    dataset_rules: tuple[DatasetRule, ...], binder: _Binder, mode: WireMode,
) -> SchemaDescription:
    from ._compiled import _WireFields, translate_dataset_rules, translate_predicates
    from ._compiler import compile_model
    from ._dataset import lower_dataset_rules
    from ._predicates import lower_predicates

    wired_predicates = translate_predicates(binding, predicates, mode)
    rules = translate_dataset_rules(binding, dataset_rules, mode)
    description = compile_model(
        model, _WireFields(ValidationModel, binder, mode),
        lower_predicates(wired_predicates) if wired_predicates else None,  # type: ignore[arg-type]
        lower_dataset_rules(rules) if rules else None,  # type: ignore[arg-type]
    )
    if mode != "direct":
        return description
    # Direct keys are aliases; a top-level Python name hidden by an alias is
    # rejected natively, so its count never depends on retained findings.
    keys = {item.key(mode) for item in binding.active}
    rejected = tuple(
        (item.name, index) for index, item in enumerate(binding.active)
        if item.alias is not None and not item.allow_name and item.name not in keys
    )
    return dataclasses.replace(description, rejected_names=rejected) if rejected else description


class ValidationModel:
    """Base for ordered declarative models. Models describe data and are never instantiated.

    Pass ``extra="ignore"`` in the class statement to drop undeclared keys and
    columns. The default ``extra="forbid"`` reports them.

    Pass ``project={...}`` in the class statement to extend or exclude inherited
    fields by Python name using ``extend()`` and ``exclude()``.
    """

    if TYPE_CHECKING:
        __licanius_family__: ClassVar[str | None] = None
    else:
        __licanius_family__ = None

    def __init_subclass__(
        cls, *, extra: Literal["forbid", "ignore"] | None = None,
        project: Mapping[str, Projection] | None = None,
        **kwargs: object,
    ) -> None:
        super().__init_subclass__(**kwargs)
        if extra is not None and (type(extra) is not str or extra not in ("forbid", "ignore")):
            raise SchemaError("extra must be 'forbid' or 'ignore'")
        type.__setattr__(cls, "__licanius_extra__", extra)
        if project is not None:
            if not isinstance(project, Mapping):
                raise SchemaError("project requires a mapping of Python field names")
            projections = tuple((name, projection) for name, projection in project.items())
            for name, projection in projections:
                if type(name) is not str or not name or name.startswith("__"):
                    raise SchemaError("project keys must be nonempty Python field names")
                if not isinstance(projection, (_Extend, _Exclude)):
                    raise SchemaError("project values must come from extend() or exclude()")
            type.__setattr__(cls, "__licanius_project__", projections)
        if "." in cls.__qualname__:
            from ._annotations import _record_declaration_scope

            _record_declaration_scope(cls)

    if TYPE_CHECKING:
        def __init__(self, *, _private: Never) -> None: ...
    else:
        def __init__(self, *_: object, **__: object) -> None:
            raise TypeError("ValidationModel classes declare schemas and cannot be instantiated")

    @classmethod
    def compile(
        cls, *, predicates: tuple[RowPredicate | ItemPredicate, ...] = (),
        dataset_rules: tuple[DatasetRule, ...] = (),
    ) -> CompiledSchema:
        """Compile the model, optionally with explicit row, item and dataset rules."""
        if type(predicates) is tuple and not predicates and type(dataset_rules) is tuple and not dataset_rules:
            return _schema_cache.get_or_compile(cls)
        return _compile(cls, predicates, dataset_rules)

    @classmethod
    def _compile_uncached(cls) -> CompiledSchema:
        return _compile(cls, (), ())

    @classmethod
    def clear_schema_cache(cls) -> None:
        """Forget this model's default compiled snapshot. Existing snapshots stay usable."""
        _schema_cache.clear(cls)


def _compile(
    model: type, predicates: tuple[RowPredicate | ItemPredicate, ...], dataset_rules: tuple[DatasetRule, ...],
) -> CompiledSchema:
    from ._compiled import _Binder
    from ._model import ModelResolver

    if not isinstance(model, type) or not issubclass(model, ValidationModel) or model is ValidationModel:
        raise SchemaError("compile a ValidationModel subclass")
    if type(predicates) is not tuple or type(dataset_rules) is not tuple:
        raise SchemaError("predicates and dataset_rules must be exact tuples")
    resolver = ModelResolver(ValidationModel)
    return _compile_resolved(model, predicates, dataset_rules, _Binder(resolver))


def _check_excluded(binder: _Binder) -> None:
    """Check each excluded declaration as a single-field schema."""
    from ._compiled import _WireFields
    from ._compiler import compile_model

    for owner, binding in binder.memo.items():
        for field in binding.fields:
            if not field.active:
                compile_model(binder.resolver._resolved[owner].model, _WireFields(
                    ValidationModel, binder, "canonical", excluded=(owner, field),
                ))


def _compile_resolved(
    model: type, predicates: tuple[RowPredicate | ItemPredicate, ...],
    dataset_rules: tuple[DatasetRule, ...], binder: _Binder,
    *, model_name: str | None = None,
) -> CompiledSchema:
    from ._compiled import check_model_families

    binding = binder.model(model)
    if model_name is not None:
        binding = dataclasses.replace(binding, model_name=model_name)
    check_model_families(binding)
    # A model may exclude a field that Licanius cannot validate. Only portable
    # contracts carry excluded declarations, so export and load reject them.
    excluded_error = None
    try:
        _check_excluded(binder)
    except SchemaError as error:
        excluded_error = str(error)
    # Lower every wire mode now, while the classes are at hand, so the snapshot
    # never re-reads annotations and never keeps a model class alive.
    preferred: WireMode = "direct" if binding.simple else "canonical"
    wires: dict[str, _Wire | SchemaError] = {
        preferred: _Wire(_lower(model, binding, predicates, dataset_rules, binder, preferred), preferred),
    }
    if preferred == "canonical":
        mode: WireMode = "canonical_json"
        canonical = wires[preferred]
        assert isinstance(canonical, _Wire)
        wires[mode] = _Wire(dataclasses.replace(canonical.description, json_bindings=_json_bindings(binding)), mode)
        try:
            wires["direct"] = _Wire(
                _lower(model, binding, predicates, dataset_rules, binder, "direct"), "direct",
            )
        except SchemaError as error:
            wires["direct"] = error
    return CompiledSchema._create(binding, predicates, dataset_rules, wires, excluded_error)
