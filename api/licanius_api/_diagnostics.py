"""Diagnostic path policy for use without the optional native diagnostic helpers."""

from __future__ import annotations

from ._adapter_protocol import Path

_PATH_BYTES = 256
_MARKER = "…"
_ESCAPES = {
    '"': r'\"', "\\": r"\\", "\n": r"\n", "\r": r"\r", "\t": r"\t", "\b": r"\b", "\f": r"\f",
}


def _escape(ch: str) -> str:
    escaped = _ESCAPES.get(ch)
    if escaped is not None:
        return escaped
    code = ord(ch)
    if code < 32 or 127 <= code < 160:
        return f"\\u{code:04x}"
    return ch


def _display(path: Path, limit: int, retained_path: list[str | int] | None = None) -> tuple[str, bool]:
    parts: list[str] = []
    used = 0
    for value in path:
        if type(value) is int:
            index = f"[{value}]"
            if used + len(index) > limit:
                return "".join(parts), True
            parts.append(index)
            if retained_path is not None:
                retained_path.append(value)
            used += len(index)
            continue
        assert isinstance(value, str)
        ordinary = (
            bool(value) and len(value) <= _PATH_BYTES and value.isascii()
            and all(ch == "_" or ch.isalpha() or (i > 0 and ch.isdigit()) for i, ch in enumerate(value))
        )
        start, finish = (("." if used else ""), "") if ordinary else ('["', '"]')
        width = len(start) + len(finish)
        if used + width > limit:
            return "".join(parts), True
        retained: list[str] = []
        for ch in value:
            escaped = _escape(ch)
            size = len(escaped.encode("utf-8"))
            if used + width + size > limit:
                if retained:
                    parts.extend((start, "".join(retained), finish))
                    if retained_path is not None:
                        retained_path.append(value[:len(retained)])
                return "".join(parts), True
            retained.append(escaped)
            width += size
        parts.extend((start, "".join(retained), finish))
        if retained_path is not None:
            retained_path.append(value)
        used += width
    return "".join(parts), False


def path_fits(path: Path, truncated: bool = False) -> bool:
    limit = _PATH_BYTES - (3 if truncated else 0)
    # Each character renders as at most six bytes, so short paths need no rendering.
    bound = 0
    for value in path:
        bound += len(str(value)) + 2 if type(value) is int else 6 * len(value) + 4  # type: ignore[arg-type]
        if bound > limit:
            return not _display(path, limit)[1]
    return True


def render_issue_path(path: Path, truncated: bool) -> str:
    prefix = path[:_PATH_BYTES]
    display, clipped = _display(prefix, _PATH_BYTES)
    if clipped or truncated or len(prefix) != len(path):
        display = _display(prefix, _PATH_BYTES - 3)[0] + _MARKER
    return display


def bound_path(path: Path, truncated: bool = False) -> tuple[Path, bool]:
    """Keep the logical segments that fit the escaped diagnostic budget."""
    if path_fits(path, truncated):
        return path, truncated
    retained: list[str | int] = []
    _display(path, _PATH_BYTES - len(_MARKER.encode("utf-8")), retained)
    return tuple(retained), True


def bound_source_name(name: str) -> str:
    prefix = name[:_PATH_BYTES].encode("utf-8")
    if len(name) <= _PATH_BYTES and len(prefix) <= _PATH_BYTES:
        return name
    return prefix[:_PATH_BYTES - len(_MARKER.encode("utf-8"))].decode("utf-8", "ignore") + _MARKER
