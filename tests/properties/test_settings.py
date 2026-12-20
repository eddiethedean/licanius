from dataclasses import replace
from typing import Annotated

import licanius as lc
import pytest
from hypothesis import given
from hypothesis import strategies as st


class Base(lc.BaseSettings):
    limit: Annotated[int, lc.Ge(0)] = 0
    enabled: bool = True


class Window(Base):
    start: int | None = None

    @lc.settings_check
    def valid_start(self):
        if self.start is not None and self.start > self.limit:
            raise ValueError("start exceeds limit")


@given(
    limit=st.integers(-4, 4) | st.booleans(),
    enabled=st.booleans() | st.integers(0, 1),
    start=st.none() | st.integers(-4, 4) | st.booleans(),
)
def test_settings_construction_and_replace(limit, enabled, start):
    params = {"limit": limit, "enabled": enabled, "start": start}
    valid = (
        type(limit) is int
        and limit >= 0
        and type(enabled) is bool
        and (start is None or type(start) is int and start <= limit)
    )
    if valid:
        settings = Window(**params)
        assert settings == replace(Window(), **params)
        assert (settings.limit, settings.enabled, settings.start) == (
            limit,
            enabled,
            start,
        )
    else:
        with pytest.raises(lc.InvalidOptionError):
            Window(**params)
        with pytest.raises(lc.InvalidOptionError):
            replace(Window(), **params)


@given(st.lists(st.text(min_size=1, max_size=6), min_size=1, max_size=6, unique=True))
def test_settings_snapshot_mapping(names):
    original = dict.fromkeys(names)
    snapshot = lc.records.Settings(formats=original)
    original.clear()
    assert dict(snapshot.formats) == {(name,): None for name in names}
    changed = replace(snapshot, max_rows=1)
    assert changed.max_rows == 1 and dict(changed.formats) == dict(snapshot.formats)
