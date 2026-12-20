"""Resolve class annotations in their original Python declaration scope."""

from __future__ import annotations

import inspect
import sys
import types
import typing
import weakref
from typing import Annotated, NamedTuple, get_args, get_origin, get_type_hints

from ._errors import SchemaError
from ._schema import ValidationModel
from ._schema_cache import _ModelRef


def _is_typed_dict(declaration: object) -> bool:
    if typing.is_typeddict(declaration):
        return True
    # A backported declaration brings its implementation with it. Keep the
    # backport optional on interpreters that provide our typing dependencies.
    check = getattr(sys.modules.get("typing_extensions"), "is_typeddict", None)
    return check is not None and bool(check(declaration))


_FRAME_TOKEN = "<licanius declaration scope>"
_CLASS_SCOPE = "<licanius enclosing class scope>"


class _EnclosingClassScope:
    """Track the owner without keeping its class or executing frame alive."""

    def __init__(self) -> None:
        self.owner: weakref.ReferenceType[type] | None = None
        self.names: frozenset[str] = frozenset()
        self.copies: dict[_ModelRef, frozenset[str]] = {}

    def __set_name__(self, owner: type, name: str) -> None:
        if name != _CLASS_SCOPE:
            return
        if self.owner is None:
            self.owner = weakref.ref(owner)
            self.names = frozenset(vars(owner))
            return
        original = self.owner()
        if original is not None and original is not owner:
            # Class decorators such as dataclass(slots=True) copy the marker.
            # Record names while the original is still available so collecting
            # it cannot make a previously shadowed name resolve from globals.
            self.copies.setdefault(
                _ModelRef(owner, self._discard_copy), self.names.union(vars(original)),
            )

    def _discard_copy(self, key: weakref.ref[type]) -> None:
        if isinstance(key, _ModelRef):
            self.copies.pop(key, None)


class _DeclarationScope(NamedTuple):
    token: object
    names: frozenset[str]


_DECLARATION_SCOPES: dict[_ModelRef, _DeclarationScope] = {}
_ENCLOSING_SCOPES: dict[_ModelRef, dict[str, _EnclosingClassScope]] = {}


def _discard_declaration_scope(key: weakref.ref[type]) -> None:
    if isinstance(key, _ModelRef):
        _DECLARATION_SCOPES.pop(key, None)
        _ENCLOSING_SCOPES.pop(key, None)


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
    declaring_scope, _, _ = model.__qualname__.rpartition(".<locals>.")
    scopes: dict[str, _EnclosingClassScope] = {}
    token = None
    names: set[str] = set()
    for frame in _declaration_frames(model):
        name = frame.f_code.co_qualname
        if declaring_scope:
            names.update(_frame_names(frame))
        if name == declaring_scope and token is None:
            # Identify the invocation without retaining its frame or locals.
            token = frame.f_locals.setdefault(_FRAME_TOKEN, object())
        elif name not in scopes and (
            not declaring_scope or name.startswith(declaring_scope + ".<locals>.")
        ):
            scope = frame.f_locals.setdefault(_CLASS_SCOPE, _EnclosingClassScope())
            if isinstance(scope, _EnclosingClassScope):
                scopes[name] = scope
    if not scopes and token is None:
        return
    key = _ModelRef(model, _discard_declaration_scope)
    if scopes:
        _ENCLOSING_SCOPES[key] = scopes
    if token is not None:
        _DECLARATION_SCOPES[key] = _DeclarationScope(token, frozenset(names))


def _in_subclass_hook(owner: type) -> bool:
    # __set_name__ has recorded the actual class, but Python calls
    # __init_subclass__ before assigning that class to its declaration name.
    frame: types.FrameType | None = sys._getframe(1)
    try:
        while frame is not None:
            code = frame.f_code
            if code.co_name == "__init_subclass__" and code.co_argcount:
                if frame.f_locals.get(code.co_varnames[0]) is owner:
                    return True
            frame = frame.f_back
        return False
    finally:
        del frame


