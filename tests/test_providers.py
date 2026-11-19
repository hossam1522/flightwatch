from __future__ import annotations

import json
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from flightwatch import net
from flightwatch import net as flightwatch_net
from flightwatch.providers import PROVIDERS, get
from flightwatch.providers.amadeus import AmadeusProvider, _sample_dates
from flightwatch.providers.base import ProviderError, google_flights_url
from flightwatch.providers.ryanair import RyanairProvider
from flightwatch.providers.travelpayouts import TravelpayoutsProvider, _months
from tests.helpers import make_fare, make_watch

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def routing(**by_fragment: dict):
    """Fake net.get_json that answers by URL fragment; unknown calls return empty."""

    def fake(url: str, params: dict | None = None, **kwargs: object) -> dict:
        for fragment, payload in by_fragment.items():
            if fragment in url:
                return payload
        return {"success": True, "data": []}

    return fake


def empty_calendar_then(list_fixture: str):
    """Fake net.get_json: empty per-day payloads, then the given list payload."""

    def fake(url: str, params: dict | None = None, **kwargs: object) -> dict:
        if "cheapestPerDay" in url:
            return {"outbound": {"fares": []}, "inbound": {"fares": []}}
        return fixture(list_fixture)

    return fake


class RegistryTest(unittest.TestCase):
    def test_every_provider_is_registered_under_its_name(self) -> None:
        for name, provider in PROVIDERS.items():
            self.assertEqual(provider.name, name)

    def test_unknown_name_raises_with_the_list(self) -> None:
        with self.assertRaises(ProviderError) as ctx:
            get("skyscanner")
        self.assertIn("ryanair", str(ctx.exception))

    def test_licence_flags_are_declared(self) -> None:
        self.assertEqual(RyanairProvider.license, "unofficial")
        self.assertFalse(RyanairProvider.commercial_ok)
        self.assertIn("personal use", RyanairProvider.licence_note)
        self.assertEqual(TravelpayoutsProvider.license, "official")
        self.assertTrue(TravelpayoutsProvider.commercial_ok)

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

    def test_fixed_destination_uses_the_per_day_calendar(self) -> None:
        watch = make_watch(round_trip=False)
        payload = fixture("ryanair_ow_per_day.json")
        with patch("flightwatch.net.get_json", return_value=payload) as mocked:
            fares = self.provider.search(watch)
        url = mocked.call_args.args[0]
        params = mocked.call_args.kwargs["params"]
        self.assertIn("/oneWayFares/MAD/FCO/cheapestPerDay", url)
        self.assertEqual(params["outboundMonthOfDate"], "2027-02-01")
        self.assertEqual(len(fares), len(payload["outbound"]["fares"]))
        self.assertIsNone(fares[0].return_date)
        self.assertTrue(fares[0].booking_url)

    def test_round_trip_calendar_pairs_the_cheapest_return_leg(self) -> None:
        watch = make_watch(round_trip=True, trip_days=(3, 5))
        with patch("flightwatch.net.get_json", return_value=fixture("ryanair_rt_per_day.json")):
            fares = self.provider.search(watch)
        self.assertTrue(all(fare.return_date for fare in fares))
        cheapest = min(fares, key=lambda fare: fare.price)
        # 2027-02-02 outbound 23.99 + 2027-02-05 inbound 28.63
        self.assertEqual(cheapest.price, Decimal("52.62"))
        self.assertEqual(cheapest.departure, date(2027, 2, 2))
        self.assertEqual(cheapest.return_date, date(2027, 2, 5))
        self.assertEqual(cheapest.trip_days, 3)

    def test_anywhere_uses_the_cheapest_list_endpoint(self) -> None:
        watch = make_watch(destinations=())
        with patch(
            "flightwatch.net.get_json", return_value=fixture("ryanair_anywhere.json")
        ) as mocked:
            fares = self.provider.search(watch)
        url = mocked.call_args.args[0]
        params = mocked.call_args.kwargs["params"]
        self.assertTrue(url.endswith("/oneWayFares"))
        self.assertNotIn("arrivalAirportIataCode", params)
        self.assertEqual(params["limit"], 50)
        self.assertTrue(fares)

    def test_empty_calendar_falls_back_to_the_list_endpoint(self) -> None:
        watch = make_watch(round_trip=False)
        with patch(
            "flightwatch.net.get_json", side_effect=empty_calendar_then("ryanair_one_way.json")
        ) as mocked:
            fares = self.provider.search(watch)
        self.assertEqual(mocked.call_count, 2)
        self.assertTrue(fares)

    def test_round_trip_list_fallback_stays_under_the_api_limit(self) -> None:
        watch = make_watch(round_trip=True, trip_days=(3, 5))
        with patch(
            "flightwatch.net.get_json", side_effect=empty_calendar_then("ryanair_round_trip.json")
        ) as mocked:
            self.provider.search(watch)
        params = mocked.call_args.kwargs["params"]
        self.assertEqual(params["limit"], 20)
        self.assertEqual(params["durationFrom"], 3)
        self.assertEqual(params["inboundDepartureDateFrom"], "2027-02-04")

    def test_calendar_covers_every_month_of_the_window(self) -> None:
        watch = make_watch(
            round_trip=False,
            date_from=date(2027, 1, 15),
            date_to=date(2027, 3, 10),
        )
        with patch(
            "flightwatch.net.get_json", side_effect=empty_calendar_then("ryanair_one_way.json")
        ) as mocked:
            self.provider.search(watch)
        months = [
            call.kwargs["params"]["outboundMonthOfDate"]
            for call in mocked.call_args_list
            if "outboundMonthOfDate" in call.kwargs["params"]
        ]
        # empty calendar → each month falls back to the list endpoint as well
        self.assertIn("2027-01-01", months)
        self.assertIn("2027-02-01", months)
        self.assertIn("2027-03-01", months)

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


