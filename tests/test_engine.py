from __future__ import annotations

import os
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flightwatch import engine
from flightwatch.config import Config
from flightwatch.models import Fare, Watch
from flightwatch.notify import Transport
from flightwatch.providers import PROVIDERS
from flightwatch.providers.base import Provider, ProviderError
from flightwatch.store import Store, utcnow
from tests.helpers import make_config, make_fare, make_watch


class FakeProvider(Provider):
    """A provider that returns whatever the test tells it to."""

    name = "fake"
    fares: list[Fare] = []
    error: Exception | None = None
    calls = 0

    def search(self, watch):  # noqa: ARG002 - the test controls the payload
        type(self).calls += 1
        if type(self).error is not None:
            raise type(self).error
        return list(type(self).fares)


class EngineTest(unittest.TestCase):
    def setUp(self) -> None:
        from flightwatch import cache

        cache.clear()
        patcher = patch.dict(os.environ, {"CACHE_TTL_SECONDS": "0"})
        patcher.start()
        self.addCleanup(patcher.stop)
        FakeProvider.fares = [make_fare()]
        FakeProvider.error = None
        FakeProvider.calls = 0
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.config = make_config(self.tmp, make_watch())
        self.sent: list[str] = []
        self.transport = Transport("capture", self.sent.append)
        patcher = patch.dict(PROVIDERS, {"fake": FakeProvider})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_once(self, **kwargs: object):
        return engine.run(self.config, transports=[self.transport], env={}, **kwargs)

    def test_providers_see_the_process_environment_not_just_the_overrides(self) -> None:
        seen: dict[str, str] = {}

        class EnvProbe(Provider):
            name = "envprobe"

            def search(self, watch):  # noqa: ARG002 - the test only inspects env
                seen.update(self.env)
                return []

        watch = make_watch(providers=("envprobe",))
        with (
            patch.dict(PROVIDERS, {"envprobe": EnvProbe}),
            patch.dict(os.environ, {"GFWEB_MAX_REQUESTS": "7"}),
        ):
            engine.current(watch, env={"CACHE_TTL_SECONDS": "0"})
        self.assertEqual(seen.get("GFWEB_MAX_REQUESTS"), "7")

    # -- alerting policy ---------------------------------------------------
    def test_first_match_is_announced_and_delivered(self) -> None:
        result = self.run_once()
        self.assertEqual(len(result.alerts), 1)
        self.assertEqual(result.alerts[0].reason, "first")
        self.assertEqual(result.delivered, ["capture"])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("MAD → FCO", self.sent[0])

    def test_same_fare_is_not_announced_twice(self) -> None:
        self.run_once()
        second = self.run_once()
        self.assertEqual(second.alerts, [])
        self.assertEqual(len(self.sent), 1)

    def test_price_drop_after_cooldown_is_announced(self) -> None:
        self.run_once()
        FakeProvider.fares = [make_fare(price=Decimal("33.99"))]  # exactly -15%
        with Store(self.config.state_path) as store:
            store.record_alert("Rome", make_fare(), now=utcnow() - timedelta(hours=13))
        result = self.run_once()
        self.assertEqual(len(result.alerts), 1)
        self.assertEqual(result.alerts[0].reason, "drop")
        self.assertEqual(result.alerts[0].previous_price, Decimal("39.99"))

    def test_small_drop_inside_cooldown_is_held(self) -> None:
        self.run_once()
        FakeProvider.fares = [make_fare(price=Decimal("33.99"))]
        result = self.run_once()
        self.assertEqual(result.alerts, [])

    def test_crash_inside_cooldown_breaks_the_cooldown(self) -> None:
        self.run_once()
        FakeProvider.fares = [make_fare(price=Decimal("19.99"))]  # -50%
        result = self.run_once()
        self.assertEqual(len(result.alerts), 1)
        self.assertEqual(result.alerts[0].reason, "drop")

    def test_tiny_drop_is_ignored_even_after_cooldown(self) -> None:
        self.run_once()
        FakeProvider.fares = [make_fare(price=Decimal("39.00"))]  # -2.5%
        with Store(self.config.state_path) as store:
            store.record_alert("Rome", make_fare(), now=utcnow() - timedelta(days=3))
        self.assertEqual(self.run_once().alerts, [])

    # -- filtering and ranking ---------------------------------------------
    def test_over_budget_fare_is_checked_but_not_announced(self) -> None:
        FakeProvider.fares = [make_fare(price=Decimal("99.00"))]
        result = self.run_once()
        self.assertEqual(result.fares_seen, 1)
        self.assertEqual(result.alerts, [])

    def test_cheapest_fares_win_and_max_alerts_caps_the_batch(self) -> None:
        FakeProvider.fares = [
            make_fare(departure=make_fare().departure.replace(day=day), price=Decimal(price))
            for day, price in ((2, "40.00"), (3, "20.00"), (4, "30.00"), (5, "10.00"), (6, "25.00"))
        ]
        result = self.run_once()
        prices = [alert.fare.price for alert in result.alerts]
        self.assertEqual(prices, [Decimal("10.00"), Decimal("20.00"), Decimal("25.00")])

    def test_fares_outside_the_watch_are_dropped(self) -> None:
        FakeProvider.fares = [make_fare(departure=make_fare().departure.replace(year=2028))]
        result = self.run_once()
        self.assertEqual(result.alerts, [])
        with Store(self.config.state_path) as store:
            self.assertEqual(store.history("Rome"), [])

    def test_commercial_mode_skips_a_provider_without_a_licence(self) -> None:
        FakeProvider.commercial_ok = False
        self.addCleanup(setattr, FakeProvider, "commercial_ok", True)
        result = engine.run(
            self.config, transports=[self.transport], env={"FLIGHTWATCH_MODE": "commercial"}
        )
        self.assertEqual(result.alerts, [])
        self.assertTrue(any("no licence" in error for error in result.errors))

    def test_personal_mode_ignores_the_licence_flag(self) -> None:
        FakeProvider.commercial_ok = False
        self.addCleanup(setattr, FakeProvider, "commercial_ok", True)
        result = engine.run(
            self.config, transports=[self.transport], env={"FLIGHTWATCH_MODE": "personal"}
        )
        self.assertEqual(len(result.alerts), 1)

    def test_only_selected_watches_run(self) -> None:
        self.config = make_config(self.tmp, make_watch(), make_watch(name="Lisbon"))
        result = self.run_once(only=["Lisbon"])
        self.assertEqual(result.watches, 1)
        self.assertEqual(result.alerts[0].watch_name, "Lisbon")

    # -- failure handling ---------------------------------------------------
    def test_alert_language_reaches_the_channel(self) -> None:
        spanish: list[str] = []
        engine.run(
            self.config,
            transports=[Transport("es", spanish.append)],
            env={},
            lang="es",
        )
        self.assertIn("por persona", spanish[0])
        self.assertIn("oferta", spanish[0])

    def test_provider_failure_is_recorded_not_raised(self) -> None:
        FakeProvider.error = ProviderError("boom")
        result = self.run_once()
        self.assertEqual(result.alerts, [])
        self.assertTrue(any("boom" in error for error in result.errors))

    def test_unknown_provider_is_reported(self) -> None:
        self.config = make_config(self.tmp, make_watch(providers=("nope",)))
        result = self.run_once()
        self.assertTrue(any("unknown provider" in error for error in result.errors))

    def test_no_channel_configured_is_reported_as_an_error(self) -> None:
        result = engine.run(self.config, transports=[], env={})
        self.assertEqual(len(result.alerts), 1)
        self.assertTrue(any("no notification channel" in error for error in result.errors))

    # -- persistence --------------------------------------------------------
    def test_failed_delivery_keeps_the_alert_for_the_next_run(self) -> None:
        def broken(_: str) -> None:
            raise RuntimeError("telegram is down")

        first = engine.run(
            self.config, transports=[Transport("broken", broken, max_chars=4000)], env={}
        )
        self.assertEqual(len(first.alerts), 1)
        self.assertEqual(first.delivered, [])
        self.assertTrue(any("retried" in error for error in first.errors))
        with Store(self.config.state_path) as store:
            self.assertIsNone(store.last_alert("Rome", make_fare()))

        second = self.run_once()
        self.assertEqual(len(second.alerts), 1, "the alert must not be marked as sent")
        self.assertEqual(second.delivered, ["capture"])

    def test_dry_run_announces_but_persists_nothing(self) -> None:
        first = self.run_once(dry_run=True)
        second = self.run_once(dry_run=True)
        self.assertEqual(len(first.alerts), 1)
        self.assertEqual(len(second.alerts), 1, "a dry run must not consume the alert")
        with Store(self.config.state_path) as store:
            self.assertIsNone(store.last_alert("Rome", make_fare()))

    def test_history_accumulates_across_runs(self) -> None:
        self.run_once()
        FakeProvider.fares = [make_fare(price=Decimal("29.99"))]
        self.run_once()
        with Store(self.config.state_path) as store:
            rows = store.history("Rome")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["price"], "29.99")


