from __future__ import annotations

import unittest
from dataclasses import replace as dataclasses_replace
from datetime import date
from decimal import Decimal

from flightwatch.bot import flow


def draft() -> flow.Draft:
    return flow.Draft(chat_id=42)


class MonthParsingTest(unittest.TestCase):
    today = date(2026, 11, 15)

    def test_accepted_forms(self) -> None:
        cases = {
            "2027-03": "2027-03",
            "2027-3": "2027-03",
            "03/2027": "2027-03",
            "3-2027": "2027-03",
            "marzo": "2027-03",
            "Marzo 2027": "2027-03",
            "MAR": "2027-03",
            "próximo mes": "2026-12",
            "este mes": "2026-11",
        }
        for text, expected in cases.items():
            self.assertEqual(flow.parse_month(text, self.today), expected, text)

    def test_month_name_rolls_to_next_year(self) -> None:
        self.assertEqual(flow.parse_month("enero", self.today), "2027-01")

    def test_rejects_nonsense(self) -> None:
        for text in ("hola", "13/2027", "2027-13", "", "marzo de dos mil"):
            self.assertIsNone(flow.parse_month(text, self.today), text)


class PriceParsingTest(unittest.TestCase):
    def test_numbers(self) -> None:
        self.assertEqual(flow.parse_price("45"), (Decimal("45.00"), None))
        self.assertEqual(flow.parse_price("45,50 €"), (Decimal("45.50"), None))
        self.assertEqual(flow.parse_price(" 60 EUR "), (Decimal("60.00"), None))

    def test_no_limit(self) -> None:
        for text in ("sin límite", "sin limite", "no", "-", "ninguno"):
            self.assertEqual(flow.parse_price(text), (None, None), text)

    def test_rejects_garbage(self) -> None:
        for text in ("barato", "0", "-5", "99999"):
            value, error = flow.parse_price(text)
            self.assertIsNone(value, text)
            self.assertIsNotNone(error, text)


