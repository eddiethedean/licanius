"""Verify declaration checking and execution plan lifetime independently."""

from _legacy import legacy
import gc
import weakref
from typing import Annotated

import licanius as lc
import licanius_records
import pytest
from licanius_api import _providers






def test_plan_cache_is_bounded_and_versioned():
    class Marker:
        pass

    plans = _providers.PlanCache()
    refs = []
    for cap in range(_providers.PLAN_CACHE_SIZE + 13):
        key = _providers.PlanKey("arrow", 1, "validate", (("max_errors", cap),))
        marker = plans.get(key, Marker)
        refs.append(weakref.ref(marker))
        assert plans.get(key, Marker) is marker
    gc.collect()
    assert sum(ref() is not None for ref in refs) == _providers.PLAN_CACHE_SIZE
    assert plans.get(_providers.PlanKey("arrow", 2, "validate", key.options), Marker) is not marker
    assert plans.get(_providers.PlanKey("arrow", 1, "coerce", key.options), Marker) is not marker

