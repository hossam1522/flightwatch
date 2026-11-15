from __future__ import annotations

import json
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from flightwatch import net
from flightwatch.providers import PROVIDERS, get
from flightwatch.providers.amadeus import AmadeusProvider, _sample_dates
from flightwatch.providers.base import ProviderError, google_flights_url
from flightwatch.providers.ryanair import RyanairProvider
from flightwatch.providers.travelpayouts import TravelpayoutsProvider, _months
from tests.helpers import make_watch

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class RegistryTest(unittest.TestCase):
    def test_every_provider_is_registered_under_its_name(self) -> None:
        for name, provider in PROVIDERS.items():
            self.assertEqual(provider.name, name)

    def test_unknown_name_raises_with_the_list(self) -> None:
        with self.assertRaises(ProviderError) as ctx:
            get("skyscanner")
        self.assertIn("ryanair", str(ctx.exception))

    def test_google_flights_url_is_openable(self) -> None:
        url = google_flights_url("MAD", "FCO", date(2027, 2, 9), date(2027, 2, 13))
        self.assertTrue(url.startswith("https://www.google.com/travel/flights?q="))
        self.assertIn("MAD", url)
        self.assertIn("through+2027-02-13", url)


class RyanairTest(unittest.TestCase):
    def setUp(self) -> None:
        self.provider = RyanairProvider(env={})

    def test_parses_one_way_fixture(self) -> None:
        watch = make_watch(round_trip=False)
        fares = self.provider._parse_one_way(fixture("ryanair_one_way.json"), watch, "MAD", "FCO")
        self.assertTrue(fares)
        fare = fares[0]
        self.assertEqual((fare.origin, fare.destination), ("MAD", "FCO"))
        self.assertEqual(fare.price, Decimal("19.99"))
        self.assertEqual(fare.return_date, None)
        self.assertEqual(fare.destination_name, "Roma Fiumicino")  # market=es-es in the capture
        self.assertTrue(fare.booking_url)

    def test_parses_round_trip_with_the_summary_total(self) -> None:
        watch = make_watch(round_trip=True, trip_days=(3, 5))
        fares = self.provider._parse_round_trip(
            fixture("ryanair_round_trip.json"), watch, "MAD", "FCO"
        )
        self.assertTrue(fares)
        fare = fares[0]
        self.assertIsNotNone(fare.return_date)
        # summary.price is the trip total (44.98), not the 20.99 outbound leg
        self.assertEqual(fare.price, Decimal("44.98"))
        self.assertEqual(fare.trip_days, 5)

    def test_parses_anywhere_fixture(self) -> None:
        watch = make_watch(destinations=())
        fares = self.provider._parse_one_way(fixture("ryanair_anywhere.json"), watch, "MAD", None)
        self.assertTrue(fares)
        for fare in fares:
            self.assertEqual(fare.origin, "MAD")
            self.assertEqual(len(fare.destination), 3)
            self.assertGreater(fare.price, Decimal("0"))

    def test_one_way_query_uses_the_window_and_a_valid_limit(self) -> None:
        watch = make_watch(round_trip=False)
        with patch("flightwatch.net.get_json", return_value={"fares": []}) as mocked:
            self.provider.search(watch)
        params = mocked.call_args.kwargs["params"]
        self.assertEqual(params["departureAirportIataCode"], "MAD")
        self.assertEqual(params["arrivalAirportIataCode"], "FCO")
        self.assertEqual(params["outboundDepartureDateFrom"], "2027-02-01")
        self.assertEqual(params["limit"], 50)

    def test_round_trip_query_stays_under_the_api_limit(self) -> None:
        watch = make_watch(round_trip=True, trip_days=(3, 5))
        with patch("flightwatch.net.get_json", return_value={"fares": []}) as mocked:
            self.provider.search(watch)
        params = mocked.call_args.kwargs["params"]
        self.assertEqual(params["limit"], 20)
        self.assertEqual(params["durationFrom"], 3)
        self.assertEqual(params["inboundDepartureDateFrom"], "2027-02-04")

    def test_bad_payload_is_a_provider_error(self) -> None:
        with (
            patch("flightwatch.net.get_json", return_value={"unexpected": True}),
            self.assertRaises(ProviderError),
        ):
            self.provider.search(make_watch(round_trip=False))

    def test_http_errors_are_wrapped(self) -> None:
        with (
            patch("flightwatch.net.get_json", side_effect=net.HttpError(503, "https://x", "down")),
            self.assertRaises(ProviderError),
        ):
            self.provider.search(make_watch(round_trip=False))


