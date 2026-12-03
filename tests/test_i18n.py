from __future__ import annotations

import re
import unittest
from datetime import UTC, date, datetime
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flightwatch.bot import airports, flow, i18n
from flightwatch.bot.api import TelegramAPI
from flightwatch.bot.app import Bot
from flightwatch.corridors import suggest_return
from flightwatch.countries import COUNTRIES, country_code, country_name
from flightwatch.models import Alert, Fare, Watch
from flightwatch.notify import render_alert
from flightwatch.providers import PROVIDERS
from flightwatch.providers.base import Provider
from flightwatch.weekdays import format_weekdays, parse_weekdays
from tests.fake_telegram import FakeTelegram
from tests.helpers import make_fare

SPANISH_MARKS = re.compile(r"[¿áéíóúñÁÉÍÓÚÑ]")


class _DummyProvider(Provider):
    name = "ryanair"
    fares: list[Fare] = []

    def search(self, watch):  # noqa: ARG002
        return list(type(self).fares)


class CatalogAndHelpersTest(unittest.TestCase):
    def test_catalogs_have_identical_keys(self) -> None:
        self.assertEqual(set(i18n.STRINGS["en"]), set(i18n.STRINGS["es"]))

    def test_mismatch_raises_runtime_error(self) -> None:
        with patch.dict(i18n.STRINGS, {"en": {"a": "1", "b": "2"}, "es": {"a": "1"}}):
            with self.assertRaises(RuntimeError) as ctx:
                i18n._validate_catalogs()
            self.assertIn("b", str(ctx.exception))

    def test_resolve_lang(self) -> None:
        for raw in ("es", "ES", "es-ES"):
            self.assertEqual(i18n.resolve_lang(raw), "es", raw)
        for raw in ("", None, "en", "fr"):
            self.assertEqual(i18n.resolve_lang(raw), "en", str(raw))

    def test_t_falls_back_to_english_and_key_and_survives_missing_placeholder(self) -> None:
        self.assertEqual(i18n.t("fr", "ask_trip"), i18n.STRINGS["en"]["ask_trip"])
        self.assertEqual(i18n.t("en", "nonexistent_key"), "nonexistent_key")
        with patch.dict(i18n.STRINGS["en"], {"only_en": "English only"}):
            self.assertEqual(i18n.t("es", "only_en"), "English only")
        with patch.dict(i18n.STRINGS["en"], {"needs_arg": "Hello {missing}"}):
            self.assertEqual(i18n.t("en", "needs_arg", other="x"), "Hello {missing}")


class PromptAndRegressionTest(unittest.TestCase):
    today = date(2026, 11, 15)

    def test_first_three_prompts_english_vs_spanish_characters(self) -> None:
        d1 = flow.Draft(chat_id=1, step="origin")
        d2 = flow.Draft(
            chat_id=1, step="destination", origin="MAD", origin_label="Madrid (Barajas)"
        )
        d3 = flow.Draft(
            chat_id=1,
            step="month",
            origin="MAD",
            origin_label="Madrid (Barajas)",
            destination="FCO",
            destination_label="Rome (Fiumicino)",
        )
        for draft_state in (d1, d2, d3):
            en_text = flow.prompt(draft_state, lang="en")
            es_text = flow.prompt(draft_state, lang="es")
            self.assertIsNone(SPANISH_MARKS.search(en_text), f"{draft_state.step}: {en_text!r}")
            self.assertIsNotNone(SPANISH_MARKS.search(es_text), f"{draft_state.step}: {es_text!r}")

    def test_golden_spanish_prompts_match_verbatim(self) -> None:
        d_origin = flow.Draft(chat_id=1, step="origin")
        self.assertEqual(
            flow.prompt(d_origin, lang="es"),
            "¿Desde qué aeropuerto sales?\n"
            "Escríbelo como quieras: <b>Madrid</b>, <b>MAD</b>, <b>Málaga</b>, o un país "
            "(<b>España</b>). Si escribes a medias, te enseño lo que hay.",
        )

        d_dest = flow.Draft(
            chat_id=1, step="destination", origin="MAD", origin_label="Madrid (Barajas)"
        )
        self.assertEqual(
            flow.prompt(d_dest, lang="es"),
            "Salida: <b>Madrid (Barajas)</b> ✅\n\n"
            "¿A dónde vamos?\nUna ciudad o código (<b>Roma</b>, <b>FCO</b>), un país "
            "(<b>Italia</b>) o pulsa «Donde sea». Con media palabra te enseño opciones.",
        )

        d_month = flow.Draft(
            chat_id=1,
            step="month",
            origin="MAD",
            origin_label="Madrid (Barajas)",
            destination="FCO",
            destination_label="Roma (Fiumicino)",
        )
        self.assertEqual(
            flow.prompt(d_month, lang="es"),
            "Destino: <b>Roma (Fiumicino)</b> ✅\n\n"
            "¿Para qué mes?\n"
            "Vale cualquiera de estas formas: <b>marzo</b> · <b>marzo 2027</b> · "
            "<b>2027-03</b> · <b>03/2027</b> · <b>próximo mes</b>.\n"
            "O pulsa un mes, o <b>📅 Calendario</b> para marcar los días exactos.",
        )


