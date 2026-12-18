"""Validation models and their immutable compiled snapshots."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Literal

from ._errors import SchemaError
from . import _schema_cache

if TYPE_CHECKING:
    from ._adapter_protocol import SchemaDescription
    from ._compiled import StructBinding, WireMode
    from ._dataset import DatasetRule
    from ._predicates import ItemPredicate, RowPredicate
    from ._providers import PlanCache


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
        "_model", "_model_name", "_fields", "_binding", "_predicates", "_dataset_rules",
        "_wires", "_lock", "_family", "__weakref__",
    )

    _model: type
    _binding: StructBinding
    _predicates: tuple[RowPredicate | ItemPredicate, ...]
    _dataset_rules: tuple[DatasetRule, ...]
    _wires: dict[str, _Wire]
    _family: str | None

    def __init__(self, *_: object, **__: object) -> None:
        raise TypeError("construct a CompiledSchema with Model.compile()")

    @classmethod
    def _create(
        cls, model: type, binding: StructBinding, predicates: tuple[RowPredicate | ItemPredicate, ...],
        dataset_rules: tuple[DatasetRule, ...], family: str | None,
    ) -> CompiledSchema:
        schema = object.__new__(cls)
        setter = object.__setattr__
        setter(schema, "_model", model)
        setter(schema, "_model_name", model.__name__)
        setter(schema, "_fields", tuple(item.name for item in binding.active))
        setter(schema, "_binding", binding)
        setter(schema, "_predicates", predicates)
        setter(schema, "_dataset_rules", dataset_rules)
        setter(schema, "_wires", {})
        setter(schema, "_lock", threading.RLock())
        setter(schema, "_family", family)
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
        return self._fields  # type: ignore[no-any-return]

    def __repr__(self) -> str:
        return f"CompiledSchema({self._model_name}, fields={self.fields!r})"

    def _wire(self, mode: WireMode) -> _Wire:
        wire = self._wires.get(mode)
        if wire is not None:
            return wire
        with self._lock:
            wire = self._wires.get(mode)
            if wire is None:
                wire = _Wire(_lower(self, mode), mode)
                self._wires[mode] = wire
            return wire

    @property
    def _preferred_mode(self) -> WireMode:
        return "direct" if self._binding.simple else "canonical"


def _lower(schema: CompiledSchema, mode: WireMode) -> SchemaDescription:
    from ._compiled import _Binder, _WireFields, translate_dataset_rules, translate_predicates
    from ._compiler import compile_model
    from ._dataset import lower_dataset_rules
    from ._model import ModelResolver
    from ._predicates import lower_predicates

    resolver = ModelResolver(ValidationModel)
    binder = _Binder(resolver)
    predicates = translate_predicates(schema._binding, schema._predicates, mode)
    rules = translate_dataset_rules(schema._binding, schema._dataset_rules, mode)
    return compile_model(
        schema._model, _WireFields(ValidationModel, resolver, binder, mode),
        lower_predicates(predicates) if predicates else None,  # type: ignore[arg-type]
        lower_dataset_rules(rules) if rules else None,  # type: ignore[arg-type]
    )


class ValidationModel:
    """Base for ordered declarative models. Models describe data and are never instantiated.

    Pass ``extra="ignore"`` in the class statement to drop undeclared keys and
    columns. The default ``extra="forbid"`` reports them.
    """

    __licanius_family__: str | None = None

    def __init_subclass__(cls, *, extra: Literal["forbid", "ignore"] | None = None, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)  # type: ignore[arg-type]
        if extra is not None and (type(extra) is not str or extra not in ("forbid", "ignore")):
            raise SchemaError("extra must be 'forbid' or 'ignore'")
        type.__setattr__(cls, "__licanius_extra__", extra)
        if "." in cls.__qualname__:
            from ._annotations import _record_declaration_scope

            _record_declaration_scope(cls)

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


def _model_family(model: type) -> str | None:
    families = {
        family for cls in model.__mro__
        if (family := vars(cls).get("__licanius_family__")) is not None
    }
    if len(families) > 1:
        raise SchemaError("a model hierarchy can use at most one adapter family")
    return next(iter(families), None)


def _compile(
    model: type, predicates: tuple[RowPredicate | ItemPredicate, ...], dataset_rules: tuple[DatasetRule, ...],
) -> CompiledSchema:
    from ._compiled import _Binder, iter_fields
    from ._model import ModelResolver

    if not isinstance(model, type) or not issubclass(model, ValidationModel) or model is ValidationModel:
        raise SchemaError("compile a ValidationModel subclass")
    if type(predicates) is not tuple or type(dataset_rules) is not tuple:
        raise SchemaError("predicates and dataset_rules must be exact tuples")
    resolver = ModelResolver(ValidationModel)
    binding = _Binder(resolver).model(model)
    family = _model_family(model)
    for item in iter_fields(binding):
        if item.family is not None and item.family != family:
            raise SchemaError(
                f"field {item.name!r} uses a {item.family} declaration; derive the model from that adapter's Model"
            )
    for item in iter_fields(binding):
        node = item.node
        while node.kind == "list" and node.item is not None:
            node = node.item
        if node.struct is not None and not node.struct.typed_dict:
            nested = _model_family(node.struct.model)
            if nested is not None and nested != family:
                raise SchemaError("a nested model from another adapter family needs an explicit format boundary")
    schema = CompiledSchema._create(model, binding, predicates, dataset_rules, family)
    # Lower eagerly so declaration errors surface at compile time.
    schema._wire(schema._preferred_mode)
    return schema