def _verified_enclosing_bindings(
    model: type, root_namespace: typing.Mapping[str, object], class_path: list[str],
) -> tuple[dict[str, object], set[str]] | None:
    scopes = _ENCLOSING_SCOPES.get(_ModelRef(model), {})
    live: dict[str, dict[str, object]] = {}
    if any(scope.owner is None for scope in scopes.values()):
        for frame in _declaration_frames(model):
            name = frame.f_code.co_qualname
            scope = scopes.get(name)
            if scope is not None and scope.owner is None and frame.f_locals.get(_CLASS_SCOPE) is scope:
                live[name] = frame.f_locals

    namespace = root_namespace
    declaring_scope, separator, _ = model.__qualname__.rpartition(".<locals>.")
    scope_prefix = declaring_scope + separator
    bindings: dict[str, object] = {}
    unavailable: set[str] = set()
    copied_scope = False
    for depth, name in enumerate(class_path[:-1], start=1):
        qualified = scope_prefix + ".".join(class_path[:depth])
        frame_bindings = live.get(qualified)
        if frame_bindings is not None:
            namespace = frame_bindings
        else:
            enclosing = namespace.get(name)
            scope = scopes.get(qualified)
            if scope is None or scope.owner is None:
                return None
            owner = scope.owner()
            if owner is not None and owner is not enclosing and _in_subclass_hook(owner):
                enclosing = owner
            if not isinstance(enclosing, type):
                return None
            namespace = vars(enclosing)
            if owner is not enclosing:
                copy_names = scope.copies.get(_ModelRef(enclosing))
                if namespace.get(_CLASS_SCOPE) is not scope or copy_names is None:
                    return None
                copied_scope = True
                unavailable.update(copy_names)
            unavailable.update(scope.names)
        unavailable.update(namespace)
        bindings.update((key, value) for key, value in namespace.items() if key != _CLASS_SCOPE)
    if namespace.get(class_path[-1]) is not model:
        return None
    if copied_scope:
        unavailable.update(class_path[:-1])
        return {}, unavailable
    return bindings, set()


def _has_deferred_type(annotation: object) -> bool:
    if isinstance(annotation, (str, typing.ForwardRef)):
        return True
    args = get_args(annotation)
    if get_origin(annotation) is Annotated:
        args = args[:1]
    return any(_has_deferred_type(arg) for arg in args)


def _same_annotation(left: object, right: object) -> bool:
    if left is right:
        return True
    if type(left) is not type(right):
        return False
    if isinstance(left, str) and isinstance(right, str):
        return str.__eq__(left, right) is True
    if isinstance(left, typing.ForwardRef) and isinstance(right, typing.ForwardRef):
        # Python 3.14 can rebuild a forward reference as well as its wrapper.
        return (
            getattr(left, "__owner__", None) is getattr(right, "__owner__", None)
            and left.__forward_module__ == right.__forward_module__
            and left.__forward_arg__ == right.__forward_arg__
        )
    origin = get_origin(left)
    if origin is None or origin is not get_origin(right):
        return False
    left_args, right_args = get_args(left), get_args(right)
    if origin is Annotated:
        # Scope verification concerns the deferred type, not user metadata.
        left_args, right_args = left_args[:1], right_args[:1]
    return len(left_args) == len(right_args) and all(
        _same_annotation(a, b) for a, b in zip(left_args, right_args)
    )


def _has_class_body(declaration: type) -> bool:
    # The functional TypedDict constructor drops the factory's qualname.
    # CPython 3.13+ records the class statement's line on the class itself.
    # On 3.11/3.12 the compiler writes __module__ first in a class body,
    # whereas functional TypedDict supplies __annotations__ first. Require
    # positive evidence of class syntax before resolving deferred names.
    namespace = vars(declaration)
    if sys.version_info >= (3, 13):
        return "__firstlineno__" in namespace
    return next(iter(namespace), None) == "__module__"