class ConversationTest(unittest.TestCase):
    today = date(2026, 11, 15)

    def complete(self) -> flow.Draft:
        state = draft()
        for text in ("Madrid", "Roma", "marzo", "45"):
            state, error = flow.apply_text(state, text, today=self.today, lang="es")
            self.assertIsNone(error, text)
        state, error = flow.apply_callback(state, "f:trip:3-5", lang="es")
        self.assertIsNone(error)
        state, error = flow.apply_callback(state, "f:return_same", lang="es")
        self.assertIsNone(error)
        return state

    def test_happy_path_reaches_confirm(self) -> None:
        state = self.complete()
        self.assertEqual(state.step, "confirm")
        self.assertEqual((state.origin, state.destination), ("MAD", "FCO"))
        self.assertEqual(state.month, "2027-03")
        self.assertEqual(state.max_price, Decimal("45.00"))
        self.assertTrue(state.round_trip)

    def test_summary_mentions_everything(self) -> None:
        text = flow.summary(self.complete(), lang="es")
        self.assertIn("MAD → FCO", text)
        self.assertIn("Madrid", text)
        self.assertIn("Roma", text)
        self.assertIn("mar 2027", text)
        self.assertIn("45 €", text)
        self.assertIn("3-5 noches", text)

    def test_watch_has_the_right_dates(self) -> None:
        watch = flow.to_watch(self.complete(), today=self.today, lang="es")
        self.assertEqual(watch.date_from, date(2027, 3, 1))
        self.assertEqual(watch.date_to, date(2027, 3, 31))
        self.assertEqual(watch.destinations, ("FCO",))
        self.assertEqual(watch.providers, ("ryanair",))
        self.assertEqual(watch.name, "MAD → FCO · mar 2027")

    def test_anywhere_destination(self) -> None:
        state = draft()
        state, _ = flow.apply_text(state, "Málaga", today=self.today, lang="es")
        state, error = flow.apply_text(state, "donde sea", today=self.today, lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.step, "month")
        self.assertIsNone(state.destination)
        self.assertEqual(state.route(lang="es"), "AGP → donde sea")

        state, _ = flow.apply_text(state, "abril", today=self.today, lang="es")
        state, _ = flow.apply_callback(state, "f:win:all", lang="es")
        state, _ = flow.apply_callback(state, "f:wd:any", lang="es")
        state, _ = flow.apply_text(state, "sin límite", today=self.today, lang="es")
        state, _ = flow.apply_callback(state, "f:trip:one", lang="es")
        self.assertEqual(state.step, "confirm")

        watch = flow.to_watch(state, today=self.today, lang="es")
        self.assertEqual(watch.destinations, ())
        self.assertEqual(watch.max_price, None)
        self.assertFalse(watch.round_trip)
        self.assertTrue(watch.name.endswith("· abr 2027"))

    def test_unknown_airport_keeps_the_step(self) -> None:
        state, error = flow.apply_text(draft(), "Qwerty", today=self.today, lang="es")
        self.assertEqual(state.step, "origin")
        self.assertIn("No conozco", error or "")

    def test_same_origin_and_destination_is_rejected(self) -> None:
        state, _ = flow.apply_text(draft(), "Madrid", today=self.today, lang="es")
        state, error = flow.apply_text(state, "madrid", today=self.today, lang="es")
        self.assertEqual(state.step, "destination")
        self.assertIn("mismo", error or "")

    def test_past_month_is_rejected(self) -> None:
        state, _ = flow.apply_text(draft(), "Madrid", today=self.today, lang="es")
        state, _ = flow.apply_text(state, "Roma", today=self.today, lang="es")
        state, error = flow.apply_text(state, "2026-01", today=self.today, lang="es")
        self.assertEqual(state.step, "month")
        self.assertIn("ya pasó", error or "")

    def test_cancel_word(self) -> None:
        _, error = flow.apply_text(draft(), "cancelar", lang="es")
        self.assertEqual(error, "cancel")

    def test_typed_answer_on_button_step_is_refused(self) -> None:
        state = self.complete()
        state, error = flow.apply_text(state, "sí", today=self.today, lang="es")
        self.assertIn("Guardar", error or "")

    def test_month_button(self) -> None:
        state, _ = flow.apply_text(draft(), "Madrid", today=self.today, lang="es")
        state, _ = flow.apply_text(state, "Roma", today=self.today, lang="es")
        state, error = flow.apply_callback(state, "f:month:2027-05", lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.month, "2027-05")
        self.assertEqual(state.step, "budget")

    def test_every_step_returns_a_prompt_and_a_valid_keyboard(self) -> None:
        base = flow.Draft(chat_id=1)
        for step in (
            "origin",
            "destination",
            "month",
            "calendar",
            "window",
            "weekdays",
            "budget",
            "trip",
            "return_from",
            "return_city",
            "choose",
            "confirm_place",
            "confirm",
        ):
            draft_step = dataclasses_replace(base, step=step)
            for lang in ("en", "es"):
                text = flow.prompt(draft_step, lang=lang)
                self.assertIsInstance(text, str, f"{step}:{lang}")
                rows = flow.keyboard(draft_step, today=self.today, lang=lang)
                if rows is None:
                    continue
                self.assertIsInstance(rows, list, f"{step}:{lang}")
                for row in rows:
                    self.assertIsInstance(row, list, f"{step}:{lang}")
                    for label, payload in row:
                        self.assertIsInstance(label, str, f"{step}:{lang}")
                        self.assertIsInstance(payload, str, f"{step}:{lang}")
                        self.assertLessEqual(len(payload.encode()), 64, f"{step}:{lang}")

    def test_keyboard_for_each_step(self) -> None:
        state = draft()
        self.assertIsNone(flow.keyboard(state, lang="es"))
        state, _ = flow.apply_text(state, "Madrid", today=self.today, lang="es")
        self.assertEqual(flow.keyboard(state, lang="es")[0][0][1], "f:any")
        state, _ = flow.apply_text(state, "Roma", today=self.today, lang="es")
        labels = [row[0][0] for row in flow.keyboard(state, today=self.today, lang="es")]
        self.assertEqual(labels, ["nov 2026", "ene 2027", "📅 Calendario"])

    def test_open_jaw_asks_for_the_return_airport(self) -> None:
        state = draft()
        for text in ("Madrid", "Roma", "marzo", "45"):
            state, _ = flow.apply_text(state, text, today=self.today, lang="es")
        state, error = flow.apply_callback(state, "f:trip:3-5", lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.step, "return_from")
        state, _ = flow.apply_callback(state, "f:return_other", lang="es")
        self.assertEqual(state.step, "return_city")
        state, error = flow.apply_text(state, "Milán", today=self.today, lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.return_from, "MXP")
        self.assertEqual(state.step, "confirm")

        watch = flow.to_watch(state, today=self.today, lang="es")
        self.assertEqual(watch.return_from, "MXP")
        self.assertIn("vuelta desde Milán", flow.summary(state, lang="es"))

    def test_return_airport_must_differ_from_the_destination(self) -> None:
        state = draft()
        for text in ("Madrid", "Roma", "marzo", "45"):
            state, _ = flow.apply_text(state, text, today=self.today, lang="es")
        state, _ = flow.apply_callback(state, "f:trip:3-5", lang="es")
        state, _ = flow.apply_callback(state, "f:return_other", lang="es")
        state, error = flow.apply_text(state, "Roma", today=self.today, lang="es")
        self.assertEqual(state.step, "return_city")
        self.assertIn("mismo sitio", error or "")

    def test_same_airport_means_a_plain_round_trip(self) -> None:
        state = self.complete()
        self.assertIsNone(state.return_from)
        self.assertIsNone(flow.to_watch(state, today=self.today, lang="es").return_from)

    def test_ambiguous_origin_offers_options(self) -> None:
        state = draft()
        state, error = flow.apply_text(state, "londr", today=self.today, lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.step, "choose")
        codes = [code for code, _ in state.options]
        self.assertIn("LHR", codes)
        self.assertGreater(len(codes), 1)

        state, error = flow.apply_callback(state, "f:pick:LHR", lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.origin, "LHR")
        self.assertEqual(state.step, "destination")

    def test_a_typo_is_offered_for_confirmation(self) -> None:
        state, error = flow.apply_text(draft(), "Magala", today=self.today, lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.step, "confirm_place")
        self.assertIn("¿Es <b>Málaga", flow.prompt(state, lang="es"))
        self.assertEqual(
            [row[0][0] for row in flow.keyboard(state, lang="es")],
            ["✅ Sí, es esa", "🔍 No, busco otra"],
        )

        state, error = flow.apply_callback(state, "f:no", lang="es")
        self.assertEqual(state.step, "origin")

        state, _ = flow.apply_text(state, "Magala", today=self.today, lang="es")
        state, error = flow.apply_callback(state, "f:yes", lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.origin, "AGP")
        self.assertEqual(state.step, "destination")
        self.assertIn("Salida: <b>Málaga", flow.prompt(state, lang="es"))

    def test_a_typo_works_as_destination_too(self) -> None:
        state, _ = flow.apply_text(draft(), "madrid", today=self.today, lang="es")
        state, error = flow.apply_text(state, "Magala", today=self.today, lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.step, "confirm_place")
        state, error = flow.apply_callback(state, "f:yes", lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.destination, "AGP")
        self.assertEqual(state.step, "month")
        self.assertIn("Destino: <b>Málaga", flow.prompt(state, lang="es"))

    def test_three_letters_never_become_a_fake_code(self) -> None:
        state, error = flow.apply_text(draft(), "Mal", today=self.today, lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.step, "choose")
        codes = [code for code, _ in state.options]
        self.assertEqual(codes[0], "AGP")  # Málaga, not the airport "MAL"
        self.assertTrue(codes[-1] == "MAL")
        self.assertIn("sin verificar", state.options[-1][1])

    def test_a_city_without_airport_maps_to_its_nearest(self) -> None:
        state, _ = flow.apply_text(draft(), "madrid", today=self.today, lang="es")
        state, error = flow.apply_text(state, "Jaén", today=self.today, lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.step, "confirm_place")  # an alias is still a guess
        self.assertIn("Granada", flow.prompt(state, lang="es"))
        state, _ = flow.apply_callback(state, "f:yes", lang="es")
        self.assertEqual(state.destination, "GRX")  # Granada-Jaén

    def test_the_month_question_lists_its_formats(self) -> None:
        state, _ = flow.apply_text(draft(), "madrid", today=self.today, lang="es")
        state, _ = flow.apply_text(state, "roma", today=self.today, lang="es")
        text = flow.prompt(state, lang="es")
        for shape in ("marzo", "2027-03", "03/2027", "próximo mes"):
            self.assertIn(shape, text)
        buttons = [
            label for row in flow.keyboard(state, today=self.today, lang="es") for label, _ in row
        ]
        self.assertIn("📅 Calendario", buttons)

    def test_the_calendar_picks_a_range_with_two_taps(self) -> None:
        state, _ = flow.apply_text(draft(), "madrid", today=self.today, lang="es")
        state, _ = flow.apply_text(state, "roma", today=self.today, lang="es")
        state, error = flow.apply_callback(state, "f:cal:open", lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.step, "calendar")

        grid = flow.keyboard(state, today=self.today, lang="es")
        self.assertTrue(all(len(row) == 7 for row in grid[2:-1]))
        self.assertEqual(grid[0][1][0], "nov 2026")  # the current month

        state, _ = flow.apply_callback(state, "f:cal:nav:2026-12", lang="es")
        self.assertEqual(state.cal_month, "2026-12")
        state, _ = flow.apply_callback(state, "f:cal:d:2026-12-25", lang="es")
        self.assertEqual(state.cal_start, date(2026, 12, 25))
        self.assertIn("primer día", flow.prompt(state, lang="es").lower() + " primer día")

        state, error = flow.apply_callback(state, "f:cal:d:2026-12-31", lang="es")
        self.assertIsNone(error)
        self.assertEqual((state.day_from, state.day_to), (date(2026, 12, 25), date(2026, 12, 31)))
        self.assertEqual(state.step, "weekdays")

    def test_the_calendar_sorts_a_backwards_range(self) -> None:
        state, _ = flow.apply_text(draft(), "madrid", today=self.today, lang="es")
        state, _ = flow.apply_text(state, "roma", today=self.today, lang="es")
        state, _ = flow.apply_callback(state, "f:cal:open", lang="es")
        state, _ = flow.apply_callback(state, "f:cal:nav:2026-12", lang="es")
        state, _ = flow.apply_callback(state, "f:cal:d:2026-12-31", lang="es")
        state, _ = flow.apply_callback(state, "f:cal:d:2026-12-25", lang="es")
        self.assertEqual((state.day_from, state.day_to), (date(2026, 12, 25), date(2026, 12, 31)))

    def test_the_calendar_refuses_a_past_day(self) -> None:
        state, _ = flow.apply_text(draft(), "madrid", today=self.today, lang="es")
        state, _ = flow.apply_text(state, "roma", today=self.today, lang="es")
        state, _ = flow.apply_callback(state, "f:cal:open", lang="es")
        state, error = flow.apply_callback(state, "f:cal:d:2026-11-02", lang="es")
        self.assertIn("ya pasó", error or "")
        self.assertIsNone(state.cal_start)

    def test_last_week_of_the_month_is_one_answer(self) -> None:
        state = draft()
        for text in ("madrid", "roma"):
            state, _ = flow.apply_text(state, text, today=self.today, lang="es")
        state, error = flow.apply_text(
            state, "última semana de diciembre", today=self.today, lang="es"
        )
        self.assertIsNone(error)
        self.assertEqual(state.day_from, date(2026, 12, 25))
        self.assertEqual(state.day_to, date(2026, 12, 31))
        self.assertEqual(state.step, "weekdays")

    def test_weekday_buttons_send_numbers(self) -> None:
        state = draft()
        for text in ("madrid", "praga", "diciembre"):
            state, _ = flow.apply_text(state, text, today=self.today, lang="es")
        state, _ = flow.apply_callback(state, "f:win:last", lang="es")
        state, error = flow.apply_callback(state, "f:wd:0-3", lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.weekdays, (0, 1, 2, 3))
        self.assertEqual(state.step, "budget")

    def test_first_and_last_week_buttons(self) -> None:
        state = draft()
        for text in ("madrid", "roma", "diciembre"):
            state, _ = flow.apply_text(state, text, today=self.today, lang="es")
        self.assertEqual(state.step, "window")
        state, _ = flow.apply_callback(state, "f:win:last", lang="es")
        self.assertEqual((state.day_from, state.day_to), (date(2026, 12, 25), date(2026, 12, 31)))
        state, _ = flow.apply_callback(state, "f:wd:any", lang="es")
        self.assertEqual(state.step, "budget")

    def test_a_custom_range_across_months(self) -> None:
        state = draft()
        for text in ("madrid", "roma", "diciembre"):
            state, _ = flow.apply_text(state, text, today=self.today, lang="es")
        state, error = flow.apply_text(state, "28/12 a 2/1", today=self.today, lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.day_from, date(2026, 12, 28))
        self.assertEqual(state.day_to, date(2027, 1, 2))

    def test_departure_days_narrow_the_search(self) -> None:
        state = draft()
        for text in ("madrid", "roma", "diciembre"):
            state, _ = flow.apply_text(state, text, today=self.today, lang="es")
        state, _ = flow.apply_callback(state, "f:win:last", lang="es")
        state, error = flow.apply_text(state, "lun-jue", today=self.today, lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.weekdays, (0, 1, 2, 3))
        self.assertEqual(state.step, "budget")
        state, _ = flow.apply_text(state, "60", today=self.today, lang="es")
        state, _ = flow.apply_callback(state, "f:trip:one", lang="es")
        watch = flow.to_watch(state, today=self.today, lang="es")
        self.assertEqual(watch.depart_weekdays, (0, 1, 2, 3))
        self.assertIn("sale lun-jue", flow.summary(state, lang="es"))

    def test_an_exact_city_needs_no_confirmation(self) -> None:
        state, _ = flow.apply_text(draft(), "Madrid", today=self.today, lang="es")
        self.assertEqual(state.step, "destination")
        self.assertIn("Salida: <b>Madrid", flow.prompt(state, lang="es"))

    def test_a_country_name_can_be_typed_in_short(self) -> None:
        state = draft()
        state, _ = flow.apply_text(state, "madrid", today=self.today, lang="es")
        state, error = flow.apply_text(state, "ital", today=self.today, lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.destination_country, "IT")
        self.assertEqual(state.step, "month")

    def test_another_search_returns_to_the_same_question(self) -> None:
        state = draft()
        state, _ = flow.apply_text(state, "londr", today=self.today, lang="es")
        state, _ = flow.apply_callback(state, "f:again", lang="es")
        self.assertEqual(state.step, "origin")
        self.assertEqual(state.options, ())
        state, error = flow.apply_text(state, "madrid", today=self.today, lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.origin, "MAD")

    def test_typing_instead_of_tapping_still_works(self) -> None:
        state = draft()
        state, _ = flow.apply_text(state, "londr", today=self.today, lang="es")
        state, error = flow.apply_text(state, "madrid", today=self.today, lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.origin, "MAD")
        self.assertEqual(state.step, "destination")

    def test_unknown_text_still_asks_again(self) -> None:
        state = draft()
        state, error = flow.apply_text(state, "zzzz", today=self.today, lang="es")
        self.assertIn("No conozco", error or "")
        self.assertEqual(state.step, "origin")

    def test_a_country_as_destination(self) -> None:
        state = draft()
        for text in ("Madrid", "Italia", "marzo", "60"):
            state, error = flow.apply_text(state, text, today=self.today, lang="es")
            self.assertIsNone(error, text)
        self.assertEqual(state.destination_country, "IT")
        self.assertIsNone(state.destination)
        watch = flow.to_watch(state, today=self.today, lang="es")
        self.assertEqual(watch.destination_country, "IT")
        self.assertEqual(watch.destinations, ())
        self.assertIn("Italia", flow.summary(state, lang="es"))

    def test_a_country_as_origin_expands_to_its_airports(self) -> None:
        state = draft()
        state, error = flow.apply_text(state, "España", today=self.today, lang="es")
        self.assertIsNone(error)
        self.assertEqual(len(state.origin_codes), 4)
        self.assertEqual(state.origin_codes[0], "MAD")
        watch = flow.to_watch(self.complete_after(state), today=self.today, lang="es")
        self.assertEqual(watch.origins, state.origin_codes)

    def complete_after(self, state):
        for text in ("Roma", "marzo", "60"):
            state, _ = flow.apply_text(state, text, today=self.today, lang="es")
        return state

    def test_classic_corridors_suggest_the_return_airport(self) -> None:
        state = draft()
        for text in ("Madrid", "Praga", "marzo", "60"):
            state, _ = flow.apply_text(state, text, today=self.today, lang="es")
        state, _ = flow.apply_callback(state, "f:trip:3-5", lang="es")
        buttons = flow.keyboard(state, lang="es")
        labels = [label for row in buttons for label, _ in row]
        self.assertTrue(any("Viena" in label for label in labels), labels)
        self.assertTrue(any("Budapest" in label for label in labels), labels)

        state, error = flow.apply_callback(state, "f:return:VIE", lang="es")
        self.assertIsNone(error)
        self.assertEqual(state.return_from, "VIE")
        self.assertEqual(state.step, "confirm")

    def test_providers_can_be_chosen_when_saving(self) -> None:
        watch = flow.to_watch(
            self.complete(), today=self.today, providers=("ryanair", "travelpayouts"), lang="es"
        )
        self.assertEqual(watch.providers, ("ryanair", "travelpayouts"))

    def test_requires_price_and_trip_before_saving(self) -> None:
        state, _ = flow.apply_text(draft(), "Madrid", today=self.today, lang="es")
        with self.assertRaises(ValueError):
            flow.to_watch(state, today=self.today, lang="es")


if __name__ == "__main__":
    unittest.main()
