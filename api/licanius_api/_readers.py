"""Reader sessions: preparation, acquisition, pass accounting and cleanup."""

from __future__ import annotations

import sys
import threading
from collections.abc import Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, nullcontext
from sys import modules
from types import MethodType, ModuleType
from typing import TYPE_CHECKING, Any, ClassVar, Generic, Literal, Protocol, Self, TypeVar, cast, get_args, get_origin

from . import _routes
from ._errors import (
    InvalidOptionError, LicaniusError, ReaderExhaustedError, ReaderStateError, UnsupportedInputError,
)
from ._generated import ValidationOperation
from ._reports import (
    DEFAULT_MAX_OUTPUT_BYTES, SupportResult, UnsupportedReason, ValidationOptions, ValidationReport,
    WorkspaceEstimate,
)
from ._schema import CompiledSchema
from ._settings import (
    ArrowSettings, BaseSettings, FormatMapping, JsonSettings, RecordsSettings, TextSourceMapping, require_validated,
)

if sys.version_info >= (3, 13):
    from typing import TypeVar as DefaultTypeVar
else:
    from typing_extensions import TypeVar as DefaultTypeVar

if TYPE_CHECKING:
    from ._schema import ValidationModel

    ModelArg = type[ValidationModel] | CompiledSchema

SourceT = TypeVar("SourceT", covariant=True)
OutputT = TypeVar("OutputT", covariant=True)
RecordsSettingsT = DefaultTypeVar("RecordsSettingsT", bound=RecordsSettings, default=RecordsSettings)
JsonSettingsT = DefaultTypeVar("JsonSettingsT", bound=JsonSettings, default=JsonSettings)
ArrowSettingsT = DefaultTypeVar("ArrowSettingsT", bound=ArrowSettings, default=ArrowSettings)
_Record = dict[str, object]
_RecordInput = Mapping[str, object]
_RecordSourceT = DefaultTypeVar("_RecordSourceT", Iterable[_Record], _Record, covariant=True, default=Iterable[_Record])
_RecordOutputT = DefaultTypeVar("_RecordOutputT", list[_Record], _Record, covariant=True, default=list[_Record])
Operation = ValidationOperation | _routes.OperationText


def _is_record_type(value: object) -> bool:
    return get_origin(value) is dict and get_args(value) == (str, object)

_INSTALL = threading.Lock()
_STATE = "_licanius_reader_state"

Phase = Literal["closed", "opening", "open", "busy", "closing"]


class _State:
    __slots__ = (
        "lock", "phase", "manager", "source", "passes", "poisoned", "opened", "managed",
        "settings", "bound",
    )

    def __init__(self, settings: object = None) -> None:
        self.lock = threading.Lock()
        self.phase: Phase = "closed"
        self.manager: AbstractContextManager[Any] | None = None
        self.source: object = None
        self.passes = 0
        self.poisoned = False
        self.opened = False
        self.managed = False
        self.settings = settings
        self.bound = False


def _state(reader: object) -> _State:
    state = getattr(reader, _STATE, None)
    if state is not None:
        return cast(_State, state)
    with _INSTALL:
        state = getattr(reader, _STATE, None)
        if state is None:
            state = _State()
            object.__setattr__(reader, _STATE, state)
        return cast(_State, state)


