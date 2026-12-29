"""Size limits and bounded JSON parsing for portable contracts."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, fields
import json
import re
from sys import maxsize
from typing import NoReturn, cast

from ._errors import InvalidOptionError, LimitExceededError, MemoryBudgetError, SchemaError


@dataclass(frozen=True, slots=True, kw_only=True)
class ContractLimits:
    """Independent ceilings for contract artifacts and schema compilation."""

    max_artifact_bytes: int = 2 * 1024**2
    max_depth: int = 128
    max_fields: int = 4096
    max_metadata_bytes: int = 8 * 1024**2
    max_workspace_bytes: int = 256 * 1024**2

    def __post_init__(self) -> None:
        for option in fields(self):
            value = getattr(self, option.name)
            if type(value) is not int or not 0 <= value <= maxsize:
                raise InvalidOptionError(f"{option.name} must be a nonnegative exact platform integer")


class Budget:
    """Deterministic reservations shared by the artifact and descriptor paths."""

    def __init__(self, limits: ContractLimits) -> None:
        if type(limits) is not ContractLimits:
            raise InvalidOptionError("limits must be a ContractLimits instance")
        ContractLimits.__post_init__(limits)
        self.limits = limits
        self.workspace = 0
        self.metadata = 0
        self.fields = 0
        self.nodes = 0
        self.storage_layers = 0

    def check(self, name: str, value: int) -> None:
        ceiling = getattr(self.limits, name)
        if value > ceiling:
            raise LimitExceededError(name, ceiling)

    def reserve(self, size: int) -> None:
        required = self.workspace + size
        if required > self.limits.max_workspace_bytes:
            raise MemoryBudgetError(required, self.limits.max_workspace_bytes)
        self.workspace = required

    def field(self) -> None:
        self.fields += 1
        self.check("max_fields", self.fields)
        self.reserve(1024)

    def node(self, depth: int, count: int = 1) -> None:
        self.nodes += count
        if self.nodes > 4096:
            raise SchemaError("nested schema exceeds the 4096-node limit")
        if depth > 16:
            raise SchemaError("nested schema exceeds the 16-level depth limit")

    def spellings(
        self, name: object, alias: object, alternatives: object, *, count_metadata: bool = True,
    ) -> None:
        # The input strings are borrowed. Charge temporary tuples, sets and
        # binding table entries for every spelling, and the UTF-8 copies used
        # by name validation and by the Python-to-native compiler boundary.
        if type(alternatives) is not list and type(alternatives) is not tuple:
            raise SchemaError("alternate spellings require a sequence")
        self.reserve(256 * (len(alternatives) + 1 + int(alias is not None)))
        self._spelling(name, count_metadata)
        if alias is not None:
            self._spelling(alias, count_metadata)
        for spelling in alternatives:
            self._spelling(spelling, count_metadata)

    def _spelling(self, spelling: object, count_metadata: bool) -> None:
        if type(spelling) is not str:
            raise SchemaError("field names and aliases require exact strings")
        size = self.text_size(spelling)
        self.reserve(4 * size)
        if count_metadata:
            self.metadata += size
            self.check("max_metadata_bytes", self.metadata)

    @staticmethod
    def text_size(value: str) -> int:
        try:
            return utf8_size(value)
        except UnicodeError:
            raise SchemaError("contract text must contain Unicode scalar values") from None

    def text(self, value: str) -> None:
        self.metadata += self.text_size(value)
        self.check("max_metadata_bytes", self.metadata)


def utf8_size(value: str) -> int:
    if value.isascii():
        return len(value)
    size = 0
    for char in value:
        code = ord(char)
        if 0xD800 <= code <= 0xDFFF:
            raise UnicodeError("surrogate in text")
        size += 1 + (code > 0x7F) + (code > 0x7FF) + (code > 0xFFFF)
    return size


_WHITESPACE = re.compile(r"[ \t\n\r]*")
_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)")
_SCAN_STRING = cast(Callable[[str, int, bool], tuple[str, int]], getattr(json.decoder, "scanstring"))


class JsonParser:
    """Read version 1 JSON tokens with limits checked before building containers."""

    def __init__(self, data: bytes, budget: Budget) -> None:
        budget.check("max_artifact_bytes", len(data))
        budget.reserve(128 + 4 * len(data))
        self.source = data.decode("utf-8")
        self.pos = 0
        self.fields = 0
        self.budget = budget

    def fail(self) -> NoReturn:
        raise SchemaError(f"malformed contract JSON at character {self.pos}")

    def peek(self) -> str:
        self.pos = _WHITESPACE.match(self.source, self.pos).end()  # type: ignore[union-attr]
        return self.source[self.pos:self.pos + 1]

    def string(self) -> str:
        self.budget.reserve(96)
        # The source reservation also bounds the largest single decoded token.
        try:
            value, self.pos = _SCAN_STRING(self.source, self.pos + 1, True)
        except ValueError:
            self.fail()
        self.budget.reserve(4 * len(value))
        try:
            utf8_size(value)
        except UnicodeError:
            self.fail()
        return value

    def container(self, token: str, depth: int, *, declarations: bool = False) -> object:
        self.budget.check("max_depth", depth)
        self.budget.reserve(128)
        self.pos += 1
        end = "}" if token == "{" else "]"
        obj: dict[str, object] = {}
        arr: list[object] = []
        while self.peek() != end:
            self.budget.reserve(64)
            if token == "{":
                if self.peek() != '"':
                    self.fail()
                key = self.string()
                if key in obj:
                    raise SchemaError(f"duplicate contract JSON member at character {self.pos}")
                if self.peek() != ":":
                    self.fail()
                self.pos += 1
                obj[key] = self.value(depth + 1, declarations=key in ("fields", "excluded"))
            else:
                if declarations:
                    self.fields += 1
                    self.budget.check("max_fields", self.fields)
                arr.append(self.value(depth + 1))
            next_token = self.peek()
            if next_token == end:
                break
            if next_token != ",":
                self.fail()
            self.pos += 1
            if self.peek() == end:
                self.fail()
        self.pos += 1
        return obj if token == "{" else arr

    def value(self, depth: int, *, declarations: bool = False) -> object:
        token = self.peek()
        if token == '"':
            return self.string()
        if token in ("{", "["):
            return self.container(token, depth, declarations=declarations)
        for text, value in (("true", True), ("false", False), ("null", None)):
            if self.source.startswith(text, self.pos):
                self.pos += len(text)
                return value
        number = _NUMBER.match(self.source, self.pos)
        if number is not None and number.end() - self.pos <= 20:
            self.pos = number.end()
            return int(number.group())
        self.fail()

    def parse(self) -> object:
        result = self.value(1)
        if self.peek():
            self.fail()
        return result