class DataLabelsAndParsersTest(unittest.TestCase):
    def test_format_airport_en_vs_es(self) -> None:
        self.assertEqual(airports.format_airport("FCO", lang="en"), "Rome (Fiumicino)")
        self.assertEqual(airports.format_airport("FCO", lang="es"), "Roma (Fiumicino)")
        self.assertEqual(airports.format_airport("MUC", lang="en"), "Munich")
        self.assertEqual(airports.format_airport("MUC", lang="es"), "Múnich")
        self.assertEqual(airports.format_airport("ZZZ", lang="en"), "ZZZ")

    def test_search_airports_bilingual(self) -> None:
        self.assertEqual(airports.search_airports("Munich", limit=1, lang="en")[0][0], "MUC")
        self.assertEqual(airports.search_airports("Múnich", limit=1, lang="en")[0][0], "MUC")
        self.assertEqual(airports.search_airports("Vienna", limit=1, lang="en")[0][0], "VIE")
        self.assertEqual(airports.search_airports("Viena", limit=1, lang="es")[0][0], "VIE")

    def test_country_names_and_lookup(self) -> None:
        self.assertEqual(country_name("IT", lang="en"), "Italy")
        self.assertEqual(country_name("IT", lang="es"), "Italia")
        self.assertEqual(country_name("DE", lang="en"), "Germany")
        self.assertEqual(country_name("ES", lang="en"), "Spain")
        self.assertEqual(country_code("Italy"), "IT")
        self.assertEqual(country_code("Italia"), "IT")
        for code in COUNTRIES:
            self.assertTrue(country_name(code, lang="en"))
            self.assertTrue(country_name(code, lang="es"))

    def test_weekdays_en_and_bilingual_parsing(self) -> None:
        self.assertEqual(format_weekdays((0, 1, 2, 3), lang="en"), "Mon-Thu")
        self.assertEqual(format_weekdays((5, 6), lang="en"), "weekend")
        self.assertEqual(format_weekdays((0, 1, 2, 3, 4), lang="en"), "Mon-Fri")
        self.assertEqual(format_weekdays((0, 1, 2, 3, 4, 5, 6), lang="en"), "any day")
        self.assertEqual(parse_weekdays("lun-jue"), (0, 1, 2, 3))
        self.assertEqual(parse_weekdays("mon-thu"), (0, 1, 2, 3))

    def test_corridors_localised(self) -> None:
        en_labels = [label for _, label in suggest_return("PRG", lang="en")]
        es_labels = [label for _, label in suggest_return("PRG", lang="es")]
        self.assertTrue(any("Vienna" in label for label in en_labels))
        self.assertTrue(any("Viena" in label for label in es_labels))

    def test_bilingual_inputs_accepted_on_english_ui(self) -> None:
        today = date(2026, 11, 15)
        state = flow.Draft(chat_id=1)
        for text in ("Málaga", "Italia", "marzo", "última semana", "lun-jue", "sin límite"):
            state, error = flow.apply_text(state, text, today=today, lang="en")
            self.assertIsNone(error, text)
        self.assertEqual(state.origin, "AGP")
        self.assertEqual(state.destination_country, "IT")
        self.assertEqual(state.weekdays, (0, 1, 2, 3))
        self.assertIsNone(state.max_price)
        self.assertEqual(state.step, "trip")

    def test_english_inputs_on_english_ui(self) -> None:
        today = date(2026, 11, 15)
        state = flow.Draft(chat_id=1)
        for text in ("Malaga", "Italy", "march", "last week", "mon-thu", "no limit"):
            state, error = flow.apply_text(state, text, today=today, lang="en")
            self.assertIsNone(error, text)
        state, error = flow.apply_callback(state, "f:trip:one", lang="en")
        self.assertIsNone(error)
        watch = flow.to_watch(state, today=today, lang="en")
        self.assertEqual(watch.market, "en-gb")
        self.assertEqual(watch.name, "AGP → Italy · Mar 2027")
        self.assertEqual(watch.route_label(lang="en"), "AGP → Italy · departs Mon-Thu")