class BaseReader(Generic[SourceT, OutputT]):
    """Own preparation, sessions, pass accounting, report construction and cleanup.

    Subclasses supply :meth:`open_source`, a context manager yielding one
    source for an open session, and may set ``reusable`` and ``reopenable``.
    """

    __slots__ = (_STATE,)
    _licanius_reader_state: _State

    reusable: ClassVar[bool] = False
    reopenable: ClassVar[bool] = False
    _adapter: ClassVar[str] = ""
    _settings_type: ClassVar[type[BaseSettings]] = BaseSettings
    _declares_settings: ClassVar[bool] = False

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        expected: set[type[BaseSettings]] = set()
        for base in vars(cls).get("__orig_bases__", cls.__bases__):
            origin = get_origin(base) or base
            if not isinstance(origin, type) or not issubclass(origin, BaseReader) or not origin._adapter:
                continue
            args = get_args(base)
            settings_type = (
                args[0] if args and vars(origin).get("_declares_settings") else origin._settings_type
            )
            if not isinstance(settings_type, type) or not issubclass(settings_type, origin._settings_type):
                raise TypeError(f"{cls.__name__} requires a concrete {origin._settings_type.__name__} type")
            expected.add(settings_type)
        if len(expected) > 1:
            raise TypeError(f"{cls.__name__} has conflicting reader settings types")
        if expected:
            cls._settings_type = expected.pop()

    def open_source(self) -> AbstractContextManager[SourceT]:
        raise NotImplementedError("a reader must implement open_source()")

    # -- settings ---------------------------------------------------------

    def _bound_settings(self) -> object:
        state = _state(self)
        current = getattr(self, "settings", None)
        with state.lock:
            if state.bound:
                if current is not state.settings:
                    raise ReaderStateError("reader settings changed after first use; construct a new reader")
                return current
            if current is not None and current is state.settings:
                # The factory supplied a validated instance. A replacement
                # before first use still takes the ordinary validation path.
                state.bound = True
                return current
        require_validated(current, self._settings_type)
        with state.lock:
            if not state.bound:
                state.settings = current
                state.bound = True
            elif current is not state.settings:
                raise ReaderStateError("reader settings changed after first use; construct a new reader")
        return current

    # -- lifecycle --------------------------------------------------------

    @property
    def is_open(self) -> bool:
        return _state(self).phase in ("open", "busy")

    @property
    def exhausted(self) -> bool:
        state = _state(self)
        with state.lock:
            if state.phase == "closed":
                return state.opened and not self.reopenable
            if state.poisoned:
                return True
            return state.passes > 0 and not self.reusable

    def _acquire(self, state: _State, managed: bool, start_pass: bool = False) -> None:
        self._bound_settings()
        with state.lock:
            if state.phase != "closed":
                raise ReaderStateError("the reader is already open")
            if state.opened and not self.reopenable:
                raise ReaderExhaustedError("the reader cannot be reopened")
            state.phase = "opening"
        try:
            manager = self.open_source()
            source = manager.__enter__()
        except BaseException:
            with state.lock:
                state.phase = "closed"
            raise
        with state.lock:
            state.manager = manager
            state.source = source
            state.passes = 0
            state.poisoned = False
            state.opened = True
            state.managed = managed
            # An automatic pass claims the reader as it opens, so no other
            # caller can start a pass on a source this call will close.
            if start_pass:
                state.passes = 1
                state.phase = "busy"
            else:
                state.phase = "open"

    def _release(
        self, state: _State, exc: tuple[Any, Any, Any] = (None, None, None), *, claimed: bool = False,
    ) -> bool | None:
        """Close the source once. ``claimed`` means the caller already moved the reader to closing."""
        with state.lock:
            if not claimed:
                if state.phase in ("closed", "closing"):
                    return None
                if state.phase != "open":
                    raise ReaderStateError("the reader is busy")
                state.phase = "closing"
            manager = state.manager
        try:
            if manager is not None:
                return manager.__exit__(*exc)
            return None
        finally:
            with state.lock:
                state.manager = None
                state.source = None
                state.managed = False
                state.phase = "closed"

    def open(self) -> Self:
        self._acquire(_state(self), False)
        return self

    def close(self) -> None:
        state = _state(self)
        with state.lock:
            if state.phase in ("closed", "closing"):
                return
            if state.phase != "open":
                raise ReaderStateError("the reader is busy")
            if state.managed:
                raise ReaderStateError("close a managed reader by leaving its with block")
        self._release(state)

    def __enter__(self) -> Self:
        state = _state(self)
        with state.lock:
            if state.phase != "closed":
                raise ReaderStateError("nested or repeated entry into an open reader")
        self._acquire(state, True)
        return self

    def __exit__(self, kind: object, value: object, traceback: object) -> None:
        state = _state(self)
        with state.lock:
            if state.phase == "closed":
                return
        # Never suppress the caller's exception.
        self._release(state, (kind, value, traceback))

    # -- one pass ---------------------------------------------------------

    def _pass(self, prepared: _routes.Prepared, defaults: BaseSettings | None = None) -> object:
        if prepared.preflight is not None:
            prepared.preflight()
        run = prepared.run
        # Only an exact factory reader with its original source hook has
        # no context manager work to perform on automatic acquisition.
        builtin = defaults is not None or (isinstance(self, _Builtin) and type(self) in _BUILTINS)
        if builtin:
            state = self._licanius_reader_state
            hook = self.open_source
            builtin = isinstance(hook, MethodType) and hook.__func__ is _BUILTIN_OPEN and hook.__self__ is self
        else:
            state = _state(self)
        with state.lock:
            automatic = state.phase == "closed"
            direct = automatic and builtin
            if defaults is not None:
                # A cached strict operation has already been prepared for
                # these exact immutable settings. Bind them as we claim
                # the pass, including when the source hook was overridden.
                if getattr(self, "settings", None) is not defaults or (state.bound and state.settings is not defaults):
                    raise ReaderStateError("reader settings changed after first use; construct a new reader")
                state.settings = defaults
                state.bound = True
            elif direct and getattr(self, "settings", None) is not state.settings:
                raise ReaderStateError("reader settings changed after first use; construct a new reader")
            if direct:
                if state.opened and not self.reopenable:
                    raise ReaderExhaustedError("the reader cannot be reopened")
                state.opened = True
                state.passes = 1
                state.poisoned = False
                state.phase = "busy"
            elif not automatic:
                if state.phase == "busy":
                    raise ReaderStateError("overlapping operations on one reader")
                if state.phase != "open":
                    raise ReaderStateError("the reader is not open")
                if state.poisoned:
                    raise ReaderStateError("the session failed; close the reader")
                if state.passes > 0 and not self.reusable:
                    raise ReaderExhaustedError("the reader's single pass is spent")
                state.passes += 1
                state.phase = "busy"
        if direct:
            try:
                reader: Any = self
                return run(self._pass_source(reader._source))
            finally:
                with state.lock:
                    state.phase = "closed"
        if automatic:
            self._acquire(state, False, start_pass=True)
        source = state.source
        try:
            return run(self._pass_source(source))
        except LicaniusError as error:
            if isinstance(error, _ProducerErrors):
                with state.lock:
                    state.poisoned = True
            if automatic:
                self._finish_automatic(state, error)
            raise
        except BaseException as error:
            with state.lock:
                state.poisoned = True
            if automatic:
                self._finish_automatic(state, error)
            raise
        finally:
            with state.lock:
                if state.phase == "busy":
                    # An automatic pass goes straight to closing, so another
                    # caller never sees an open reader it is about to close.
                    state.phase = "closing" if automatic else "open"
            if automatic and state.phase == "closing":
                self._release(state, claimed=True)

    def _finish_automatic(self, state: _State, error: BaseException) -> None:
        """Close an automatically opened source with the pass's exception."""
        with state.lock:
            if state.phase != "busy":
                return
            state.phase = "closing"
        try:
            self._release(state, (type(error), error, error.__traceback__), claimed=True)
        except BaseException as cleanup:
            raise cleanup from error

    def _pass_source(self, source: object) -> object:
        return source

    # -- operations -------------------------------------------------------

    def _prepare(self, model: object, req: _routes.Request) -> _routes.Prepared | UnsupportedReason:
        raise NotImplementedError

    def validate(
        self, model: ModelArg, *, coerce: bool = False, options: ValidationOptions | None = None,
    ) -> ValidationReport:
        req = (
            _routes._STRICT_VALIDATE if coerce is False and options is None
            else _routes.validation_request(coerce, options)
        )
        if req is _routes._STRICT_VALIDATE and type(model) is CompiledSchema and isinstance(self, _Builtin):
            spec = _BUILTINS.get(type(self))
            if spec is not None and getattr(self, "settings", None) is spec[1]:
                cached = model._prepared.get(spec[0])  # pyright: ignore[reportAttributeAccessIssue]
                if type(cached) is _routes.Prepared:
                    return cast(ValidationReport, self._pass(cached, spec[1]))
        prepared = self._prepare(model, req)
        if isinstance(prepared, UnsupportedReason):
            return cast(ValidationReport, _routes.unsupported_result(req, prepared, self._workers()))
        return cast(ValidationReport, self._pass(prepared))

    def normalize(
        self, model: ModelArg, *, coerce: bool = False, names: Literal["python", "alias"] = "python",
        options: ValidationOptions | None = None, max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
    ) -> tuple[ValidationReport, OutputT | None]:
        req = _routes.request("normalize", coerce, options, names=names, max_output_bytes=max_output_bytes)
        prepared = self._prepare(model, req)
        if isinstance(prepared, UnsupportedReason):
            return cast("tuple[ValidationReport, OutputT | None]", _routes.unsupported_result(req, prepared, self._workers()))
        return cast("tuple[ValidationReport, OutputT | None]", self._pass(prepared))

    def check_support(
        self, model: ModelArg, *, operation: Operation = "validate", coerce: bool = False,
        options: ValidationOptions | None = None,
    ) -> SupportResult:
        req = _routes.request(operation, coerce, options)
        prepared = self._prepare(model, req)
        if isinstance(prepared, UnsupportedReason):
            return SupportResult(prepared)
        return SupportResult()

    def estimate_workspace(
        self, model: ModelArg, *, operation: Operation = "validate", coerce: bool = False,
        options: ValidationOptions | None = None,
    ) -> WorkspaceEstimate | UnsupportedReason:
        req = _routes.request(operation, coerce, options)
        prepared = self._prepare(model, req)
        if isinstance(prepared, UnsupportedReason):
            return prepared
        return prepared.estimate()

    def _workers(self) -> int:
        return cast(int, getattr(getattr(self, "settings", None), "workers", 1))


