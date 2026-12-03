from __future__ import annotations

import base64
import json
import sqlite3
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flightwatch import net
from flightwatch.bot.api import TelegramAPI
from flightwatch.bot.app import Bot
from flightwatch.bot.storage import SCHEMA, BotStore
from flightwatch.providers import PROVIDERS, GoogleFlightsWebProvider, get
from flightwatch.providers.base import ProviderError
from flightwatch.providers.googleflights_web import encode_tfs
from tests.fake_telegram import FakeTelegram
from tests.helpers import make_watch


def _seg(
    from_iata: str,
    from_name: str,
    to_iata: str,
    to_name: str,
    dep_time: list[int | None],
    dep_date: list[int],
    arr_time: list[int] | None = None,
    arr_date: list[int] | None = None,
    duration: int = 150,
    plane: str = "Airbus A320",
) -> list[object]:
    """Build a Google Flights ds:1 segment array matching the documented indices."""
    seg: list[object] = [None] * 22
    seg[3] = from_iata
    seg[4] = from_name
    seg[5] = to_name
    seg[6] = to_iata
    seg[8] = dep_time
    seg[10] = arr_time or [12, 0]
    seg[11] = duration
    seg[17] = plane
    seg[20] = dep_date
    seg[21] = arr_date or dep_date
    return seg


def _ds1_html(payload: object) -> str:
    data_json = json.dumps(payload)
    return (
        "<html><body>"
        f'<script class="ds:1">'
        f'AF_initDataCallback({{key: "ds:1", data:{data_json}, sideChannel: {{}}}});</script>'
        "</body></html>"
    )


class TfsEncoderTest(unittest.TestCase):
    def test_one_way_golden(self) -> None:
        encoded = encode_tfs([("MAD", "FCO", date(2027, 3, 10))])
        self.assertEqual(encoded, "GhoSCjIwMjctMDMtMTBqBRIDTUFEcgUSA0ZDT0IBAUgBmAEC")
        self.assertEqual(
            base64.b64decode(encoded),
            b"\x1a\x1a\x12\n2027-03-10j\x05\x12\x03MADr\x05\x12\x03FCOB\x01\x01H\x01\x98\x01\x02",
        )

    def test_round_trip_golden(self) -> None:
        encoded = encode_tfs(
            [
                ("MAD", "FCO", date(2027, 3, 10)),
                ("FCO", "MAD", date(2027, 3, 17)),
            ]
        )
        self.assertEqual(
            encoded,
            "GhoSCjIwMjctMDMtMTBqBRIDTUFEcgUSA0ZDTxoaEgoyMDI3LTAzLTE3agUSA0ZDT3IFEgNNQURCAQFIAZgBAQ==",
        )
        self.assertEqual(
            base64.b64decode(encoded),
            b"\x1a\x1a\x12\n2027-03-10j\x05\x12\x03MADr\x05\x12\x03FCO"
            b"\x1a\x1a\x12\n2027-03-17j\x05\x12\x03FCOr\x05\x12\x03MADB\x01\x01H\x01\x98\x01\x01",
        )

    def test_two_legs_produce_two_flight_data_blocks(self) -> None:
        raw = base64.b64decode(
            encode_tfs(
                [
                    ("MAD", "FCO", date(2027, 4, 1)),
                    ("FCO", "MAD", date(2027, 4, 5)),
                ]
            )
        )
        # Each FlightData block opens with field-3 length-delimited tag 0x1a and length 0x1a.
        self.assertEqual(raw.count(b"\x1a\x1a\x12\n"), 2)