class EnglishAlertAndBotTest(unittest.TestCase):
    def test_full_english_alert_contains_no_spanish(self) -> None:
        watch = Watch(
            name="MAD → Italy · Mar 2027",
            origins=("MAD",),
            destinations=(),
            destination_country="IT",
            depart_weekdays=(0, 1, 2, 3),
            date_from=date(2027, 3, 1),
            date_to=date(2027, 3, 31),
            max_price=Decimal("80.00"),
            round_trip=True,
            trip_days=(3, 5),
            return_from="MXP",
            legs=("MAD", "FCO", "MXP", "MAD"),
        )
        fare = Fare(
            provider="ryanair",
            origin="MAD",
            destination="MAD",
            departure=date(2027, 3, 10),
            return_date=date(2027, 3, 14),
            price=Decimal("55.00"),
            currency="EUR",
            airline="Ryanair",
            flight_number="FR1234",
            departure_time="08:15",
            return_origin="MXP",
            gate="Kiwi.com",
            note="MAD→FCO 10 Mar €25 + MXP→MAD 14 Mar €30",
            booking_url="https://example.test/book",
        )
        alert = Alert(
            watch=watch,
            fare=fare,
            reason="drop",
            previous_price=Decimal("70.00"),
            previous_at=datetime(2027, 2, 1, 10, 0, tzinfo=UTC),
        )
        rendered = render_alert(alert, lang="en")
        self.assertNotIn("vuelta desde", rendered)
        self.assertNotIn("sale", rendered)
        self.assertNotIn("oferta", rendered)
        self.assertNotIn("noche", rendered)
        self.assertNotIn("por persona", rendered)
        self.assertNotIn("vía", rendered)
        self.assertIn("per traveller", rendered)
        self.assertIn("4 nights", rendered)
        self.assertIn("return from MXP", rendered)
        self.assertIn("via Kiwi.com", rendered)
        self.assertIsNone(SPANISH_MARKS.search(rendered), rendered)

        # Also test non-multi-city country watch route_label in English alert
        country_watch = Watch(
            name="MAD → Italy · Mar 2027",
            origins=("MAD",),
            destinations=(),
            destination_country="IT",
            depart_weekdays=(0, 1, 2, 3),
            date_from=date(2027, 3, 1),
            date_to=date(2027, 3, 31),
            return_from="MXP",
        )
        label_en = country_watch.route_label(lang="en")
        self.assertEqual(label_en, "MAD → Italy (return from MXP) · departs Mon-Thu")
        self.assertIsNone(SPANISH_MARKS.search(label_en))

    def test_bot_defaults_to_english_without_env(self) -> None:
        fake = FakeTelegram().start()
        self.addCleanup(fake.stop)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        _DummyProvider.fares = [
            make_fare(provider="ryanair", departure=date(2027, 3, 10), price=Decimal("39.99"))
        ]
        with patch.dict(
            PROVIDERS,
            {"ryanair": _DummyProvider, "googleflights_web": _DummyProvider},
        ):
            bot = Bot(
                api=TelegramAPI("123:TEST", base=fake.base_url),
                data_dir=tmp.name,
                env={"CACHE_TTL_SECONDS": "0"},
            )
            self.assertEqual(bot.lang, "en")

            bot.handle(fake.push_text("/start", chat_id=10))
            self.assertIn("I watch flights for you", fake.last_text(chat_id=10))

            bot.handle(fake.push_text("/new", chat_id=10))
            self.assertIn("Which airport are you flying from?", fake.last_text(chat_id=10))
            for text in ("Madrid", "Rome", "march", "45"):
                bot.handle(fake.push_text(text, chat_id=10))
            bot.handle(fake.push_callback("f:trip:one", chat_id=10))
            self.assertIn("Save this alert?", fake.last_text(chat_id=10))
            bot.handle(fake.push_callback("save", chat_id=10))
            self.assertIn("Alert saved", fake.last_text(chat_id=10))

            bot.handle(fake.push_text("/list", chat_id=10))
            self.assertIn("Your alerts", fake.texts(chat_id=10)[-2])
            self.assertIn("one way", fake.last_text(chat_id=10))
            self.assertIn("active", fake.last_text(chat_id=10))

            bot.handle(fake.push_text("/status", chat_id=10))
            self.assertIn("Status", fake.last_text(chat_id=10))
            self.assertIn("active of", fake.last_text(chat_id=10))

            bot.handle(fake.push_text("/interval 90", chat_id=10))
            self.assertIn("every 90 min", fake.last_text(chat_id=10))

            bot.handle(fake.push_text("/check", chat_id=10))
            texts = "\n".join(fake.texts(chat_id=10))
            self.assertIn("Searching…", texts)
            self.assertIn("worth booking", texts)
            self.assertIn("Right now", fake.last_text(chat_id=10))
            self.assertIn("Rome · FCO", fake.last_text(chat_id=10))

            bot.handle(fake.push_text("/historial", chat_id=10))
            self.assertIn("Saved prices", fake.last_text(chat_id=10))


if __name__ == "__main__":
    unittest.main()