class TravelpayoutsTest(unittest.TestCase):
    def test_needs_a_token(self) -> None:
        with self.assertRaises(ProviderError) as ctx:
            TravelpayoutsProvider(env={}).search(make_watch())
        self.assertIn("TRAVELPAYOUTS_TOKEN", str(ctx.exception))

    def test_needs_explicit_destinations(self) -> None:
        provider = TravelpayoutsProvider(env={"TRAVELPAYOUTS_TOKEN": "t"})
        with self.assertRaises(ProviderError) as ctx:
            provider.search(make_watch(destinations=()))
        self.assertIn("anywhere", str(ctx.exception))

    def test_parses_cached_fares(self) -> None:
        provider = TravelpayoutsProvider(env={"TRAVELPAYOUTS_TOKEN": "t"})
        watch = make_watch()
        with patch("flightwatch.net.get_json", return_value=fixture("travelpayouts_cheap.json")):
            fares = provider.search(watch)
        self.assertEqual(len(fares), 2)
        cheapest = min(fares, key=lambda fare: fare.price)
        self.assertEqual(cheapest.price, Decimal("38"))
        self.assertEqual(cheapest.departure, date(2027, 2, 11))
        self.assertEqual(cheapest.return_date, date(2027, 2, 15))
        self.assertEqual(cheapest.airline, "FR")

    def test_months_cover_the_window_and_are_capped(self) -> None:
        months = _months(date(2027, 1, 15), date(2027, 3, 2))
        self.assertEqual([m.strftime("%Y-%m") for m in months], ["2027-01", "2027-02", "2027-03"])


class AmadeusTest(unittest.TestCase):
    def setUp(self) -> None:
        self.provider = AmadeusProvider(
            env={"AMADEUS_CLIENT_ID": "id", "AMADEUS_CLIENT_SECRET": "s"}
        )

    def test_parses_offers(self) -> None:
        fares = self.provider._parse(fixture("amadeus_offers.json"), "MAD", "FCO", make_watch())
        self.assertEqual(len(fares), 2)
        self.assertEqual(fares[0].price, Decimal("38.99"))
        self.assertEqual(fares[0].return_date, date(2027, 2, 15))
        self.assertEqual(fares[0].flight_number, "FR9602")
        self.assertIsNone(fares[1].return_date)
        self.assertEqual(fares[1].airline, "IB")

    def test_samples_a_few_dates_not_every_day(self) -> None:
        dates = _sample_dates(make_watch())
        self.assertEqual(len(dates), 3)
        self.assertEqual(dates[0], date(2027, 2, 1))
        self.assertLessEqual(dates[-1], date(2027, 2, 28))

    def test_token_is_fetched_once_and_reused(self) -> None:
        token_payload = json.dumps({"access_token": "abc", "expires_in": 1799}).encode()
        with (
            patch("flightwatch.net.request", return_value=(token_payload, {})) as token_call,
            patch("flightwatch.net.get_json", return_value={"data": []}) as offers_call,
        ):
            self.provider.search(make_watch())
        self.assertEqual(token_call.call_count, 1)
        self.assertIn("Authorization", offers_call.call_args_list[0].kwargs["headers"])

    def test_expired_token_is_refreshed(self) -> None:
        self.provider._token = "old"
        self.provider._expires_at = 0
        token_payload = json.dumps({"access_token": "new", "expires_in": 1799}).encode()
        with (
            patch("flightwatch.net.request", return_value=(token_payload, {})) as token_call,
            patch("flightwatch.net.get_json", return_value={"data": []}),
        ):
            self.provider.search(make_watch())
        self.assertEqual(token_call.call_count, 1)
        self.assertEqual(self.provider._token, "new")


if __name__ == "__main__":
    unittest.main()
