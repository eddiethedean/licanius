from __future__ import annotations

from collections.abc import Callable
import threading
import weakref
from typing import TYPE_CHECKING, Self

if TYPE_CHECKING:
    from . import CompiledSchema, ValidationModel

    _WeakModel = weakref.ref[type]
else:
    _WeakModel = weakref.ref


class _ModelRef(_WeakModel):
    """A cache key that never calls the model's metaclass comparison methods."""

    __slots__ = ("_identity",)

    _identity: int

    def __new__(
        cls, model: type, on_collect: Callable[[weakref.ref[type]], None] | None = None,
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
_SLOT = "__licanius_compiled_schema__"


def get_or_compile(model: type[ValidationModel]) -> CompiledSchema:
    # Keep the default snapshot on the class itself. The snapshot refers back
    # to its model, so a dict keyed by weak references would keep both alive.
    cached = model.__dict__.get(_SLOT)
    if cached is not None:
        return cached  # type: ignore[no-any-return]
    with _SCHEMA_CACHE_LOCK:
        cached = model.__dict__.get(_SLOT)
        if cached is None:
            cached = model._compile_uncached()
            type.__setattr__(model, _SLOT, cached)
        return cached  # type: ignore[no-any-return]


def clear(model: type[ValidationModel]) -> None:
    with _SCHEMA_CACHE_LOCK:
        if _SLOT in model.__dict__:
            type.__delattr__(model, _SLOT)