from ._errors import ProducerError  # noqa: E402

_ProducerErrors = (ProducerError,)


_DEFAULT_RECORDS = RecordsSettings()
_DEFAULT_JSON = JsonSettings()
_DEFAULT_ARROW = ArrowSettings()


class _SettingsDefault:
    """Expose a format default only to readers using the standard settings type."""

    def __init__(self, value: BaseSettings) -> None:
        self._value = value

    def __get__(self, instance: object, owner: type[BaseReader[Any, Any]]) -> BaseSettings:
        if type(self._value) is owner._settings_type:
            return self._value
        # In particular, dataclasses must see no default for a required
        # settings field declared by a specialized reader.
        raise AttributeError("settings")


class _RecordsBase(BaseReader[SourceT, OutputT], Generic[SourceT, OutputT, RecordsSettingsT]):
    settings: RecordsSettingsT = cast(RecordsSettingsT, _SettingsDefault(_DEFAULT_RECORDS))
    _adapter = "records"
    _settings_type = RecordsSettings
    _single_record: ClassVar[bool] = False

    def _prepare(self, model: object, req: _routes.Request) -> _routes.Prepared | UnsupportedReason:
        settings = self._bound_settings()
        schema = _routes.resolve_model(model)
        return _routes.cached_prepare(schema, "records", settings, req, self._single_record, _DEFAULT_RECORDS)

    def _pass_source(self, source: object) -> object:
        if not self._single_record and type(source) is tuple:
            return list(source)
        return source