class ParserTest(unittest.TestCase):
    def setUp(self) -> None:
        self.provider = GoogleFlightsWebProvider(env={})

    def test_parses_direct_and_connecting_itineraries(self) -> None:
        direct_row = [
            [
                "W6",
                ["Wizz Air"],
                [
                    _seg(
                        "MAD",
                        "Madrid",
                        "FCO",
                        "Rome Fiumicino",
                        [9],  # minute omitted when zero -> 09:00
                        [2027, 3, 10],
                    )
                ],
            ],
            [[None, 42]],
        ]
        two_seg_row = [
            [
                "IB",
                ["Iberia", "Vueling"],
                [
                    _seg("MAD", "Madrid", "BCN", "Barcelona", [14, 5], [2027, 3, 10]),
                    _seg("BCN", "Barcelona", "FCO", "Rome Fiumicino", [16, 30], [2027, 3, 10]),
                ],
            ],
            [[None, 89]],
        ]
        malformed_rows = [
            "bad",
            [[]],
            [["IB", ["Iberia"], []], [[None, 10]]],
            [["IB", ["Iberia"], [_seg("MAD", "Madrid", "FCO", "Rome", [8, 0], [2027, 3, 10])]], []],
            [
                ["IB", ["Iberia"], [_seg("MAD", "Madrid", "FCO", "Rome", [8, 0], [2027, 3, 10])]],
                [[None, None]],
            ],
        ]
        html = _ds1_html([None, None, None, [[direct_row, two_seg_row, *malformed_rows]]])
        fares = self.provider._parse(html, "MAD", "FCO", date(2027, 3, 10), None, "EUR")

        self.assertEqual(len(fares), 2)
        self.assertEqual(fares[0].provider, "googleflights_web")
        self.assertEqual(fares[0].price, Decimal("42"))
        self.assertEqual(fares[0].airline, "Wizz Air")
        self.assertEqual(fares[0].departure_time, "09:00")
        self.assertEqual(fares[0].departure, date(2027, 3, 10))
        self.assertEqual(fares[0].note, "directo")
        self.assertIn("google.com/travel/flights", fares[0].booking_url or "")

        self.assertEqual(fares[1].price, Decimal("89"))
        self.assertEqual(fares[1].airline, "Iberia, Vueling")
        self.assertEqual(fares[1].departure_time, "14:05")
        self.assertEqual(fares[1].note, "1 escala(s)")

    def test_zero_hour_and_airline_code_fallback(self) -> None:
        row = [
            [
                "FR",
                [],
                [_seg("MAD", "Madrid", "FCO", "Rome", [], [2027, 3, 10])],
            ],
            [[None, 25]],
        ]
        html = _ds1_html([None, None, None, [[row]]])
        fares = self.provider._parse(html, "MAD", "FCO", date(2027, 3, 10), None, "EUR")
        self.assertEqual(len(fares), 1)
        self.assertEqual(fares[0].airline, "FR")
        self.assertEqual(fares[0].departure_time, "00:00")

    def test_consent_page_raises_explicit_error(self) -> None:
        with self.assertRaises(ProviderError) as ctx:
            self.provider._parse(
                "<html>ConsentUi</html>", "MAD", "FCO", date(2027, 3, 10), None, "EUR"
            )
        self.assertIn("consent", str(ctx.exception).lower())

    def test_missing_script_raises_provider_error(self) -> None:
        with self.assertRaises(ProviderError):
            self.provider._parse(
                "<html>nothing here</html>", "MAD", "FCO", date(2027, 3, 10), None, "EUR"
            )

    def test_null_rows_returns_empty_list(self) -> None:
        html = _ds1_html([None, None, None, [None]])
        fares = self.provider._parse(html, "MAD", "FCO", date(2027, 3, 10), None, "EUR")
        self.assertEqual(fares, [])


