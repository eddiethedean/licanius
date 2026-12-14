from __future__ import annotations

from collections.abc import Callable
import threading
import weakref
from typing import TYPE_CHECKING, Self

if TYPE_CHECKING:
    from . import CompiledSchema, ValidationModel

    _WeakModel = weakref.ref[type[ValidationModel]]
else:
    _WeakModel = weakref.ref


class _ModelRef(_WeakModel):
    """A cache key that never calls the model's metaclass comparison methods."""

    __slots__ = ("_identity",)

    _identity: int

    def __new__(
        cls, model: type[ValidationModel], on_collect: Callable[[weakref.ref[type[ValidationModel]]], None] | None = None,
    ) -> Self:
        ref = super().__new__(cls, model, on_collect)
        ref._identity = id(model)
        return ref

    def __hash__(self) -> int:
        return self._identity

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, _ModelRef):
            return NotImplemented
        if self is other:
            return True
        model = self()
        # A collected reference only compares equal to itself. Its callback
        # cannot evict a newer key even if Python reuses the model's address.
        return model is not None and model is other()


_SCHEMA_CACHE_LOCK = threading.RLock()
_SCHEMA_CACHE: dict[_ModelRef, CompiledSchema] = {}


def _discard_schema(key: weakref.ref[type[ValidationModel]]) -> None:
    if isinstance(key, _ModelRef):
        _SCHEMA_CACHE.pop(key, None)


def get_or_compile(model: type[ValidationModel]) -> CompiledSchema:
    key = _ModelRef(model)
    cached = _SCHEMA_CACHE.get(key)
    if cached is not None:
        return cached
    with _SCHEMA_CACHE_LOCK:
        cached = _SCHEMA_CACHE.get(key)
        if cached is None:
            cached = model._compile_uncached()
            _SCHEMA_CACHE[_ModelRef(model, _discard_schema)] = cached
        return cached


def clear(model: type[ValidationModel]) -> None:
    with _SCHEMA_CACHE_LOCK:
        _SCHEMA_CACHE.pop(_ModelRef(model), None)