def _own_typed_dict_fields(declaration: type) -> frozenset[str] | None:
    if sys.version_info < (3, 14):
        return None
    annotate = getattr(declaration, "__annotate__", None)
    # CPython's TypedDict exposes a merged annotation function. Read its
    # already-computed local field names without re-evaluating annotations.
    # Unrecognized implementations still use the conservative shape check.
    if (
        not isinstance(annotate, types.FunctionType)
        or annotate.__globals__ is not vars(typing)
        or annotate.__qualname__ != "_TypedDictMeta.__new__.<locals>.__annotate__"
    ):
        return None
    captured = inspect.getclosurevars(annotate).nonlocals
    own_fields = captured.get("own_checked_annotations")
    if captured.get("tp_dict") is declaration and type(own_fields) is dict:
        return frozenset(own_fields)
    return None


def _check_typed_dict_annotations(model: type, declared: dict[str, object]) -> None:
    effective = {name: value for name, value in declared.items() if _has_deferred_type(value)}
    pending = [(model, declared, set(effective))]
    seen: dict[int, set[str]] = {}
    while pending:
        declaration, fields, reachable = pending.pop()
        identity = id(declaration)
        previous = seen.get(identity)
        if previous is not None:
            reachable = reachable - previous
            if not reachable:
                continue
            previous.update(reachable)
        else:
            seen[identity] = reachable.copy()
        # CPython 3.11 can drop __orig_bases__ on indirect subclasses, but
        # retains Generic in their MRO.
        if any(base is typing.Generic for base in declaration.__mro__):
            raise SchemaError("generic nested TypedDict declarations are not supported")
        bases = vars(declaration).get("__orig_bases__")
        own_fields = _own_typed_dict_fields(declaration) if reachable else None
        # Python 3.14 may rebuild an inherited annotation while evaluating
        # base and derived annotations. Retain identity matching on older
        # interpreters, where TypedDict copies the actual annotation objects.
        deferred = next((
            name for name, value in fields.items()
            if name in reachable and (
                own_fields is not None
                or effective[name] is value
                or (sys.version_info >= (3, 14) and _same_annotation(effective[name], value))
            )
        ), None)
        if deferred is not None:
            if ".<locals>." in declaration.__qualname__:
                raise SchemaError(
                    f"cannot resolve deferred TypedDict field {deferred!r} from a function-local class. "
                    "Use evaluated field types."
                )
            if "." in declaration.__qualname__:
                raise SchemaError(
                    f"cannot resolve nested TypedDict field {deferred!r} without a unique live declaration scope. "
                    "Use evaluated field types."
                )
            if not _has_class_body(declaration):
                raise SchemaError(
                    f"cannot resolve deferred TypedDict field {deferred!r} in a functional declaration. "
                    "Use evaluated field types."
                )
            # CPython 3.11 can discard the original bases, leaving no way to
            # establish the declaration scope of an inherited forward ref.
            if bases is None:
                raise SchemaError(
                    f"cannot resolve deferred TypedDict field {deferred!r} without its declaration bases. "
                    "Use evaluated field types."
                )
        if bases is None:
            continue
        inherited = reachable - own_fields if own_fields is not None else reachable
        for base in reversed(bases):
            origin = get_origin(base)
            if isinstance(origin, type) and _is_typed_dict(origin):
                raise SchemaError("generic nested TypedDict declarations are not supported")
            if isinstance(base, type) and _is_typed_dict(base):
                base_fields = inspect.get_annotations(base, eval_str=False)
                base_reachable = inherited.intersection(base_fields)
                pending.append((base, base_fields, base_reachable))
                if own_fields is not None:
                    # The last base wins in CPython's TypedDict merge.
                    inherited.difference_update(base_fields)