if __name__ == "__main__":
    unittest.main()


class MultiCityRunTest(unittest.TestCase):
    def setUp(self) -> None:
        from flightwatch import cache

        cache.clear()
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_legs_are_chained_and_prices_summed(self) -> None:
        from flightwatch.engine import run

        legs = {
            ("MAD", "FCO"): make_fare(
                origin="MAD", destination="FCO", departure=date(2027, 3, 2), price=Decimal("30")
            ),
            ("FCO", "VCE"): make_fare(
                origin="FCO", destination="VCE", departure=date(2027, 3, 5), price=Decimal("20")
            ),
            ("VCE", "MAD"): make_fare(
                origin="VCE", destination="MAD", departure=date(2027, 3, 8), price=Decimal("25")
            ),
        }

        class LegProvider(Provider):
            name = "ryanair"

            def search(self, watch):  # noqa: ARG002
                return [legs[(watch.origins[0], watch.destinations[0])]]

        watch = Watch(
            name="Roma–Venecia",
            origins=("MAD",),
            destinations=(),
            date_from=date(2027, 3, 1),
            date_to=date(2027, 3, 20),
            max_price=Decimal("200"),
            providers=("ryanair",),
            legs=("MAD", "FCO", "VCE", "MAD"),
            leg_stay_days=3,
        )
        sent: list[str] = []
        transport = Transport("capture", sent.append)
        with patch.dict(PROVIDERS, {"ryanair": LegProvider}):
            result = run(
                Config(watches=(watch,), path=self.root, state_path=self.root / "s.db"),
                transports=[transport],
                env={"CACHE_TTL_SECONDS": "0"},
                lang="es",
            )
        self.assertEqual(result.errors, [])
        self.assertEqual(len(result.alerts), 1)
        alert = result.alerts[0]
        self.assertEqual(alert.fare.price, Decimal("75"))
        self.assertEqual(alert.fare.departure, date(2027, 3, 2))
        self.assertEqual(alert.fare.return_date, date(2027, 3, 8))
        self.assertIn("MAD→FCO 02/03", alert.fare.note or "")
        self.assertIn("tramos", sent[0])
