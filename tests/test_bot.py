from __future__ import annotations

import threading
import time
import unittest
from datetime import date, datetime
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flightwatch.bot.api import TelegramAPI
from flightwatch.bot.app import Bot
from flightwatch.models import Fare, Watch
from flightwatch.providers import PROVIDERS
from flightwatch.providers.base import Provider
from flightwatch.store import Store
from tests.fake_telegram import FakeTelegram
from tests.helpers import make_fare

CHAT = 42


class FakeRyanair(Provider):
    name = "ryanair"
    fares: list[Fare] = []
    error: Exception | None = None
    calls = 0

    def search(self, watch):  # noqa: ARG002 - the test decides what exists
        type(self).calls += 1
        if type(self).error is not None:
            raise type(self).error
        return list(type(self).fares)


def cheap_fare() -> Fare:
    return make_fare(
        provider="ryanair",
        departure=date(2027, 3, 10),
        price=Decimal("39.99"),
    )


class BotTest(unittest.TestCase):
    def setUp(self) -> None:
        from flightwatch import cache

        cache.clear()
        FakeRyanair.calls = 0
        FakeRyanair.fares = [cheap_fare()]
        FakeRyanair.error = None
        self.fake = FakeTelegram().start()
        self.addCleanup(self.fake.stop)
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.api = TelegramAPI("123:TEST", base=self.fake.base_url)
        self.bot = Bot(
            api=self.api,
            data_dir=self._tmp.name,
            interval_minutes=120,
            env={"CACHE_TTL_SECONDS": "0", "FLIGHTWATCH_LANG": "es"},
        )
        patcher = patch.dict(PROVIDERS, {"ryanair": FakeRyanair})
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- helpers -----------------------------------------------------------
    def say(self, text: str, chat_id: int = CHAT) -> None:
        self.bot.handle(self.fake.push_text(text, chat_id=chat_id))

    def tap(self, data: str, chat_id: int = CHAT) -> None:
        self.bot.handle(self.fake.push_callback(data, chat_id=chat_id))

    def seed_watch(self, chat_id: int = CHAT) -> Watch:
        watch = Watch(
            name="MAD → FCO · mar 2027",
            origins=("MAD",),
            destinations=("FCO",),
            date_from=date(2027, 3, 1),
            date_to=date(2027, 3, 31),
            max_price=Decimal("45.00"),
            providers=("ryanair",),
            market="es-es",
        )
        self.bot.store.add_watch(chat_id, watch)
        return watch

    # -- onboarding --------------------------------------------------------
    def test_start_explains_and_offers_buttons(self) -> None:
        self.say("/start")
        text = self.fake.last_text()
        self.assertIn("FlightWatch", text)
        self.assertIn("120 min", text)
        self.assertIn("nav:new", self.fake.buttons())
        self.assertTrue(self.fake.messages[-1]["html"])

    def test_start_payload_records_the_referral_source(self) -> None:
        self.say("/start tiktok")
        self.assertEqual(self.bot.store.sources(), [("tiktok", 1)])

    def test_the_first_source_wins(self) -> None:
        self.say("/start canal")
        self.say("/start tiktok")
        self.assertEqual(self.bot.store.sources(), [("canal", 1)])

    def test_stats_is_admin_only(self) -> None:
        self.say("/stats")
        self.assertIn("solo para el administrador", self.fake.last_text())

        self.bot.env["ADMIN_CHAT_ID"] = str(CHAT)
        self.say("/start instagram")
        self.say("/stats")
        text = self.fake.last_text()
        self.assertIn("Números del bot", text)
        self.assertIn("instagram: 1", text)

    def test_help_lists_commands(self) -> None:
        self.say("/help")
        self.assertIn("/new", self.fake.last_text())
        self.assertIn("/interval", self.fake.last_text())

    def test_text_without_a_draft_gets_a_hint(self) -> None:
        self.say("hola")
        self.assertIn("/new", self.fake.last_text())

    def test_unknown_command_gets_help_hint(self) -> None:
        self.say("/volar")
        self.assertIn("/help", self.fake.last_text())

    # -- creating a watch --------------------------------------------------
    def test_new_watch_end_to_end(self) -> None:
        self.say("/new")
        self.assertIn("aeropuerto", self.fake.last_text())
        self.say("Madrid")
        self.assertIn("dónde", self.fake.last_text().lower())
        self.say("Roma")
        self.assertIn("mes", self.fake.last_text())
        self.say("marzo")
        self.assertIn("Todo el mes", self.fake.last_text())
        self.say("45")
        self.assertIn("ida y vuelta", self.fake.last_text().lower())
        self.assertIn("f:trip:3-5", self.fake.buttons())
        self.tap("f:trip:3-5")
        self.assertIn("mismo aeropuerto", self.fake.last_text().lower())
        self.tap("f:return_same")
        self.assertIn("¿La guardo?", self.fake.last_text())
        self.assertIn("save", self.fake.buttons())
        self.tap("save")

        stored = self.bot.store.watches(CHAT)
        self.assertEqual(len(stored), 1)
        watch = stored[0].watch
        self.assertEqual(watch.name, "MAD → FCO · mar 2027")
        self.assertTrue(watch.round_trip)
        self.assertEqual(watch.trip_days, (3, 5))
        self.assertEqual(watch.max_price, Decimal("45.00"))
        self.assertIn("guardada", self.fake.last_text().lower())

    def test_search_buttons_through_the_chat(self) -> None:
        self.say("/new")
        self.say("londr")
        self.assertIn("Esto es lo que hay", self.fake.last_text())
        self.tap("f:pick:LHR")
        self.say("roma")
        self.say("marzo")
        self.say("50")
        self.tap("f:trip:one")
        self.tap("save")
        watch = self.bot.store.watches(CHAT)[0].watch
        self.assertEqual(watch.origins, ("LHR",))
        self.assertEqual(watch.destinations, ("FCO",))

    def test_country_watch_survives_a_restart(self) -> None:
        self.say("/new")
        self.say("madrid")
        self.say("italia")
        self.say("marzo")
        self.say("60")
        self.tap("f:trip:one")
        self.tap("save")
        reopened = Bot(
            api=self.api,
            data_dir=self._tmp.name,
            interval_minutes=120,
            env={"FLIGHTWATCH_LANG": "es"},
        )
        watch = reopened.store.watches(CHAT)[0].watch
        self.assertEqual(watch.destination_country, "IT")
        self.assertIn("Italia", watch.route_label(lang="es"))

    def test_edit_price(self) -> None:
        self.seed_watch()
        watch_id = self.bot.store.watches(CHAT)[0].watch_id
        self.tap(f"w:edit:{watch_id}")
        self.assertIn("¿Qué quieres cambiar?", self.fake.last_text())
        self.tap(f"w:edp:{watch_id}")
        self.say("60")
        self.assertIn("Actualizada", self.fake.last_text())
        self.assertEqual(self.bot.store.get(CHAT, watch_id).watch.max_price, Decimal("60"))

    def test_edit_dates_to_the_last_week(self) -> None:
        self.seed_watch()
        watch_id = self.bot.store.watches(CHAT)[0].watch_id
        self.tap(f"w:edf:{watch_id}")
        self.say("última semana de diciembre")
        updated = self.bot.store.get(CHAT, watch_id).watch
        self.assertEqual(updated.date_from.month, 12)
        self.assertEqual((updated.date_to - updated.date_from).days, 6)
        self.assertIn("dic", updated.name)

    def test_edit_departure_days(self) -> None:
        self.seed_watch()
        watch_id = self.bot.store.watches(CHAT)[0].watch_id
        self.tap(f"w:edd:{watch_id}")
        self.say("lun-jue")
        self.assertEqual(self.bot.store.get(CHAT, watch_id).watch.depart_weekdays, (0, 1, 2, 3))

    def test_open_jaw_watch_through_the_chat(self) -> None:
        self.say("/new")
        self.say("madrid")
        self.say("roma")
        self.say("marzo")
        self.say("90")
        self.tap("f:trip:3-5")
        self.tap("f:return_other")
        self.say("milán")
        self.tap("save")
        watch = self.bot.store.watches(CHAT)[0].watch
        self.assertEqual(watch.return_from, "MXP")
        self.assertEqual(watch.destinations, ("FCO",))

    def test_new_watch_uses_travelpayouts_when_its_token_is_configured(self) -> None:
        self.bot.env["TRAVELPAYOUTS_TOKEN"] = "token"
        self.say("/new")
        self.say("madrid")
        self.say("roma")
        self.say("marzo")
        self.say("45")
        self.tap("f:trip:one")
        self.tap("save")
        watch = self.bot.store.watches(CHAT)[0].watch
        self.assertEqual(watch.providers, ("ryanair", "travelpayouts", "googleflights_web"))

    def test_anywhere_and_no_budget(self) -> None:
        self.say("/new")
        self.say("malaga")
        self.tap("f:any")
        self.tap("f:month:2027-06")
        self.say("sin límite")
        self.tap("f:trip:one")
        self.tap("save")
        watch = self.bot.store.watches(CHAT)[0].watch
        self.assertEqual(watch.destinations, ())
        self.assertIsNone(watch.max_price)
        self.assertEqual(watch.origins, ("AGP",))
        self.assertIn("donde sea", watch.name)

    def test_unknown_airport_keeps_asking(self) -> None:
        self.say("/new")
        self.say("Qwerty")
        self.assertIn("No conozco", self.fake.last_text())
        self.say("madrid")
        self.assertIn("dónde", self.fake.last_text().lower())

    def _seed_prices(self, watch: Watch) -> None:
        from flightwatch.store import Store

        with Store(self.bot.store.chat_db(CHAT)) as store:
            store.record_fares(
                watch.name,
                [
                    make_fare(
                        provider="ryanair", departure=date(2027, 3, 10), price=Decimal("39.99")
                    ),
                    make_fare(
                        provider="ryanair", departure=date(2027, 3, 11), price=Decimal("44.99")
                    ),
                ],
            )

    def test_historial_lists_and_details(self) -> None:
        watch = self.seed_watch()
        self._seed_prices(watch)
        self.say("/historial")
        text = self.fake.last_text()
        self.assertIn("Precios guardados", text)
        self.assertIn("39,99", text)

        self.say("/historial 1")
        detail = self.fake.last_text()
        self.assertIn("Mínimo de estas 2", detail)
        self.assertIn("ryanair", detail)

    def test_historial_rejects_a_bad_index(self) -> None:
        self.seed_watch()
        self.say("/historial 7")
        self.assertIn("No hay alerta número 7", self.fake.last_text())

    def test_share_link_clones_the_watch_in_another_chat(self) -> None:
        self.seed_watch()
        self.bot.username = "AlaBajaBot"
        watch_id = self.bot.store.watches(CHAT)[0].watch_id
        self.tap(f"w:share:{watch_id}")
        text = self.fake.last_text()
        self.assertIn("t.me/AlaBajaBot?start=w_", text)
        token = text.split("start=w_")[1].split("<")[0].strip()

        self.say(f"/start w_{token}", chat_id=777)
        copied = self.bot.store.watches(777)
        self.assertEqual(len(copied), 1)
        self.assertEqual(copied[0].watch.name, self.bot.store.watches(CHAT)[0].watch.name)
        self.assertIn("Te he copiado", self.fake.texts(777)[-1])

    def test_an_old_share_link_says_so(self) -> None:
        self.say("/start w_nope", chat_id=778)
        self.assertIn("ya no existe", self.fake.texts(778)[-1])
        self.assertEqual(self.bot.store.watches(778), [])

    def test_nudge_only_when_nothing_fires(self) -> None:
        watch = self.seed_watch()
        self._seed_prices(watch)
        moment = datetime(2026, 11, 16, 10, 0)
        self.assertEqual(self.bot._maybe_nudge(now=moment), 1)
        self.assertIn("Sigo mirando", self.fake.last_text())
        self.assertIn("39,99", self.fake.last_text())
        # once a week, not on every tick
        self.assertEqual(self.bot._maybe_nudge(now=moment), 0)

    def test_nudge_is_skipped_when_an_alert_went_out(self) -> None:
        from flightwatch.store import Store

        watch = self.seed_watch()
        self._seed_prices(watch)
        with Store(self.bot.store.chat_db(CHAT)) as store:
            store.record_alert(watch.name, make_fare(price=Decimal("39.99")))
        self.assertEqual(self.bot._maybe_nudge(now=datetime(2026, 11, 16, 10, 0)), 0)

    def test_parse_dates_for_edits(self) -> None:
        today = date.today()
        month = f"{today.year:04d}-{today.month:02d}"
        start, end = self.bot._parse_dates("diciembre")
        self.assertEqual((start.month, start.day), (12, 1))
        self.assertEqual(end.day, 31)
        start, end = self.bot._parse_dates("última semana de diciembre")
        self.assertEqual((end - start).days, 6)
        start, end = self.bot._parse_dates("23/12 a 2/1")
        self.assertEqual((start.month, start.day), (12, 23))
        self.assertEqual((end.month, end.day), (1, 2))
        start, end = self.bot._parse_dates("23-30")
        self.assertIn(start.month, {int(month.split("-")[1]), 12})
        self.assertEqual((end - start).days, 7)
        self.assertIsNone(self.bot._parse_dates("cuando sea"))

    def test_checks_run_at_night_by_default(self) -> None:
        from datetime import datetime

        self.seed_watch()
        self.assertTrue(self.bot._checks_at_night)
        self.assertEqual(self.bot.run_due_chats(now=datetime(2026, 1, 1, 3, 0)), 1)

    def test_night_checks_can_be_disabled(self) -> None:
        from datetime import datetime

        from flightwatch.bot.app import Bot

        bot = Bot(
            api=self.api,
            data_dir=self._tmp.name,
            interval_minutes=120,
            env={"CACHE_TTL_SECONDS": "0", "CHECK_AT_NIGHT": "0"},
        )
        bot.store.add_watch(CHAT, self.seed_watch())
        bot.quiet = (0, 23)
        self.assertEqual(bot.run_due_chats(now=datetime(2026, 1, 1, 3, 0)), 0)

    def test_an_expired_watch_is_not_queried(self) -> None:
        from datetime import datetime

        expired = Watch(
            name="viejo",
            origins=("MAD",),
            destinations=("FCO",),
            date_from=date(2025, 1, 1),
            date_to=date(2025, 2, 1),
            providers=("ryanair",),
        )
        self.bot.store.add_watch(CHAT, expired)
        FakeRyanair.calls = 0
        ran = self.bot.run_due_chats(now=datetime(2026, 1, 1, 12, 0))
        self.assertEqual(ran, 0)
        self.assertEqual(FakeRyanair.calls, 0)

    def test_quiet_hours_mute_instead_of_delaying(self) -> None:
        self.bot.quiet = (0, 23)  # quiet almost all day, i.e. definitely now
        self.bot._deliver(CHAT, "aviso de prueba")
        # delivered immediately, no queue, no lost deal
        self.assertIn("aviso de prueba", self.fake.last_text())
        self.assertTrue(self.fake.messages[-1]["silent"])

        self.bot.quiet = None
        self.bot._deliver(CHAT, "aviso de día")
        self.assertIn("aviso de día", self.fake.last_text())
        self.assertFalse(self.fake.messages[-1]["silent"])

    def test_quiet_window_parsing(self) -> None:
        from flightwatch.bot.app import parse_quiet_hours, quiet_now

        self.assertEqual(parse_quiet_hours("23-8"), (23, 8))
        self.assertEqual(parse_quiet_hours("23:00-08:00"), (23, 8))
        self.assertIsNone(parse_quiet_hours(""))
        self.assertIsNone(parse_quiet_hours("8"))
        self.assertIsNone(parse_quiet_hours("noche"))
        self.assertTrue(quiet_now((23, 8), now=datetime(2026, 1, 1, 23, 30)))
        self.assertTrue(quiet_now((23, 8), now=datetime(2026, 1, 1, 3, 0)))
        self.assertFalse(quiet_now((23, 8), now=datetime(2026, 1, 1, 8, 5)))
        self.assertTrue(quiet_now((9, 18), now=datetime(2026, 1, 1, 12, 0)))

    def test_cancel_stops_the_flow(self) -> None:
        self.say("/new")
        self.say("madrid")
        self.say("/cancel")
        self.assertIn("Cancelado", self.fake.last_text())
        self.say("Roma")  # no draft any more
        self.assertIn("/new", self.fake.last_text())
        self.assertEqual(self.bot.store.watches(CHAT), [])

    # -- managing watches --------------------------------------------------
    def test_status_shows_providers_interval_and_last_run(self) -> None:
        self.seed_watch()
        self.say("/status")
        text = self.fake.last_text()
        self.assertIn("Estado", text)
        self.assertIn("ryanair", text)
        self.assertIn("120 min", text)
        self.assertIn("1 activas de 1", text)

    def test_list_shows_the_best_price_seen(self) -> None:
        self.seed_watch()
        self.say("/check")
        self.fake.clear()
        self.say("/list")
        self.assertIn("Mejor visto", self.fake.last_text())
        self.assertIn("39,99", self.fake.last_text())

    def test_list_without_watches_invites_to_create_one(self) -> None:
        self.say("/list")
        self.assertIn("/new", self.fake.last_text())

    def test_list_shows_watch_with_buttons(self) -> None:
        self.seed_watch()
        self.say("/list")
        text = self.fake.last_text()
        self.assertIn("MAD → FCO", text)
        self.assertIn("mar 2027", text)
        self.assertIn("45 €", text)
        self.assertIn("w:check:w1", self.fake.buttons())

    def test_pause_and_resume(self) -> None:
        self.seed_watch()
        self.tap("w:pause:w1")
        self.assertFalse(self.bot.store.watches(CHAT)[0].active)
        self.tap("w:resume:w1")
        self.assertTrue(self.bot.store.watches(CHAT)[0].active)

    def test_delete_needs_confirmation(self) -> None:
        self.seed_watch()
        self.tap("w:del:w1")
        self.assertIn("Borrar", self.fake.last_text())
        self.assertEqual(len(self.bot.store.watches(CHAT)), 1, "nothing deleted yet")
        self.tap("w:delok:w1")
        self.assertEqual(self.bot.store.watches(CHAT), [])

    def test_delete_can_be_cancelled(self) -> None:
        self.seed_watch()
        self.tap("w:deln:w1")
        self.assertEqual(len(self.bot.store.watches(CHAT)), 1)

    def test_forget_erases_user_watches_and_history(self) -> None:
        self.seed_watch()
        self.say("/check")  # creates the chat database
        database = self.bot.store.chat_db(CHAT)
        self.assertTrue(database.exists())

        self.say("/borrar")
        self.assertIn("borra tus alertas", self.fake.last_text())
        self.tap("forget:yes")

        self.assertEqual(self.bot.store.watches(CHAT), [])
        self.assertNotIn(CHAT, self.bot.store.chats())
        self.assertFalse(database.exists())
        self.assertIn("Borrado todo", self.fake.last_text())

    def test_forget_can_be_cancelled(self) -> None:
        self.seed_watch()
        self.say("/borrar")
        self.tap("forget:no")
        self.assertEqual(len(self.bot.store.watches(CHAT)), 1)

    def test_index_commands(self) -> None:
        self.seed_watch()
        self.say("/pause 1")
        self.assertFalse(self.bot.store.watches(CHAT)[0].active)
        self.say("/resume 1")
        self.assertTrue(self.bot.store.watches(CHAT)[0].active)
        self.say("/pause 9")
        self.assertIn("No hay alerta", self.fake.last_text())

    def test_interval_can_be_changed_and_is_validated(self) -> None:
        self.say("/interval 90")
        self.assertEqual(self.bot.store.interval(CHAT), 90)
        self.say("/interval 5")
        self.assertIn("Entre 30", self.fake.last_text())
        self.say("/interval")
        self.assertIn("90 min", self.fake.last_text())

    # -- searching ---------------------------------------------------------
    def test_check_now_alerts_then_stays_quiet(self) -> None:
        self.seed_watch()
        self.fake.clear()
        self.say("/check")
        texts = "\n".join(self.fake.texts())
        self.assertIn("Buscando", texts)
        self.assertIn("MAD → FCO", texts)
        self.assertIn("39.99", texts)

        self.fake.clear()
        self.say("/check")
        # Repetir la búsqueda no alerta otra vez, pero sí enseña lo que sigue en pie.
        self.assertNotIn("💸", self.fake.last_text())
        self.assertIn("Ahora mismo", self.fake.last_text())
        self.assertIn("39,99", self.fake.last_text())
        self.assertIn("te lo envié", self.fake.last_text())

    def test_the_snapshot_says_where_and_links_there(self) -> None:
        self.seed_watch()
        self.fake.clear()
        self.bot._snapshot(CHAT, [stored.watch for stored in self.bot.store.watches(CHAT)])
        text = self.fake.last_text()
        self.assertIn("Roma · FCO", text)  # el destino, no solo las fechas
        self.assertIn('href="https://example.test/book"', text)

    def test_the_snapshot_marks_what_is_new(self) -> None:
        self.seed_watch()
        self.fake.clear()
        self.bot._snapshot(CHAT, [stored.watch for stored in self.bot.store.watches(CHAT)])
        self.assertIn("🆕", self.fake.last_text())
        self.assertNotIn("te lo envié", self.fake.last_text())

    def test_check_without_watches(self) -> None:
        self.say("/check")
        self.assertIn("No hay alertas", self.fake.last_text())

    def test_provider_failure_is_reported_in_chat(self) -> None:
        self.seed_watch()
        FakeRyanair.error = RuntimeError("provider is down")
        self.say("/check")
        self.assertIn("provider is down", self.fake.last_text())

    def test_scheduled_run_alerts_without_being_asked(self) -> None:
        self.seed_watch()
        self.fake.clear()
        ran = self.bot.run_due_chats()
        self.assertEqual(ran, 1)
        self.assertTrue(any("MAD → FCO" in text for text in self.fake.texts()))
        self.assertEqual(self.bot.run_due_chats(), 0, "not due again straight away")

    def test_scheduled_run_skips_chats_without_active_watches(self) -> None:
        self.bot.store.touch_user(CHAT)
        self.assertEqual(self.bot.run_due_chats(), 0)

    def test_alerts_are_isolated_per_chat(self) -> None:
        self.seed_watch(chat_id=CHAT)
        self.fake.clear()
        self.bot.run_due_chats()
        self.assertEqual(self.fake.texts(chat_id=CHAT) != [], True)
        self.assertEqual(self.fake.texts(chat_id=99), [])

    def test_second_user_sees_an_empty_list(self) -> None:
        self.seed_watch(chat_id=CHAT)
        self.say("/list", chat_id=99)
        self.assertIn("/new", self.fake.last_text(chat_id=99))

    # -- polling loop ------------------------------------------------------
    def test_polling_loop_processes_updates(self) -> None:
        thread = threading.Thread(target=self.bot.run, daemon=True)
        thread.start()
        try:
            self.fake.push_text("/start")
            deadline = time.time() + 5
            while time.time() < deadline and not self.fake.texts():
                time.sleep(0.05)
            self.assertTrue(self.fake.texts(), "the bot never answered")
            self.assertIn("FlightWatch", self.fake.last_text())
        finally:
            self.bot.stop()
            thread.join(timeout=5)
        self.assertFalse(thread.is_alive())


class ChatDatabaseTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fake = FakeTelegram().start()
        self.addCleanup(self.fake.stop)
        self.bot = Bot(
            api=TelegramAPI("123:TEST", base=self.fake.base_url),
            data_dir=self._tmp.name,
            env={},
        )

    def test_fare_history_lives_in_the_chat_database(self) -> None:
        watch = Watch(
            name="MAD → LIS · abr 2027",
            origins=("MAD",),
            destinations=("LIS",),
            date_from=date(2027, 4, 1),
            date_to=date(2027, 4, 30),
            providers=("ryanair",),
        )
        fare = make_fare(provider="ryanair", departure=date(2027, 4, 6), price=Decimal("29.00"))
        with Store(self.bot.store.chat_db(7)) as store:
            store.record_fares(watch.name, [fare])
            rows = store.history(watch.name)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["price"], "29.00")


if __name__ == "__main__":
    unittest.main()
