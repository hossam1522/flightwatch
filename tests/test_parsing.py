from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from flightwatch.bot import parsing


class MonthTest(unittest.TestCase):
    today = date(2026, 11, 16)

    def test_accepted_shapes(self) -> None:
        self.assertEqual(parsing.parse_month("2027-03", self.today), "2027-03")
        self.assertEqual(parsing.parse_month("03/2027", self.today), "2027-03")
        self.assertEqual(parsing.parse_month("marzo", self.today), "2027-03")
        self.assertEqual(parsing.parse_month("marzo 2027", self.today), "2027-03")
        self.assertEqual(parsing.parse_month("mar", self.today), "2027-03")
        self.assertEqual(parsing.parse_month("próximo mes", self.today), "2026-12")
        self.assertEqual(parsing.parse_month("este mes", self.today), "2026-11")

    def test_a_month_that_already_passed_moves_to_next_year(self) -> None:
        self.assertEqual(parsing.parse_month("marzo", date(2027, 6, 1)), "2028-03")

    def test_nonsense_is_rejected(self) -> None:
        for value in ("", "cuando sea", "2027-13", "13/2027", "marzo 1999"):
            with self.subTest(value=value):
                self.assertIsNone(parsing.parse_month(value, self.today))


class PriceTest(unittest.TestCase):
    def test_numbers_and_words(self) -> None:
        self.assertEqual(parsing.parse_price("45"), (Decimal("45.00"), None))
        self.assertEqual(parsing.parse_price("45,50 €"), (Decimal("45.50"), None))
        self.assertEqual(parsing.parse_price("sin límite"), (None, None))
        self.assertEqual(parsing.parse_price("no importa"), (None, None))

    def test_errors_are_explained(self) -> None:
        value, error = parsing.parse_price("abc", lang="es")
        self.assertIsNone(value)
        self.assertIn("número", error or "")
        value, error = parsing.parse_price("-3", lang="es")
        self.assertIn("mayor que cero", error or "")
        value, error = parsing.parse_price("99999", lang="es")
        self.assertIn("altísimo", error or "")


class FormatTest(unittest.TestCase):
    def test_money_and_months(self) -> None:
        self.assertEqual(parsing.fmt_price(Decimal("45.00")), "45 €")
        self.assertEqual(parsing.fmt_price(Decimal("44.98")), "44,98 €")
        self.assertEqual(parsing.month_label("2027-03", lang="es"), "mar 2027")


class WindowTest(unittest.TestCase):
    def test_shortcuts(self) -> None:
        self.assertEqual(
            parsing._window_bounds("2026-12", "last"),
            (date(2026, 12, 25), date(2026, 12, 31)),
        )
        self.assertEqual(
            parsing._window_bounds("2026-12", "first"),
            (date(2026, 12, 1), date(2026, 12, 7)),
        )
        self.assertEqual(
            parsing._window_shortcut("última semana de diciembre", "2026-12")[0], date(2026, 12, 25)
        )
        self.assertEqual(
            parsing._window_shortcut("primera semana", "2026-12")[1], date(2026, 12, 7)
        )
        self.assertIsNone(parsing._window_shortcut("en cualquier momento", "2026-12"))
        self.assertEqual(parsing._strip_window_words("última semana de diciembre"), "diciembre")

    def test_ranges(self) -> None:
        self.assertEqual(
            parsing.parse_date_range("23-30", "2026-12"),
            (date(2026, 12, 23), date(2026, 12, 30)),
        )
        self.assertEqual(
            parsing.parse_date_range("del 23 al 30", "2026-12"),
            (date(2026, 12, 23), date(2026, 12, 30)),
        )
        self.assertEqual(
            parsing.parse_date_range("23/12 a 2/1", "2026-12"),
            (date(2026, 12, 23), date(2027, 1, 2)),
        )
        self.assertEqual(
            parsing.parse_date_range("28 dic - 3 ene", "2026-12"),
            (date(2026, 12, 28), date(2027, 1, 3)),
        )
        self.assertIsNone(parsing.parse_date_range("cuando pueda", "2026-12"))
        self.assertIsNone(parsing.parse_date_range("30-2", "2026-12"))


if __name__ == "__main__":
    unittest.main()