class OpenJawTest(unittest.TestCase):
    def test_ryanair_pairs_outbound_with_the_cheapest_return_from_elsewhere(self) -> None:
        from flightwatch.providers.ryanair import _pair_open_jaw

        watch = make_watch(round_trip=True, trip_days=(3, 5), return_from="MXP")
        outs = [
            make_fare(departure=date(2027, 2, 1), price=Decimal("20.00")),
            make_fare(departure=date(2027, 2, 10), price=Decimal("25.00")),
        ]
        backs = [
            make_fare(
                origin="MXP",
                destination="MAD",
                departure=date(2027, 2, 4),
                price=Decimal("30.00"),
            ),
            make_fare(
                origin="MXP",
                destination="MAD",
                departure=date(2027, 2, 5),
                price=Decimal("18.00"),
            ),
            make_fare(
                origin="MXP",
                destination="MAD",
                departure=date(2027, 2, 13),
                price=Decimal("9.00"),
            ),
        ]
        paired = _pair_open_jaw(outs, backs, watch)
        self.assertEqual(len(paired), 2)
        self.assertEqual(paired[0].price, Decimal("38.00"))  # 20 + 18
        self.assertEqual(paired[0].return_date, date(2027, 2, 5))
        self.assertEqual(paired[0].return_origin, "MXP")
        self.assertTrue(paired[0].open_jaw)

    def test_open_jaw_is_only_offered_by_providers_that_can(self) -> None:
        self.assertTrue(RyanairProvider.supports_open_jaw)
        self.assertTrue(TravelpayoutsProvider.supports_open_jaw)


