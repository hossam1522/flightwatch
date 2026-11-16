from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from flightwatch import cache
from flightwatch.models import Watch
from flightwatch.providers.base import Provider
from tests.helpers import make_fare


class CountingProvider(Provider):
    name = "counting"

    def __init__(self) -> None:
        self.calls = 0

    def search(self, watch: Watch) -> list:  # noqa: ARG002 - the count is the point
        self.calls += 1
        return [make_fare(price=Decimal("10.00"))]


def make_watch(**overrides) -> Watch:
    base = dict(
        name="MAD → FCO",
        origins=("MAD",),
        destinations=("FCO",),
        date_from=date(2027, 3, 1),
        date_to=date(2027, 3, 31),
        max_price=Decimal("50"),
        providers=("counting",),
    )
    base.update(overrides)
    return Watch(**base)


class CacheTest(unittest.TestCase):
    def setUp(self) -> None:
        cache.clear()

    def test_identical_searches_share_one_call(self) -> None:
        provider = CountingProvider()
        first = cache.search(provider, make_watch(), ttl=60)
        second = cache.search(provider, make_watch(), ttl=60)
        self.assertEqual(provider.calls, 1)
        self.assertEqual(len(first), len(second))
        self.assertEqual(cache.stats()["hits"], 1.0)

    def test_a_different_window_is_a_different_key(self) -> None:
        provider = CountingProvider()
        cache.search(provider, make_watch(), ttl=60)
        cache.search(provider, make_watch(date_to=date(2027, 4, 30)), ttl=60)
        self.assertEqual(provider.calls, 2)

    def test_ttl_zero_disables_the_cache(self) -> None:
        provider = CountingProvider()
        cache.search(provider, make_watch(), ttl=0)
        cache.search(provider, make_watch(), ttl=0)
        self.assertEqual(provider.calls, 2)

    def test_results_are_copies(self) -> None:
        provider = CountingProvider()
        fares = cache.search(provider, make_watch(), ttl=60)
        fares.clear()
        again = cache.search(provider, make_watch(), ttl=60)
        self.assertEqual(len(again), 1)

    def test_ttl_from_env(self) -> None:
        self.assertEqual(cache.ttl_from_env({}), cache.DEFAULT_TTL_SECONDS)
        self.assertEqual(cache.ttl_from_env({"CACHE_TTL_SECONDS": "30"}), 30.0)
        self.assertEqual(cache.ttl_from_env({"CACHE_TTL_SECONDS": "-5"}), 0.0)
        self.assertEqual(
            cache.ttl_from_env({"CACHE_TTL_SECONDS": "nope"}), cache.DEFAULT_TTL_SECONDS
        )