def _unavailable_binding(name: str) -> typing.NoReturn:
    raise SchemaError(
        f"cannot resolve annotation name {name!r} without a unique live declaration scope"
    )


def _resolved_type_hints(
    model: type, *, own_annotations: dict[str, object] | None = None,
) -> dict[str, object]:
    """Resolve module, class, and verified function-local bindings."""
    module = sys.modules.get(model.__module__)
    globalns = vars(module) if module is not None else {}
    scopes = model.__qualname__.split(".<locals>.")
    class_path = scopes[-1].split(".")
    unavailable: set[str] = set()
    localns: dict[str, object] = {}
    if len(scopes) > 1:
        registered = _DECLARATION_SCOPES.get(_ModelRef(model))
        if registered is None and own_annotations is not None and any(
            _has_deferred_type(annotation) for annotation in own_annotations.values()
        ):
            # A non-cooperative __init_subclass__ can bypass scope registration.
            # Without that record, a global may hide an expired local binding.
            raise SchemaError("cannot resolve annotations without a verified declaration scope")
        if registered is not None:
            unavailable.update(registered.names)
        function_namespace: typing.Mapping[str, object] | None = None
        declaring_scope = ".<locals>.".join(scopes[:-1])
        for frame in _declaration_frames(model):
            bindings = frame.f_locals
            if registered is not None and bindings.get(_FRAME_TOKEN) is registered.token:
                function_namespace = bindings
                localns.update((name, value) for name, value in bindings.items() if name != _FRAME_TOKEN)
            elif frame.f_code.co_qualname != declaring_scope or registered is None:
                # Enclosing frames may belong to a different closure. Their
                # names can warn of shadowing but cannot supply the values.
                unavailable.update(_frame_names(frame))
        if function_namespace is None and len(class_path) > 1:
            # A surrounding class can bind names after the nested model was
            # created. Its completed namespace was recorded by __set_name__.
            # Once the factory exits, those names must never fall back to globals.
            for scope in _ENCLOSING_SCOPES.get(_ModelRef(model), {}).values():
                unavailable.update(scope.names)
        elif function_namespace is not None and len(class_path) > 1:
            enclosing_scope = _verified_enclosing_bindings(model, function_namespace, class_path)
            if enclosing_scope is None:
                declared = (
                    own_annotations if own_annotations is not None
                    else inspect.get_annotations(model, eval_str=False)
                )
                if any(_has_deferred_type(annotation) for annotation in declared.values()):
                    raise SchemaError("cannot resolve nested annotations without a unique live declaration scope")
            else:
                enclosing_bindings, unavailable_names = enclosing_scope
                localns.update(enclosing_bindings)
                unavailable.update(unavailable_names)
    elif len(class_path) > 1:
        # TypedDict has no declaration hook that can verify enclosing owners.
        enclosing_scope = (
            None if _is_typed_dict(model)
            else _verified_enclosing_bindings(model, globalns, class_path)
        )
        if enclosing_scope is None:
            declared = (
                own_annotations if own_annotations is not None
                else inspect.get_annotations(model, eval_str=False)
            )
            if any(_has_deferred_type(annotation) for annotation in declared.values()):
                raise SchemaError("cannot resolve nested annotations without a unique live declaration scope")
        else:
            enclosing_bindings, unavailable = enclosing_scope
            localns.update(enclosing_bindings)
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
    target = model
    if own_annotations is not None and (
        model.__bases__[0] is not ValidationModel
        or type(model) is not type
        or "__no_type_check__" in vars(model)
    ):
        # Use a class to retain typing's class annotation semantics, including
        # ClassVar. A base-free carrier prevents get_type_hints from evaluating
        # inherited annotations in this class's namespace or skipping fields
        # due to a class or metaclass __no_type_check__ marker.
        target = type("_Annotations", (), {"__annotations__": own_annotations})
    return get_type_hints(target, globalns=globalns, localns=localns, include_extras=True)
