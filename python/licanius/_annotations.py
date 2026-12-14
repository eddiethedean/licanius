"""Resolve class annotations in their original Python declaration scope."""

from __future__ import annotations

import sys
import types
import typing
from typing import NamedTuple, get_type_hints

from . import SchemaError


def _class_in_namespace(namespace: typing.Mapping[str, object], class_path: list[str]) -> object:
    declaration = namespace.get(class_path[0])
    for name in class_path[1:]:
        if not isinstance(declaration, type):
            return None
        declaration = vars(declaration).get(name)
    return declaration


_FRAME_TOKEN = "<licanius declaration scope>"
_SCOPE_ATTR = "_licanius_declaration_scope"


class _DeclarationScope(NamedTuple):
    token: object
    names: frozenset[str]


def _declaration_frames(model: type) -> typing.Iterator[types.FrameType]:
    module = sys.modules.get(model.__module__)
    if module is None:
        return
    globalns = vars(module)
    scopes = model.__qualname__.split(".<locals>.")
    names = {".<locals>.".join(scopes[:depth]) for depth in range(1, len(scopes))}
    # Include surrounding class bodies while they are executing.
    class_path = scopes[-1].split(".")
    names.update(
        ".<locals>.".join([*scopes[:-1], ".".join(class_path[:depth])])
        for depth in range(1, len(class_path))
    )
    frame: types.FrameType | None = sys._getframe(1)
    try:
        while frame is not None:
            if frame.f_globals is globalns and frame.f_code.co_qualname in names:
                yield frame
            frame = frame.f_back
    finally:
        del frame


def _frame_names(frame: types.FrameType) -> set[str]:
    code = frame.f_code
    return set(code.co_varnames) | set(code.co_cellvars) | set(code.co_freevars) | {
        name for name in frame.f_locals if isinstance(name, str) and name.isidentifier()
    }


def _record_declaration_scope(model: type) -> None:
    declaring_scope = model.__qualname__.rsplit(".<locals>.", 1)[0]
    token = None
    names: set[str] = set()
    for frame in _declaration_frames(model):
        names.update(_frame_names(frame))
        if token is None and frame.f_code.co_qualname == declaring_scope:
            # Keep an identity for this invocation without retaining its frame,
            # locals, or any other user objects on the class.
            token = frame.f_locals.setdefault(_FRAME_TOKEN, object())
    if token is not None:
        setattr(model, _SCOPE_ATTR, _DeclarationScope(token, frozenset(names)))


def _unavailable_binding(name: str) -> typing.NoReturn:
    raise SchemaError(
        f"cannot resolve annotation name {name!r} without a unique live declaration scope"
    )


def _resolved_type_hints(model: type) -> dict[str, object]:
    """Resolve module, class, and verified function-local bindings."""
    module = sys.modules.get(model.__module__)
    globalns = vars(module) if module is not None else {}
    scopes = model.__qualname__.split(".<locals>.")
    class_path = scopes[-1].split(".")
    unavailable: set[str] = set()
    localns: dict[str, object] = {}
    namespace: typing.Mapping[str, object] = globalns
    if len(scopes) > 1:
        registered = vars(model).get(_SCOPE_ATTR)
        if isinstance(registered, _DeclarationScope):
            unavailable.update(registered.names)
        namespace = {}
        declaring_scope = ".<locals>.".join(scopes[:-1])
        for frame in _declaration_frames(model):
            bindings = frame.f_locals
            if isinstance(registered, _DeclarationScope) and bindings.get(_FRAME_TOKEN) is registered.token:
                namespace = bindings
                localns.update((name, value) for name, value in bindings.items() if name != _FRAME_TOKEN)
            elif frame.f_code.co_qualname != declaring_scope or registered is None:
                # Enclosing frames may belong to a different closure. Their
                # names can warn of shadowing but cannot supply the values.
                unavailable.update(_frame_names(frame))
        if _class_in_namespace(namespace, class_path) is not model:
            namespace = {}
    for name in class_path[:-1]:
        enclosing = namespace.get(name)
        if not isinstance(enclosing, type):
            break
        namespace = vars(enclosing)
        localns.update(namespace)
    localns.update(vars(model))
    blocked = unavailable - localns.keys()
    if blocked:
        # get_type_hints can copy the locals mapping and can choose a separate
        # globals mapping for TypedDict ForwardRefs. Explicit locals entries
        # prevent a missing lexical name from resolving through either route.
        helper = "_licanius_unavailable_binding"
        while helper in localns or helper in blocked or helper in globalns:
            helper += "_"
        localns[helper] = _unavailable_binding
        for name in blocked:
            localns[name] = typing.ForwardRef(f"{helper}({name!r})")
    return get_type_hints(model, globalns=globalns, localns=localns, include_extras=True)