class TravelpayoutsTest(unittest.TestCase):
    def provider(self, **env: str) -> TravelpayoutsProvider:
        return TravelpayoutsProvider(env={"TRAVELPAYOUTS_TOKEN": "t", **env})

    def test_needs_a_token(self) -> None:
        with self.assertRaises(ProviderError) as ctx:
            TravelpayoutsProvider(env={}).search(make_watch())
        self.assertIn("TRAVELPAYOUTS_TOKEN", str(ctx.exception))

    def test_is_official_and_commercial_friendly(self) -> None:
        self.assertEqual(TravelpayoutsProvider.license, "official")
        self.assertTrue(TravelpayoutsProvider.commercial_ok)

    def test_round_trip_uses_grouped_prices_with_affiliate_links(self) -> None:
        watch = make_watch(round_trip=True, trip_days=(3, 5))
        payload = fixture("travelpayouts_grouped.json")
        with patch(
            "flightwatch.net.get_json", side_effect=routing(**{"grouped_prices": payload})
        ) as mocked:
            fares = self.provider().search(watch)
        urls = [call.args[0] for call in mocked.call_args_list]
        self.assertTrue(any("/aviasales/v3/grouped_prices" in url for url in urls), urls)
        self.assertEqual(mocked.call_args.kwargs["params"]["one_way"], "false")
        self.assertEqual(len(fares), len(payload["data"]))
        self.assertTrue(all(fare.return_date for fare in fares))
        self.assertEqual(fares[0].destination, "FCO")  # requested code, not the city code
        self.assertTrue(fares[0].booking_url.startswith("https://www.aviasales.com/search/"))
        self.assertTrue(fares[0].gate)

    def test_one_way_requests_one_way_prices_and_drops_pairs(self) -> None:
        watch = make_watch(round_trip=False)
        payload = fixture("travelpayouts_grouped_one_way.json")
        with patch(
            "flightwatch.net.get_json", side_effect=routing(**{"grouped_prices": payload})
        ) as mocked:
            fares = self.provider().search(watch)
        self.assertEqual(mocked.call_args.kwargs["params"]["one_way"], "true")
        self.assertEqual(len(fares), len(payload["data"]))
        self.assertTrue(all(fare.return_date is None for fare in fares))

    def test_one_way_watch_ignores_round_trip_rows(self) -> None:
        watch = make_watch(round_trip=False)
        payload = fixture("travelpayouts_grouped.json")  # every row has a return
        with patch("flightwatch.net.get_json", side_effect=routing(**{"grouped_prices": payload})):
            self.assertEqual(self.provider().search(watch), [])

    def test_marker_is_appended_to_affiliate_links(self) -> None:
        watch = make_watch(round_trip=True, trip_days=(3, 5))
        payload = fixture("travelpayouts_grouped.json")
        with patch("flightwatch.net.get_json", side_effect=routing(**{"grouped_prices": payload})):
            fares = self.provider(TRAVELPAYOUTS_MARKER="12345").search(watch)
        self.assertIn("marker=12345", fares[0].booking_url)

    def test_marker_and_subid_build_the_attribution_parameter(self) -> None:
        watch = make_watch(round_trip=True, trip_days=(3, 5))
        payload = fixture("travelpayouts_grouped.json")
        with patch("flightwatch.net.get_json", side_effect=routing(**{"grouped_prices": payload})):
            fares = self.provider(
                TRAVELPAYOUTS_MARKER="123456", TRAVELPAYOUTS_SUBID="TG Alert Bot!"
            ).search(watch)
        self.assertIn("marker=123456.tgalertbot", fares[0].booking_url)

    def test_no_marker_means_no_marker_parameter(self) -> None:
        watch = make_watch(round_trip=True, trip_days=(3, 5))
        payload = fixture("travelpayouts_grouped.json")
        with patch("flightwatch.net.get_json", side_effect=routing(**{"grouped_prices": payload})):
            fares = self.provider().search(watch)
        self.assertNotIn("marker=", fares[0].booking_url)

    def test_empty_grouped_falls_back_to_the_month_matrix(self) -> None:
        watch = make_watch(round_trip=False)
        matrix = fixture("travelpayouts_month_matrix.json")
        responses = routing(
            **{"grouped_prices": {"success": True, "data": {}}, "month-matrix": matrix}
        )
        with patch("flightwatch.net.get_json", side_effect=responses):
            fares = self.provider().search(watch)
        self.assertEqual(len(fares), len(matrix["data"]))
        # no affiliate link in this endpoint → Google Flights deep link instead
        self.assertIn("google.com/travel/flights", fares[0].booking_url)

    def test_empty_matrix_falls_back_to_the_cheap_endpoint(self) -> None:
        watch = make_watch(round_trip=True, trip_days=(3, 5))
        cheap = fixture("travelpayouts_cheap.json")
        responses = routing(
            **{
                "grouped_prices": {"success": True, "data": {}},
                "month-matrix": {"success": True, "data": []},
                "prices/cheap": cheap,
            }
        )
        with patch("flightwatch.net.get_json", side_effect=responses) as mocked:
            fares = self.provider().search(watch)
        self.assertEqual(mocked.call_count, 4)  # grouped, month-matrix, cheap, prices_for_dates
        self.assertTrue(fares)

    def test_anywhere_uses_city_directions(self) -> None:
        watch = make_watch(
            destinations=(),
            round_trip=True,
            trip_days=(3, 5),
            date_from=date(2026, 11, 1),
            date_to=date(2027, 3, 31),
        )
        payload = fixture("travelpayouts_city_directions.json")
        with patch("flightwatch.net.get_json", return_value=payload) as mocked:
            fares = self.provider().search(watch)
        self.assertIn("/v1/city-directions", mocked.call_args.args[0])
        self.assertTrue(fares)
        self.assertEqual([fare.price for fare in fares], sorted(fare.price for fare in fares))
        self.assertTrue(all(fare.destination != "MAD" for fare in fares))

    def test_one_way_watch_ignores_round_trip_city_directions(self) -> None:
        watch = make_watch(
            destinations=(),
            round_trip=False,
            date_from=date(2026, 11, 1),
            date_to=date(2027, 3, 31),
        )
        payload = fixture("travelpayouts_city_directions.json")
        with patch("flightwatch.net.get_json", return_value=payload):
            self.assertEqual(self.provider().search(watch), [])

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