class SearchBehaviourTest(unittest.TestCase):
    def test_sampling_and_request_cap_on_30_day_window(self) -> None:
        watch = make_watch(
            origins=("MAD",),
            destinations=("FCO",),
            date_from=date(2027, 3, 1),
            date_to=date(2027, 3, 30),  # 30 days -> 10 samples at step 3
            max_price=None,
        )
        empty_html = _ds1_html([None, None, None, [None]])
        provider = GoogleFlightsWebProvider(env={})
        with (
            patch("flightwatch.providers.googleflights_web._sleep") as sleep_mock,
            patch.object(net, "get_text", return_value=empty_html) as get_mock,
        ):
            fares = provider.search(watch)
        self.assertEqual(fares, [])
        self.assertEqual(get_mock.call_count, 10)
        self.assertLessEqual(get_mock.call_count, 12)
        self.assertEqual(sleep_mock.call_count, 9)  # never before the first request

    def test_cap_truncates_multi_route_search_and_logs(self) -> None:
        watch = make_watch(
            origins=("MAD", "BCN"),
            destinations=("FCO", "MXP"),
            date_from=date(2027, 3, 1),
            date_to=date(2027, 3, 30),
            max_price=None,
        )
        empty_html = _ds1_html([None, None, None, [None]])
        provider = GoogleFlightsWebProvider(
            env={"GFWEB_SAMPLE_STEP": "1", "GFWEB_MAX_REQUESTS": "5"}
        )
        with (
            patch("flightwatch.providers.googleflights_web._sleep"),
            patch.object(net, "get_text", return_value=empty_html) as get_mock,
            self.assertLogs("flightwatch.providers.googleflights_web", level="INFO") as logs,
        ):
            provider.search(watch)
        self.assertEqual(get_mock.call_count, 5)
        self.assertTrue(any("truncat" in line.lower() for line in logs.output))

    def test_one_failed_date_keeps_the_fares_from_the_others(self) -> None:
        watch = make_watch(
            origins=("MAD",),
            destinations=("FCO",),
            date_from=date(2027, 3, 1),
            date_to=date(2027, 3, 3),
            max_price=None,
        )
        row = [
            ["FR", ["Ryanair"], [_seg("MAD", "Madrid", "FCO", "Rome", [9, 30], [2027, 3, 1])]],
            [[None, 49]],
        ]
        cheaper = [
            ["FR", ["Ryanair"], [_seg("MAD", "Madrid", "FCO", "Rome", [9, 30], [2027, 3, 1])]],
            [[None, 39]],
        ]
        good_html = _ds1_html([None, None, None, [[row, None]]])
        cheaper_html = _ds1_html([None, None, None, [[cheaper, None]]])
        provider = GoogleFlightsWebProvider(env={"GFWEB_SAMPLE_STEP": "1"})
        with (
            patch("flightwatch.providers.googleflights_web._sleep"),
            patch.object(
                net,
                "get_text",
                side_effect=[good_html, ProviderError("boom"), cheaper_html],
            ),
        ):
            fares = provider.search(watch)
        self.assertEqual(len(fares), 2)  # the two good dates survive the bad one

    def test_every_date_failing_raises_so_the_engine_logs_it(self) -> None:
        watch = make_watch(
            origins=("MAD",),
            destinations=("FCO",),
            date_from=date(2027, 3, 1),
            date_to=date(2027, 3, 2),
            max_price=None,
        )
        provider = GoogleFlightsWebProvider(env={"GFWEB_SAMPLE_STEP": "1"})
        with (
            patch("flightwatch.providers.googleflights_web._sleep"),
            patch.object(net, "get_text", side_effect=ProviderError("consent")),
            self.assertRaises(ProviderError),
        ):
            provider.search(watch)

    def test_knobs_clamp_to_minimum_one(self) -> None:
        provider = GoogleFlightsWebProvider(
            env={"GFWEB_SAMPLE_STEP": "0", "GFWEB_MAX_REQUESTS": "-4"}
        )
        self.assertEqual(provider.sample_step, 1)
        self.assertEqual(provider.max_requests, 1)

    def test_respects_depart_weekdays_and_round_trip(self) -> None:
        # 2027-03-01 is Monday; (4,) = Fridays only (Mar 5, 12, 19, 26)
        watch = make_watch(
            origins=("MAD",),
            destinations=("FCO",),
            date_from=date(2027, 3, 1),
            date_to=date(2027, 3, 31),
            round_trip=True,
            trip_days=(3, 5),  # mid = 4 nights
            depart_weekdays=(4,),
            max_price=None,
        )
        row = [
            ["W6", ["Wizz Air"], [_seg("MAD", "Madrid", "FCO", "Rome", [10, 0], [2027, 3, 5])]],
            [[None, 55]],
        ]
        html = _ds1_html([None, None, None, [[row]]])
        provider = GoogleFlightsWebProvider(env={"GFWEB_SAMPLE_STEP": "2"})
        with (
            patch("flightwatch.providers.googleflights_web._sleep"),
            patch.object(net, "get_text", return_value=html) as get_mock,
        ):
            fares = provider.search(watch)
        # 4 Fridays in Mar 2027, step 2 -> 2 requests (Mar 5, Mar 19)
        self.assertEqual(get_mock.call_count, 2)
        self.assertTrue(all(fare.departure.weekday() == 4 for fare in fares))
        self.assertTrue(
            all(fare.return_date == fare.departure + timedelta(days=4) for fare in fares)
        )
        self.assertEqual(fares[0].return_date, date(2027, 3, 9))

        first_call = get_mock.call_args_list[0]
        self.assertEqual(first_call.args[0], "https://www.google.com/travel/flights/search")
        self.assertEqual(first_call.kwargs["params"]["hl"], "en")
        self.assertEqual(first_call.kwargs["params"]["curr"], "EUR")
        self.assertEqual(first_call.kwargs["timeout"], 45.0)
        self.assertEqual(first_call.kwargs["attempts"], 1)
        headers = first_call.kwargs["headers"]
        self.assertIn("CONSENT=", headers["Cookie"])
        self.assertIn("User-Agent", headers)
        self.assertIn("Accept-Language", headers)

    def test_deduplicates_and_sorts_by_price(self) -> None:
        watch = make_watch(
            origins=("MAD",),
            destinations=("FCO",),
            date_from=date(2027, 3, 10),
            date_to=date(2027, 3, 10),
            max_price=None,
        )
        row_expensive = [
            ["IB", ["Iberia"], [_seg("MAD", "Madrid", "FCO", "Rome", [18, 0], [2027, 3, 10])]],
            [[None, 120]],
        ]
        row_cheap_1 = [
            ["FR", ["Ryanair"], [_seg("MAD", "Madrid", "FCO", "Rome", [6, 30], [2027, 3, 10])]],
            [[None, 35]],
        ]
        row_cheap_dup = [
            ["FR", ["Ryanair"], [_seg("MAD", "Madrid", "FCO", "Rome", [21, 15], [2027, 3, 10])]],
            [[None, 35]],
        ]
        html = _ds1_html([None, None, None, [[row_expensive, row_cheap_1, row_cheap_dup]]])
        provider = GoogleFlightsWebProvider(env={})
        with patch.object(net, "get_text", return_value=html):
            fares = provider.search(watch)
        self.assertEqual(
            [(f.price, f.airline) for f in fares],
            [(Decimal("35"), "Ryanair"), (Decimal("120"), "Iberia")],
        )

    def test_http_error_is_wrapped_in_provider_error(self) -> None:
        watch = make_watch(date_from=date(2027, 3, 10), date_to=date(2027, 3, 10))
        provider = GoogleFlightsWebProvider(env={})
        with (
            patch.object(
                net, "get_text", side_effect=net.HttpError(429, "https://x", "rate limit")
            ),
            self.assertRaises(ProviderError),
        ):
            provider.search(watch)

    def test_anywhere_watch_raises_provider_error(self) -> None:
        provider = GoogleFlightsWebProvider(env={})
        with self.assertRaises(ProviderError):
            provider.search(make_watch(destinations=()))