if TYPE_CHECKING:
    class RecordsReader(_RecordsBase[Iterable[_RecordInput], list[_Record], RecordsSettingsT]):
        """Base class for readers yielding batches of Python dictionaries."""

    class RecordReader(_RecordsBase[_RecordInput, _Record, RecordsSettingsT]):
        """Base class for readers yielding one Python dictionary."""
else:
    # Keep the legacy three-argument aliases and runtime family relationship.
    # The public typing view fixes each reader's source and output as a pair.
    class RecordsReader(
        _RecordsBase[_RecordSourceT, _RecordOutputT, RecordsSettingsT],
        Generic[RecordsSettingsT, _RecordSourceT, _RecordOutputT],
    ):
        """Base class for readers yielding Python dictionaries."""

        _declares_settings = True

        def __init_subclass__(cls, **kwargs: Any) -> None:
            super().__init_subclass__(**kwargs)
            for base in vars(cls).get("__orig_bases__", ()):
                if get_origin(base) is RecordsReader:
                    _, source, output = get_args(base)
                    if _is_record_type(source) and _is_record_type(output):
                        cls._single_record = True
                    elif (
                        get_origin(source) is Iterable and _is_record_type(next(iter(get_args(source)), None))
                        and get_origin(output) is list and _is_record_type(next(iter(get_args(output)), None))
                    ):
                        cls._single_record = False
                    else:
                        raise TypeError("RecordsReader requires matching dictionary or batch source and output types")

    class RecordReader(RecordsReader[RecordsSettings, _Record, _Record], Generic[RecordsSettingsT]):
        """Base class for readers yielding one Python dictionary."""

        _declares_settings = True