class RecordedFixtureTest(unittest.TestCase):
    """Recorded provider answers: a change on their side breaks CI, not the bot."""

    FIXTURES = Path(__file__).parent / "fixtures"

    def test_ryanair_round_trip_calendar(self) -> None:
        import json
        from datetime import date
        from unittest.mock import patch

        from flightwatch.providers.ryanair import RyanairProvider

        payload = json.loads((self.FIXTURES / "ryanair_rt_list_recorded.json").read_text())
        pair = payload["fares"][0]
        out_day = date.fromisoformat(pair["outbound"]["departureDate"][:10])
        back_day = date.fromisoformat(pair["inbound"]["departureDate"][:10])
        nights = (back_day - out_day).days
        watch = make_watch(
            origins=("AGP",),
            destinations=("BUD",),
            round_trip=True,
            trip_days=(nights, nights),
            date_from=out_day,
            date_to=out_day,
            max_price=None,
        )
        with patch.object(flightwatch_net, "get_json", return_value=payload):
            fares = RyanairProvider(env={}).search(watch)
        self.assertTrue(fares)
        self.assertEqual(fares[0].return_date, back_day)
        self.assertEqual(fares[0].trip_days, nights)
        self.assertEqual(fares[0].currency, "EUR")

    def test_travelpayouts_grouped_prices(self) -> None:
        import json
        from datetime import date
        from unittest.mock import patch

        from flightwatch.providers.travelpayouts import TravelpayoutsProvider

        payload = json.loads((self.FIXTURES / "travelpayouts_grouped_recorded.json").read_text())
        watch = make_watch(
            origins=("MAD",),
            destinations=("FCO",),
            date_from=date(2027, 1, 1),
            date_to=date(2027, 1, 31),
            max_price=None,
        )
        provider = TravelpayoutsProvider(
            env={"TRAVELPAYOUTS_TOKEN": "t", "TRAVELPAYOUTS_MARKER": "999"}
        )
        with patch.object(flightwatch_net, "get_json", return_value=payload):
            fares = provider.search(watch)
        self.assertTrue(fares)
        for fare in fares:
            self.assertEqual(fare.provider, "travelpayouts")
            if fare.booking_url:
                self.assertIn("marker=999", fare.booking_url)


MAX_PROBES = 2


class GoogleFlightsTest(unittest.TestCase):
    FIXTURES = Path(__file__).parent / "fixtures"

    def provider(self):
        from flightwatch.providers.googleflights import GoogleFlightsProvider

        return GoogleFlightsProvider(env={"RAPIDAPI_KEY": "test"})

    def test_a_month_of_dates_becomes_one_fare_per_day(self) -> None:
        import json
        from datetime import date
        from unittest.mock import patch

        payload = json.loads((self.FIXTURES / "googleflights_dates.json").read_text())
        watch = make_watch(
            origins=("MAD",),
            destinations=("FCO",),
            date_from=date(2027, 3, 1),
            date_to=date(2027, 3, 31),
            max_price=None,
        )
        with patch.object(flightwatch_net, "post_json", return_value=payload) as mocked:
            fares = self.provider().search(watch)
        self.assertEqual(mocked.call_count, 1)  # un mes entero en una petición
        self.assertTrue(fares)
        self.assertTrue(all(fare.departure.month == 3 for fare in fares))
        self.assertEqual(fares[0].provider, "googleflights")
        self.assertEqual(fares[0].currency, "EUR")

    def test_round_trips_probe_the_cheapest_dates_only(self) -> None:
        import json
        from datetime import date
        from unittest.mock import patch

        dates = json.loads((self.FIXTURES / "googleflights_dates.json").read_text())
        offers = json.loads((self.FIXTURES / "googleflights_roundtrip.json").read_text())
        watch = make_watch(
            origins=("MAD",),
            destinations=("FCO",),
            date_from=date(2027, 3, 1),
            date_to=date(2027, 3, 31),
            round_trip=True,
            trip_days=(3, 5),
            max_price=None,
        )

        def fake_post(url, payload, **_kwargs):
            return dates if "cheapest_dates" in url else offers

        with patch.object(flightwatch_net, "post_json", side_effect=fake_post) as mocked:
            fares = self.provider().search(watch)
        self.assertEqual(mocked.call_count, 1 + MAX_PROBES)
        self.assertTrue(fares)
        self.assertTrue(all(fare.return_date for fare in fares))
        self.assertEqual(min(fare.price for fare in fares), Decimal("76.00"))

    def test_without_a_key_it_refuses_to_start(self) -> None:
        from flightwatch.providers.base import ProviderError
        from flightwatch.providers.googleflights import GoogleFlightsProvider

        with self.assertRaises(ProviderError):
            GoogleFlightsProvider(env={})

    def test_it_is_marked_personal_use_only(self) -> None:
        from flightwatch.providers.googleflights import GoogleFlightsProvider

        self.assertFalse(GoogleFlightsProvider.commercial_ok)
        self.assertEqual(GoogleFlightsProvider.cache_ttl, 86400.0)
