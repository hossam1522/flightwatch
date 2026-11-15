from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from flightwatch.models import Fare, fmt_date, fmt_money
from tests.helpers import make_fare, make_watch


class MoneyTest(unittest.TestCase):
    def test_known_symbols(self) -> None:
        self.assertEqual(fmt_money(Decimal("43.9"), "EUR"), "€43.90")
        self.assertEqual(fmt_money(Decimal("1234.5"), "GBP"), "£1,234.50")

    def test_unknown_currency_falls_back_to_code(self) -> None:
        self.assertEqual(fmt_money(Decimal("12.3"), "sek"), "12.30 SEK")

    def test_date_is_human(self) -> None:
        self.assertEqual(fmt_date(date(2027, 2, 9)), "Tue 9 Feb 2027")


class FareTest(unittest.TestCase):
    def test_one_way_has_no_trip_length(self) -> None:
        self.assertIsNone(make_fare().trip_days)

    def test_trip_length_counts_nights(self) -> None:
        fare = make_fare(return_date=date(2027, 2, 13))
        self.assertEqual(fare.trip_days, 4)

    def test_identity_ignores_price_but_not_dates(self) -> None:
        cheap = make_fare(price=Decimal("10.00"))
        dear = make_fare(price=Decimal("99.00"))
        other_day = make_fare(price=Decimal("10.00"), departure=date(2027, 2, 10))
        self.assertEqual(cheap.identity(), dear.identity())
        self.assertNotEqual(cheap.identity(), other_day.identity())

    def test_identity_distinguishes_providers(self) -> None:
        self.assertNotEqual(make_fare().identity(), make_fare(provider="other").identity())


class WatchTest(unittest.TestCase):
    def test_accepts_fare_inside_every_constraint(self) -> None:
        self.assertTrue(make_watch().allows(make_fare()))

    def test_rejects_price_over_budget(self) -> None:
        self.assertFalse(make_watch().allows(make_fare(price=Decimal("45.01"))))

    def test_rejects_departure_outside_window(self) -> None:
        self.assertFalse(make_watch().allows(make_fare(departure=date(2027, 3, 1))))

    def test_rejects_other_destination(self) -> None:
        self.assertFalse(make_watch().allows(make_fare(destination="CIA")))

    def test_anywhere_accepts_any_destination(self) -> None:
        self.assertTrue(make_watch(destinations=()).allows(make_fare(destination="OPO")))

    def test_round_trip_needs_a_return_leg(self) -> None:
        watch = make_watch(round_trip=True, trip_days=(3, 5))
        self.assertFalse(watch.allows(make_fare()))
        self.assertTrue(watch.allows(make_fare(return_date=date(2027, 2, 13))))

    def test_trip_length_bounds(self) -> None:
        watch = make_watch(trip_days=(3, 5))
        self.assertFalse(watch.allows(make_fare(return_date=date(2027, 2, 11))))
        self.assertTrue(watch.allows(make_fare(return_date=date(2027, 2, 13))))

    def test_currency_must_match(self) -> None:
        fare = Fare(
            provider="fake",
            origin="MAD",
            destination="FCO",
            departure=date(2027, 2, 9),
            price=Decimal("40"),
            currency="USD",
        )
        self.assertFalse(make_watch().allows(fare))

    def test_no_budget_means_any_price(self) -> None:
        self.assertTrue(make_watch(max_price=None).allows(make_fare(price=Decimal("999"))))


if __name__ == "__main__":
    unittest.main()
