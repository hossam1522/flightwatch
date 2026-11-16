from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flightwatch import publisher
from flightwatch.models import Fare, Watch
from flightwatch.providers.base import Provider
from tests.helpers import make_fare

ENV = {
    "TRAVELPAYOUTS_MARKER": "806700",
    "TRAVELPAYOUTS_SUBID": "Canal Bot!",
}


class FakeProvider(Provider):
    name = "ryanair"
    fares: list[Fare] = []

    def search(self, watch: Watch) -> list[Fare]:
        return [fare for fare in type(self).fares if fare.origin in watch.origins]


class FakeApi:
    def __init__(self) -> None:
        self.sent: list[tuple[object, str]] = []

    def send_message(self, chat_id: object, text: str, **_kwargs: object) -> None:
        self.sent.append((chat_id, text))


class LinksTest(unittest.TestCase):
    def test_affiliate_link_encodes_route_dates_and_marker(self) -> None:
        fare = make_fare(origin="MAD", destination="RBA", departure=date(2026, 12, 9))
        link = publisher.affiliate_link(fare, ENV)
        self.assertEqual(
            link, "https://www.aviasales.com/search/MAD0912RBA1?marker=806700.canalbot"
        )

    def test_affiliate_link_includes_the_return_date(self) -> None:
        fare = make_fare(
            origin="AGP",
            destination="LIS",
            departure=date(2026, 12, 12),
            return_date=date(2026, 12, 15),
        )
        self.assertIn("/AGP1212LIS1512", publisher.affiliate_link(fare, ENV) or "")

    def test_without_a_marker_there_is_no_affiliate_link(self) -> None:
        self.assertIsNone(publisher.affiliate_link(make_fare(), {}))

    def test_existing_affiliate_links_are_kept(self) -> None:
        fare = make_fare(booking_url="https://www.aviasales.com/search/X?marker=99.other")
        self.assertEqual(publisher.with_links([fare], ENV)[0].booking_url, fare.booking_url)

    def test_provider_mode_keeps_the_quoted_link(self) -> None:
        fare = make_fare(booking_url="https://www.google.com/travel/flights?q=x")
        result = publisher.with_links([fare], {**ENV, "CHANNEL_LINK_MODE": "provider"})
        self.assertEqual(result[0].booking_url, fare.booking_url)


class LinkEnvTest(unittest.TestCase):
    def test_channel_links_use_their_own_subid(self) -> None:
        merged = publisher.link_env({**ENV, "TRAVELPAYOUTS_SUBID": "telegram_bot"})
        self.assertEqual(merged["TRAVELPAYOUTS_SUBID"], "canal")

    def test_channel_subid_can_be_overridden(self) -> None:
        merged = publisher.link_env({**ENV, "CHANNEL_SUBID": "web"})
        self.assertEqual(merged["TRAVELPAYOUTS_SUBID"], "web")


class CollectTest(unittest.TestCase):
    def setUp(self) -> None:
        FakeProvider.fares = [
            make_fare(
                origin="MAD", destination="OPO", price=Decimal("19.99"), departure=date(2026, 12, 1)
            ),
            make_fare(
                origin="MAD", destination="LIS", price=Decimal("25.00"), departure=date(2026, 12, 2)
            ),
            make_fare(
                origin="MAD", destination="OPO", price=Decimal("29.99"), departure=date(2026, 12, 3)
            ),
            make_fare(
                origin="AGP", destination="IBZ", price=Decimal("15.00"), departure=date(2026, 12, 4)
            ),
        ]
        patcher = patch.dict(publisher.PROVIDERS, {"ryanair": FakeProvider})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_ranks_per_origin_and_collapses_destinations(self) -> None:
        by_origin = publisher.collect(
            ("MAD", "AGP"), per_origin=2, env={}, today=date(2026, 11, 16)
        )
        self.assertEqual([fare.destination for fare in by_origin["MAD"]], ["OPO", "LIS"])
        self.assertEqual(by_origin["MAD"][0].price, Decimal("19.99"))
        self.assertEqual([fare.destination for fare in by_origin["AGP"]], ["IBZ"])

    def test_budget_filters_the_feed(self) -> None:
        by_origin = publisher.collect(
            ("MAD",), per_origin=5, env={}, max_price=Decimal("20"), today=date(2026, 11, 16)
        )
        self.assertEqual([fare.destination for fare in by_origin["MAD"]], ["OPO"])

    def test_unknown_origin_yields_nothing(self) -> None:
        self.assertEqual(publisher.collect(("XXX",), env={}, today=date(2026, 11, 16)), {})


class RoundTripProvider(Provider):
    """Answers for whichever destinations the rotation asked about."""

    name = "ryanair"

    def search(self, watch: Watch) -> list[Fare]:
        return [
            make_fare(
                origin=watch.origins[0],
                destination=destination,
                price=Decimal(38 + 14 * index),
                departure=watch.date_from + timedelta(days=10 + index),
                return_date=watch.date_from + timedelta(days=13 + index),
            )
            for index, destination in enumerate(watch.destinations)
        ]


class RoundTripTest(unittest.TestCase):
    def setUp(self) -> None:
        patcher = patch.dict(publisher.PROVIDERS, {"ryanair": RoundTripProvider})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_round_trip_collect_keeps_pairs_and_sorts_by_price(self) -> None:
        by_origin = publisher.collect_round_trips(
            ("MAD",), per_origin=2, env={}, today=date(2026, 11, 16)
        )
        fares = by_origin["MAD"]
        self.assertTrue(all(fare.return_date for fare in fares))
        self.assertEqual([fare.price for fare in fares], sorted(fare.price for fare in fares))
        self.assertLessEqual(len(fares), 2)

    def test_slots_alternate_one_way_and_return(self) -> None:
        env = {"CHANNEL_TRIP": "mixed"}
        self.assertEqual(publisher.trip_for_slot(env, 0), "one-way")
        self.assertEqual(publisher.trip_for_slot(env, 1), "round-trip")

    def test_slots_are_parsed_and_sorted(self) -> None:
        self.assertEqual(publisher.slots_from_env({"CHANNEL_SLOTS": "20, 9,14"}), (9, 14, 20))
        self.assertEqual(publisher.slots_from_env({}), (9,))
        self.assertEqual(publisher.slots_from_env({"CHANNEL_SLOTS": "99"}), (9,))


class SlotRetryTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = publisher.ChannelStore(Path(self._tmp.name) / "channel.sqlite3")
        self.now = datetime(2026, 11, 16, 9, 0)

    def test_a_working_slot_is_published_once(self) -> None:
        calls = []
        outcome = publisher.process_slot(
            self.store, "2026-11-16:09", now=self.now, publish=lambda: calls.append(1)
        )
        self.assertEqual(outcome, "published")
        self.assertTrue(self.store.slot_done("2026-11-16:09"))
        again = publisher.process_slot(
            self.store, "2026-11-16:09", now=self.now, publish=lambda: calls.append(1)
        )
        self.assertEqual(again, "done")
        self.assertEqual(len(calls), 1)

    def test_a_failing_slot_waits_before_retrying(self) -> None:
        def boom() -> None:
            raise RuntimeError("ryanair said no")

        first = publisher.process_slot(self.store, "2026-11-16:09", now=self.now, publish=boom)
        self.assertEqual(first, "failed")
        self.assertFalse(self.store.slot_done("2026-11-16:09"))
        waiting = publisher.process_slot(self.store, "2026-11-16:09", now=self.now, publish=boom)
        self.assertEqual(waiting, "waiting")

    def test_three_failures_give_up_and_are_recorded(self) -> None:
        def boom() -> None:
            raise RuntimeError("timeout")

        moment = self.now
        outcomes = []
        for _ in range(3):
            outcomes.append(
                publisher.process_slot(self.store, "2026-11-16:09", now=moment, publish=boom)
            )
            moment = moment + publisher.RETRY_AFTER
        self.assertEqual(outcomes, ["failed", "failed", "gave_up"])
        self.assertTrue(self.store.slot_done("2026-11-16:09"))
        self.assertIn("timeout", self.store.slot_error("2026-11-16:09") or "")


class RenderTest(unittest.TestCase):
    def test_digest_has_heading_prices_links_and_disclaimer(self) -> None:
        fare = make_fare(origin="MAD", destination="RBA", price=Decimal("14.99"))
        text = publisher.render({"MAD": [fare]}, today=date(2026, 11, 16))
        self.assertIn("Chollos desde MAD", text)
        self.assertIn("16/11", text)
        self.assertIn("€14.99", text)
        self.assertIn("<a href=", text)
        self.assertIn("sujetos a disponibilidad", text)

    def test_codes_are_shown_as_city_names(self) -> None:
        fare = make_fare(
            origin="MAD", destination="RAK", price=Decimal("29.98"), destination_name=None
        )
        text = publisher.render({"MAD": [fare]}, today=date(2026, 11, 16))
        self.assertIn("Marrakech", text)
        self.assertNotIn("· RAK ·", text)

    def test_affiliate_links_add_a_disclosure(self) -> None:
        fare = make_fare(
            origin="MAD",
            destination="FCO",
            price=Decimal("29.99"),
            booking_url="https://www.aviasales.com/search/x?marker=806700.canal",
        )
        text = publisher.render({"MAD": [fare]}, today=date(2026, 11, 16))
        self.assertIn("afiliado", text)

        plain = make_fare(origin="MAD", destination="FCO", price=Decimal("29.99"))
        text = publisher.render({"MAD": [plain]}, today=date(2026, 11, 16))
        self.assertNotIn("afiliado", text)

    def test_nothing_to_say_renders_empty(self) -> None:
        self.assertEqual(publisher.render({}), "")


class PublishTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = self._tmp.name
        self.api = FakeApi()
        self.fares = [make_fare(origin="MAD", destination="RBA", price=Decimal("14.99"))]
        patcher = patch.object(publisher, "collect", return_value={"MAD": self.fares})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_sends_once_then_stays_quiet(self) -> None:
        first = publisher.publish_once(
            self.api, "@canal", data_dir=self.dir, env=ENV, origins=("MAD",)
        )
        self.assertFalse(first.empty)
        self.assertEqual(len(self.api.sent), 1)
        self.assertEqual(self.api.sent[0][0], "@canal")

        second = publisher.publish_once(
            self.api, "@canal", data_dir=self.dir, env=ENV, origins=("MAD",)
        )
        self.assertTrue(second.empty, "the same deal must not be posted twice")
        self.assertEqual(len(self.api.sent), 1)

    def test_dry_run_sends_nothing_and_records_nothing(self) -> None:
        digest = publisher.publish_once(
            None, "@canal", data_dir=self.dir, env=ENV, origins=("MAD",), dry_run=True
        )
        self.assertFalse(digest.empty)
        self.assertEqual(self.api.sent, [])
        store = publisher.ChannelStore(Path(self.dir) / "channel.sqlite3")
        self.assertEqual(store.recently_posted(), set())

    def test_last_publish_date_is_recorded_for_the_daily_loop(self) -> None:
        publisher.publish_once(self.api, "@canal", data_dir=self.dir, env=ENV, origins=("MAD",))
        store = publisher.ChannelStore(Path(self.dir) / "channel.sqlite3")
        self.assertEqual(store.last_publish_date(), date.today().isoformat())


if __name__ == "__main__":
    unittest.main()
