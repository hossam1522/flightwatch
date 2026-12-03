from __future__ import annotations

import tomllib
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from flightwatch.config import ANYWHERE_ALIASES, ConfigError, load_config, parse_config
from flightwatch.models import Watch
from tests.helpers import make_fare

EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.toml"

MINIMAL = """
[[watch]]
name = "test"
from = "MAD"
to = "FCO"
date_from = 2027-02-01
date_to = 2027-02-28
"""


def parse(text: str, path: str = "config.toml"):
    return parse_config(tomllib.loads(text), path=Path(path))


class ParseTest(unittest.TestCase):
    def test_minimal_watch_gets_defaults(self) -> None:
        config = parse(MINIMAL)
        watch = config.watches[0]
        self.assertEqual(watch.currency, "EUR")
        self.assertEqual(watch.providers, ("ryanair",))
        self.assertIsNone(watch.max_price)
        self.assertFalse(watch.round_trip)

    def test_defaults_are_inherited_and_overridable(self) -> None:
        text = """
[defaults]
currency = "GBP"
providers = ["ryanair", "amadeus"]
max_price = 80
cooldown_hours = 6

[[watch]]
name = "a"
from = "MAD"
date_from = 2027-02-01
date_to = 2027-02-28

[[watch]]
name = "b"
from = ["BCN", "AGP"]
to = ["STN"]
date_from = 2027-02-01
date_to = 2027-02-28
currency = "EUR"
max_price = 20
"""
        config = parse(text)
        first, second = config.watches
        self.assertEqual(first.currency, "GBP")
        self.assertEqual(first.providers, ("ryanair", "amadeus"))
        self.assertEqual(first.max_price, Decimal("80.00"))
        self.assertEqual(first.cooldown_hours, 6)
        self.assertEqual(second.currency, "EUR")
        self.assertEqual(second.max_price, Decimal("20.00"))
        self.assertEqual(second.origins, ("BCN", "AGP"))

    def test_anywhere_spellings(self) -> None:
        for spelling in ('"ANY"', '"anywhere"', '"*"', '""'):
            text = MINIMAL.replace('to = "FCO"', f"to = {spelling}")
            self.assertEqual(parse(text).watches[0].destinations, (), spelling)
        text = MINIMAL.replace('to = "FCO"\n', "")
        self.assertEqual(parse(text).watches[0].destinations, ())
        self.assertIn("ANY", ANYWHERE_ALIASES)

    def test_iso_date_strings_are_accepted(self) -> None:
        text = MINIMAL.replace("date_from = 2027-02-01", 'date_from = "2027-02-01"')
        self.assertEqual(parse(text).watches[0].date_from, date(2027, 2, 1))

    def test_trip_days_forms(self) -> None:
        base = MINIMAL.replace("date_to = 2027-02-28", "date_to = 2027-02-28\nround_trip = true")
        self.assertEqual(parse(base + "trip_days = 4\n").watches[0].trip_days, (4, 4))
        self.assertEqual(parse(base + "trip_days = [3, 5]\n").watches[0].trip_days, (3, 5))

    def test_unknown_key_suggests_the_right_one(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            parse(MINIMAL + "maxprice = 40\n")
        message = str(ctx.exception)
        self.assertIn("maxprice", message)
        self.assertIn("max_price", message)

    def test_round_trip_requires_trip_days(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            parse(MINIMAL + "round_trip = true\n")
        self.assertIn("trip_days", str(ctx.exception))

    def test_rejects_bad_iata(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            parse(MINIMAL.replace('from = "MAD"', 'from = "MADRID"'))
        self.assertIn("IATA", str(ctx.exception))

    def test_rejects_missing_from(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            parse(MINIMAL.replace('from = "MAD"\n', ""))
        self.assertIn("`from` is required", str(ctx.exception))

    def test_rejects_reversed_window(self) -> None:
        with self.assertRaises(ConfigError):
            parse(MINIMAL.replace("date_from = 2027-02-01", "date_from = 2027-03-01"))

    def test_rejects_duplicate_names(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            parse(MINIMAL + MINIMAL)
        self.assertIn("duplicate", str(ctx.exception))

    def test_rejects_table_instead_of_array_of_tables(self) -> None:
        text = "[watch]\nname = 'x'\n"
        with self.assertRaises(ConfigError) as ctx:
            parse(text)
        self.assertIn("[[watch]]", str(ctx.exception))

    def test_state_path_is_relative_to_the_config_file(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "conf" / "config.toml"
            config = parse(MINIMAL, path=str(path))
            self.assertEqual(
                config.state_path, path.resolve().parent / ".state/flightwatch.sqlite3"
            )

    def test_unknown_top_level_key(self) -> None:
        with self.assertRaises(ConfigError):
            parse("[watches]\nx = 1\n" + MINIMAL)


class ExampleFileTest(unittest.TestCase):
    def test_example_config_is_valid(self) -> None:
        config = load_config(EXAMPLE)
        self.assertEqual(len(config.watches), 3)
        self.assertTrue(config.watches[0].round_trip)
        self.assertTrue(config.watches[1].anywhere)

    def test_missing_file_is_a_clear_error(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            load_config("/nonexistent/config.toml")
        self.assertIn("config.example.toml", str(ctx.exception))


class WeekdayTest(unittest.TestCase):
    def test_weekdays_are_parsed_and_enforced(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(
                """
                [[watch]]
                name = "Fin de semana"
                from = "MAD"
                to = "BUD"
                date_from = 2027-03-01
                date_to = 2027-03-31
                depart_weekdays = "lun-jue"
                """
            )
            watch = load_config(path).watches[0]
        self.assertEqual(watch.depart_weekdays, (0, 1, 2, 3))
        self.assertIn("sale lun-jue", watch.route_label(lang="es"))
        monday = make_fare(departure=date(2027, 3, 1), destination="BUD")
        friday = make_fare(departure=date(2027, 3, 5), destination="BUD")
        self.assertTrue(watch.allows(monday))
        self.assertFalse(watch.allows(friday))


class MultiCityTest(unittest.TestCase):
    def load(self, body: str):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(body)
            return load_config(path).watches[0]

    def test_a_route_becomes_a_chain(self) -> None:
        watch = self.load(
            """
            [[watch]]
            name = "Roma y Venecia"
            route = ["MAD", "FCO", "VCE", "MAD"]
            date_from = 2027-03-01
            date_to = 2027-03-20
            leg_stay_days = 3
            """
        )
        self.assertEqual(watch.legs, ("MAD", "FCO", "VCE", "MAD"))
        self.assertEqual(watch.origins, ("MAD",))
        self.assertEqual(watch.destinations, ())
        self.assertEqual(watch.leg_stay_days, 3)
        self.assertEqual(watch.route_label(), "MAD → FCO → VCE → MAD")

    def test_route_needs_two_legs_and_distinct_stops(self) -> None:
        base = """
        [[watch]]
        name = "x"
        route = {route}
        date_from = 2027-03-01
        date_to = 2027-03-20
        """
        with self.assertRaises(ConfigError):
            self.load(base.format(route='["MAD", "FCO"]'))
        with self.assertRaises(ConfigError):
            self.load(base.format(route='["MAD", "MAD", "FCO"]'))

    def test_route_and_from_are_exclusive(self) -> None:
        with self.assertRaises(ConfigError):
            self.load(
                """
                [[watch]]
                name = "x"
                from = "MAD"
                route = ["MAD", "FCO", "VCE", "MAD"]
                date_from = 2027-03-01
                date_to = 2027-03-20
                """
            )


class CountryScopeTest(unittest.TestCase):
    def write(self, body: str) -> Watch:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(body)
            return load_config(path).watches[0]

    def test_country_destination_filters_instead_of_listing(self) -> None:
        watch = self.write(
            """
            [[watch]]
            name = "Italia"
            from = "MAD"
            to = "IT"
            date_from = 2027-03-01
            date_to = 2027-03-31
            """
        )
        self.assertEqual(watch.destinations, ())
        self.assertEqual(watch.destination_country, "IT")
        self.assertIn("Italia", watch.route_label(lang="es"))
        self.assertTrue(watch.allows(make_fare(destination="FCO", departure=date(2027, 3, 10))))
        self.assertFalse(watch.allows(make_fare(destination="LIS", departure=date(2027, 3, 10))))

    def test_country_origin_expands_to_its_main_airports(self) -> None:
        watch = self.write(
            """
            [[watch]]
            name = "Desde España"
            from = "ES"
            to = "FCO"
            date_from = 2027-03-01
            date_to = 2027-03-31
            """
        )
        self.assertEqual(watch.origins[0], "MAD")
        self.assertIn("BCN", watch.origins)
        self.assertLessEqual(len(watch.origins), 6)


if __name__ == "__main__":
    unittest.main()
