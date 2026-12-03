from __future__ import annotations

import unittest

from flightwatch.weekdays import format_weekdays, parse_weekdays


class ParseTest(unittest.TestCase):
    def test_names_ranges_and_aliases(self) -> None:
        self.assertEqual(parse_weekdays("lun"), (0,))
        self.assertEqual(parse_weekdays("lunes a jueves"), (0, 1, 2, 3))
        self.assertEqual(parse_weekdays("lun-jue"), (0, 1, 2, 3))
        self.assertEqual(parse_weekdays(["vie", 1]), (1, 4))
        self.assertEqual(parse_weekdays("finde"), (5, 6))
        self.assertEqual(parse_weekdays("fin de semana"), (5, 6))
        self.assertEqual(parse_weekdays("laborables"), (0, 1, 2, 3, 4))
        self.assertEqual(parse_weekdays("0-3"), (0, 1, 2, 3))
        self.assertEqual(parse_weekdays("vie-lun"), (0, 4, 5, 6))
        self.assertEqual(parse_weekdays("cualquier día"), None)
        self.assertEqual(parse_weekdays(""), None)
        self.assertEqual(parse_weekdays(None), None)
        self.assertEqual(parse_weekdays([9]), None)

    def test_bad_input_is_rejected(self) -> None:
        for value in ("lunesada", "lun-", "-jue", "lun-xyz", "999"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_weekdays(value)


class FormatTest(unittest.TestCase):
    def test_labels(self) -> None:
        self.assertEqual(format_weekdays(None, lang="es"), "")
        self.assertEqual(format_weekdays((0, 1, 2, 3), lang="es"), "lun-jue")
        self.assertEqual(format_weekdays((0, 1, 2, 3, 4), lang="es"), "lun-vie")
        self.assertEqual(format_weekdays((5, 6), lang="es"), "fin de semana")
        self.assertEqual(format_weekdays((0, 1, 2, 3, 4, 5, 6), lang="es"), "cualquier día")
        self.assertEqual(format_weekdays((0, 3), lang="es"), "lun, jue")
        self.assertEqual(format_weekdays((2,), lang="es"), "mié-mié")


if __name__ == "__main__":
    unittest.main()
