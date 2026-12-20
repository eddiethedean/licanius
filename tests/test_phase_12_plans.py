"""Verify declaration checking and execution plan lifetime independently."""

import gc
import weakref

from licanius_api import _providers
from licanius_api._adapter_protocol import ADAPTER_PROTOCOL


def test_plan_cache_is_bounded_and_versioned():
    class Marker:
        pass

    plans = _providers.PlanCache()
    refs = []
    for cap in range(_providers.PLAN_CACHE_SIZE + 13):
        key = _providers.PlanKey("arrow", ADAPTER_PROTOCOL, "validate", (("max_errors", cap),))
        marker = plans.get(key, Marker)
        refs.append(weakref.ref(marker))
        assert plans.get(key, Marker) is marker
    gc.collect()
    assert sum(ref() is not None for ref in refs) == _providers.PLAN_CACHE_SIZE
    assert (
        plans.get(_providers.PlanKey("arrow", ADAPTER_PROTOCOL + 1, "validate", key.options), Marker)
        is not marker
    )
    assert (
        plans.get(_providers.PlanKey("arrow", ADAPTER_PROTOCOL, "coerce_text", key.options), Marker)
        is not marker
    )