class JsonReader(BaseReader[bytes, list[dict[str, object]]], Generic[JsonSettingsT]):
    """Base class for readers yielding one JSON document as bytes."""

    settings: JsonSettingsT = cast(JsonSettingsT, _SettingsDefault(_DEFAULT_JSON))
    _adapter = "json"
    _settings_type = JsonSettings
    _declares_settings = True

    def _prepare(self, model: object, req: _routes.Request) -> _routes.Prepared | UnsupportedReason:
        settings = self._bound_settings()
        schema = _routes.resolve_model(model)
        return _routes.cached_prepare(schema, "json", settings, req, False, _DEFAULT_JSON)


class ArrowTable(Protocol):
    """The common normalized PyArrow table interface, available without PyArrow."""

    @property
    def num_rows(self) -> int:
        """Number of rows in the table."""
        ...

    @property
    def num_columns(self) -> int:
        """Number of columns in the table."""
        ...

    @property
    def column_names(self) -> list[str]:
        """Column names in schema order."""
        ...

    def to_pylist(self) -> list[dict[str, object]]:
        """Convert the table to Python records."""
        ...


class ArrowReader(BaseReader[object, ArrowTable], Generic[ArrowSettingsT]):
    """Base class for readers yielding an Arrow batch, table or stream."""

    settings: ArrowSettingsT = cast(ArrowSettingsT, _SettingsDefault(_DEFAULT_ARROW))
    _adapter = "arrow"
    _settings_type = ArrowSettings
    _declares_settings = True

    def _prepare(self, model: object, req: _routes.Request) -> _routes.Prepared | UnsupportedReason:
        settings = self._bound_settings()
        schema = _routes.resolve_model(model)
        return _routes.cached_prepare(schema, "arrow", settings, req, False, _DEFAULT_ARROW)

    def check_schema(
        self, model: ModelArg, schema: object, *, coerce: bool = False,
        options: ValidationOptions | None = None,
    ) -> ValidationReport:
        """Check supplied Arrow metadata without acquiring the reader."""
        req = _routes.request("check_schema", coerce, options)
        prepared = self._prepare(model, req)
        if isinstance(prepared, UnsupportedReason):
            return cast(ValidationReport, _routes.unsupported_result(req, prepared, self._workers()))
        return cast(ValidationReport, prepared.run(schema))


# ---------------------------------------------------------------------------
# Built-in readers returned by the factories


