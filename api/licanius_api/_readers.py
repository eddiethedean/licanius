"""Reader sessions: preparation, acquisition, pass accounting and cleanup."""

from __future__ import annotations

import threading
from collections.abc import Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, nullcontext
from typing import TYPE_CHECKING, Any, ClassVar, Generic, Literal, TypeVar, cast

from . import _routes
from ._errors import (
    InvalidOptionError, LicaniusError, ReaderExhaustedError, ReaderStateError, UnsupportedInputError,
)
from ._reports import (
    DEFAULT_MAX_OUTPUT_BYTES, SupportResult, UnsupportedReason, ValidationOptions, ValidationReport,
    WorkspaceEstimate,
)
from ._settings import ArrowSettings, BaseSettings, JsonSettings, RecordsSettings, require_validated

if TYPE_CHECKING:
    from ._schema import CompiledSchema, ValidationModel

    ModelArg = type[ValidationModel] | CompiledSchema

SourceT = TypeVar("SourceT")
OutputT = TypeVar("OutputT")
SettingsT = TypeVar("SettingsT", bound=BaseSettings)

_INSTALL = threading.Lock()
_STATE = "_licanius_reader_state"

Phase = Literal["closed", "opening", "open", "busy", "closing"]


class _State:
    __slots__ = (
        "lock", "phase", "manager", "source", "passes", "poisoned", "opened", "managed",
        "settings", "bound",
    )

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.phase: Phase = "closed"
        self.manager: AbstractContextManager[Any] | None = None
        self.source: object = None
        self.passes = 0
        self.poisoned = False
        self.opened = False
        self.managed = False
        self.settings: object = None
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

    reusable: ClassVar[bool] = False
    reopenable: ClassVar[bool] = False
    _adapter: ClassVar[str] = ""
    _settings_type: ClassVar[type[BaseSettings]] = BaseSettings
    _single: ClassVar[bool] = False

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

    def open(self) -> BaseReader[SourceT, OutputT]:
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

    def __enter__(self) -> BaseReader[SourceT, OutputT]:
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

    def _pass(self, run: Any) -> object:
        state = _state(self)
        automatic = False
        with state.lock:
            phase = state.phase
        if phase == "closed":
            self._acquire(state, False, start_pass=True)
            automatic = True
        else:
            with state.lock:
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
        req = _routes.request("validate", coerce, options)
        prepared = self._prepare(model, req)
        if isinstance(prepared, UnsupportedReason):
            return cast(ValidationReport, _routes.unsupported_result(req, prepared, self._workers()))
        return cast(ValidationReport, self._pass(prepared.run))

    def normalize(
        self, model: ModelArg, *, coerce: bool = False, names: Literal["python", "alias"] = "python",
        options: ValidationOptions | None = None, max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
    ) -> tuple[ValidationReport, OutputT | None]:
        req = _routes.request("normalize", coerce, options, names=names, max_output_bytes=max_output_bytes)
        prepared = self._prepare(model, req)
        if isinstance(prepared, UnsupportedReason):
            return cast("tuple[ValidationReport, OutputT | None]", _routes.unsupported_result(req, prepared, self._workers()))
        return cast("tuple[ValidationReport, OutputT | None]", self._pass(prepared.run))

    def check_support(
        self, model: ModelArg, *, operation: str = "validate", coerce: bool = False,
        options: ValidationOptions | None = None,
    ) -> SupportResult:
        req = _routes.request(operation, coerce, options)
        prepared = self._prepare(model, req)
        if isinstance(prepared, UnsupportedReason):
            return SupportResult(prepared)
        return SupportResult()

    def estimate_workspace(
        self, model: ModelArg, *, operation: str = "validate", coerce: bool = False,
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


class RecordsReader(BaseReader[Iterable[dict[str, object]], list[dict[str, object]]], Generic[SettingsT]):
    """Base class for readers yielding Python dicts."""

    settings: SettingsT = cast(SettingsT, RecordsSettings())
    _adapter = "records"
    _settings_type = RecordsSettings

    def _prepare(self, model: object, req: _routes.Request) -> _routes.Prepared | UnsupportedReason:
        settings = self._bound_settings()
        schema = _routes.resolve_model(model)
        single = self._single
        return _routes.cached_prepare(
            schema, "records", settings, req, single,
            lambda: _routes.prepare_records(schema, settings, req, single=single),
        )

    def _pass_source(self, source: object) -> object:
        if self._single:
            return source
        if self.reusable and type(source) not in (list, tuple):
            return source
        if type(source) is tuple:
            return list(source)
        return source


class JsonReader(BaseReader[bytes, list[dict[str, object]]], Generic[SettingsT]):
    """Base class for readers yielding one JSON document as bytes."""

    settings: SettingsT = cast(SettingsT, JsonSettings())
    _adapter = "json"
    _settings_type = JsonSettings

    def _prepare(self, model: object, req: _routes.Request) -> _routes.Prepared | UnsupportedReason:
        settings = self._bound_settings()
        schema = _routes.resolve_model(model)
        return _routes.cached_prepare(
            schema, "json", settings, req, False, lambda: _routes.prepare_json(schema, settings, req),
        )


class ArrowReader(BaseReader[object, object], Generic[SettingsT]):
    """Base class for readers yielding an Arrow batch, table or stream."""

    settings: SettingsT = cast(SettingsT, ArrowSettings())
    _adapter = "arrow"
    _settings_type = ArrowSettings

    def _prepare(self, model: object, req: _routes.Request) -> _routes.Prepared | UnsupportedReason:
        settings = self._bound_settings()
        schema = _routes.resolve_model(model)
        return _routes.cached_prepare(
            schema, "arrow", settings, req, False, lambda: _routes.prepare_arrow(schema, settings, req),
        )

    def check_schema(
        self, model: ModelArg, schema: object, *, coerce: bool = False,
        options: ValidationOptions | None = None,
    ) -> ValidationReport:
        """Check supplied Arrow metadata without acquiring the reader."""
        req = _routes.request("check_schema", coerce, options)
        settings = self._bound_settings()
        prepared = _routes.prepare_arrow(_routes.resolve_model(model), settings, req, metadata=True)
        if isinstance(prepared, UnsupportedReason):
            return cast(ValidationReport, _routes.unsupported_result(req, prepared, self._workers()))
        return cast(ValidationReport, prepared.run(schema))


# ---------------------------------------------------------------------------
# Built-in readers returned by the factories


class _Builtin:
    __slots__ = ()

    def _init(self, source: object, settings: object, replay: bool) -> None:
        object.__setattr__(self, "_source", source)
        object.__setattr__(self, "settings", settings)
        object.__setattr__(self, "reusable", replay)
        object.__setattr__(self, "reopenable", replay)

    def open_source(self) -> AbstractContextManager[Any]:
        return nullcontext(self._source)  # type: ignore[attr-defined]

    def __repr__(self) -> str:
        return f"{type(self).__name__}(reusable={self.reusable})"  # type: ignore[attr-defined]


class _Record(_Builtin, RecordsReader[RecordsSettings]):
    _single = True


class _Records(_Builtin, RecordsReader[RecordsSettings]):
    pass


class _Json(_Builtin, JsonReader[JsonSettings]):
    pass


class _Arrow(_Builtin, ArrowReader[ArrowSettings]):
    pass


def record(row: dict[str, object], *, formats: Mapping[Any, object] | None = None) -> RecordsReader[RecordsSettings]:
    """Read one exact Python dict."""
    reader = _Record()
    reader._init(row, RecordsSettings(formats=formats), True)
    return reader


def records(
    rows: Iterable[dict[str, object]], *, max_rows: int | None = None,
    formats: Mapping[Any, object] | None = None,
) -> RecordsReader[RecordsSettings]:
    """Read a list or iterable of dicts. Iterators and generators allow one pass."""
    reader = _Records()
    replay = type(rows) in (list, tuple)
    reader._init(rows, RecordsSettings(max_rows=max_rows, formats=formats), replay)
    return reader


def json(
    data: bytes, *, max_rows: int | None = None, large_string_cache: bool = False,
    formats: Mapping[Any, object] | None = None,
) -> JsonReader[JsonSettings]:
    """Read exact bytes containing a JSON array of objects."""
    if type(data) is not bytes:
        raise UnsupportedInputError("JSON source must be exact bytes")
    reader = _Json()
    reader._init(data, JsonSettings(max_rows=max_rows, large_string_cache=large_string_cache, formats=formats), True)
    return reader


def arrow(
    source: object, *, max_batches: int | None = None, workers: int = 1,
    text_sources: Mapping[str, object] | None = None, formats: Mapping[Any, object] | None = None,
) -> ArrowReader[ArrowSettings]:
    """Read a CPU Arrow batch, table or stream."""
    reader = _Arrow()
    replay = _replayable_arrow(source)
    reader._init(
        source,
        ArrowSettings(max_batches=max_batches, workers=workers, text_sources=text_sources, formats=formats),
        replay,
    )
    return reader


def _replayable_arrow(source: object) -> bool:
    module = type(source).__module__
    if not module.startswith("pyarrow"):
        return False
    return type(source).__name__ in ("Table", "RecordBatch")


_ = Iterator