class RegistryAndBotIntegrationTest(unittest.TestCase):
    def test_registry_and_metadata(self) -> None:
        self.assertIn("googleflights_web", PROVIDERS)
        self.assertIs(get("googleflights_web"), GoogleFlightsWebProvider)
        self.assertTrue(GoogleFlightsWebProvider.available(env={}))
        self.assertFalse(GoogleFlightsWebProvider.commercial_ok)
        self.assertEqual(GoogleFlightsWebProvider.license, "unofficial")
        self.assertEqual(GoogleFlightsWebProvider.cache_ttl, 43200.0)
        self.assertTrue(GoogleFlightsWebProvider.requires_destination)

    def test_bot_providers_always_include_googleflights_web(self) -> None:
        fake = FakeTelegram().start()
        self.addCleanup(fake.stop)
        with TemporaryDirectory() as tmp:
            api = TelegramAPI("123:TEST", base=fake.base_url)
            bot_plain = Bot(api=api, data_dir=tmp, env={})
            self.assertEqual(bot_plain._providers(), ("ryanair", "googleflights_web"))
            bot_tp = Bot(api=api, data_dir=tmp, env={"TRAVELPAYOUTS_TOKEN": "tok"})
            self.assertEqual(bot_tp._providers(), ("ryanair", "travelpayouts", "googleflights_web"))

    def test_storage_migration_from_v2_adds_googleflights_web_idempotently(self) -> None:
        with TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "bot.sqlite3"
            conn = sqlite3.connect(db_path)
            conn.executescript(SCHEMA)
            conn.execute("ALTER TABLE users ADD COLUMN source TEXT")
            conn.execute("INSERT INTO meta (key, value) VALUES ('schema_version', '2')")
            spec_missing = json.dumps(
                {
                    "name": "MAD -> FCO",
                    "origins": ["MAD"],
                    "destinations": ["FCO"],
                    "date_from": "2027-03-01",
                    "date_to": "2027-03-31",
                    "providers": ["ryanair"],
                }
            )
            spec_present = json.dumps(
                {
                    "name": "MAD -> BCN",
                    "origins": ["MAD"],
                    "destinations": ["BCN"],
                    "date_from": "2027-04-01",
                    "date_to": "2027-04-30",
                    "providers": ["ryanair", "googleflights_web"],
                }
            )
            conn.execute(
                "INSERT INTO watches (chat_id, watch_id, spec, active, created_at)"
                " VALUES (1, 'w1', ?, 1, '2026-11-01T00:00:00+00:00')",
                (spec_missing,),
            )
            conn.execute(
                "INSERT INTO watches (chat_id, watch_id, spec, active, created_at)"
                " VALUES (1, 'w2', ?, 1, '2026-11-01T00:00:00+00:00')",
                (spec_present,),
            )
            conn.commit()
            conn.close()

            store = BotStore(db_path)
            self.assertEqual(store.schema_version(), 3)
            w1 = store.get(1, "w1")
            w2 = store.get(1, "w2")
            assert w1 is not None and w2 is not None
            self.assertEqual(w1.watch.providers, ("ryanair", "googleflights_web"))
            self.assertEqual(w2.watch.providers, ("ryanair", "googleflights_web"))

            # Reopening is idempotent and never duplicates the provider.
            store_again = BotStore(db_path)
            self.assertEqual(store_again.schema_version(), 3)
            w1_again = store_again.get(1, "w1")
            assert w1_again is not None
            self.assertEqual(w1_again.watch.providers, ("ryanair", "googleflights_web"))


if __name__ == "__main__":
    unittest.main()