class _Builtin:
    __slots__ = ()

    def _init(self, source: object, settings: object, replay: bool) -> None:
        # Built-ins are fully constructed before exposure. Only custom readers
        # need lazy state installation under the shared installation lock.
        reader: Any = self
        reader._source = source
        reader.settings = settings
        reader.reusable = reader.reopenable = replay
        reader._licanius_reader_state = _State(settings)

    def open_source(self) -> AbstractContextManager[Any]:
        return nullcontext(self._source)  # type: ignore[attr-defined]

    def __repr__(self) -> str:
        return f"{type(self).__name__}(reusable={self.reusable})"  # type: ignore[attr-defined]


class _SingleRecord(_Builtin, RecordReader):
    pass


class _Records(_Builtin, RecordsReader[RecordsSettings]):
    pass


class _Json(_Builtin, JsonReader[JsonSettings]):
    pass


class _Arrow(_Builtin, ArrowReader[ArrowSettings]):
    pass


_BUILTIN_OPEN = _Builtin.open_source

# Keys in CompiledSchema._prepared for default strict validation.
_BUILTINS: dict[type, tuple[str, BaseSettings]] = {
    _SingleRecord: ("record", _DEFAULT_RECORDS),
    _Records: ("records", _DEFAULT_RECORDS),
    _Json: ("json", _DEFAULT_JSON),
    _Arrow: ("arrow", _DEFAULT_ARROW),
}


def record(row: _RecordInput, *, formats: FormatMapping | None = None) -> RecordReader:
    """Read one exact Python dict."""
    reader = _SingleRecord()
    reader._init(row, _DEFAULT_RECORDS if formats is None else RecordsSettings(formats=formats), True)
    return reader


def records(
    rows: Iterable[_RecordInput], *, max_rows: int | None = None,
    formats: FormatMapping | None = None,
) -> RecordsReader[RecordsSettings]:
    """Read a list or iterable of dicts. Iterators and generators allow one pass."""
    reader = _Records()
    replay = type(rows) in (list, tuple)
    settings = _DEFAULT_RECORDS if max_rows is None and formats is None else RecordsSettings(
        max_rows=max_rows, formats=formats,
    )
    reader._init(rows, settings, replay)
    return reader


def json(
    data: bytes, *, max_rows: int | None = None, large_string_cache: bool = False,
    formats: FormatMapping | None = None,
) -> JsonReader[JsonSettings]:
    """Read exact bytes containing a JSON array of objects."""
    if type(data) is not bytes:
        raise UnsupportedInputError("JSON source must be exact bytes")
    reader = _Json()
    settings = _DEFAULT_JSON if max_rows is None and large_string_cache is False and formats is None else JsonSettings(
        max_rows=max_rows, large_string_cache=large_string_cache, formats=formats,
    )
    reader._init(data, settings, True)
    return reader


def arrow(
    source: object, *, max_batches: int | None = None, workers: int = 1,
    text_sources: TextSourceMapping | None = None, formats: FormatMapping | None = None,
) -> ArrowReader[ArrowSettings]:
    """Read a CPU Arrow batch, table or stream."""
    reader = _Arrow()
    # Recognize PyArrow's in-memory types without importing PyArrow or
    # inspecting a producer. Keep the name check for other module layouts.
    lib = modules.get("pyarrow.lib")
    kind = type(source)
    replay = (
        type(lib) is ModuleType
        and (kind is lib.__dict__.get("RecordBatch") or kind is lib.__dict__.get("Table"))
    ) or _replayable_arrow(source)
    if max_batches is None and type(workers) is int and workers == 1 and text_sources is None and formats is None:
        settings = _DEFAULT_ARROW
    else:
        settings = ArrowSettings(max_batches=max_batches, workers=workers, text_sources=text_sources, formats=formats)
    reader._init(source, settings, replay)
    return reader


def _replayable_arrow(source: object) -> bool:
    kind = type(source)
    module = kind.__module__
    if not module.startswith("pyarrow"):
        return False
    return kind.__name__ in ("Table", "RecordBatch")


_ = Iterator
