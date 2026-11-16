from __future__ import annotations

import unittest
from datetime import UTC, datetime
from decimal import Decimal

from flightwatch.models import Alert
from flightwatch.notify import (
    NotifyError,
    Transport,
    build_transports,
    describe_watch,
    dispatch,
    render_alert,
    render_messages,
)
from tests.helpers import make_fare, make_watch


def make_alert(**overrides: object) -> Alert:
    defaults: dict[str, object] = {"watch": make_watch(), "fare": make_fare(), "reason": "first"}
    defaults.update(overrides)
    return Alert(**defaults)  # type: ignore[arg-type]


class BuildTransportsTest(unittest.TestCase):
    def test_nothing_configured_means_no_channels(self) -> None:
        self.assertEqual(build_transports({}), [])

    def test_telegram_needs_both_token_and_chat(self) -> None:
        self.assertEqual(build_transports({"TELEGRAM_BOT_TOKEN": "t"}), [])
        names = [
            t.name for t in build_transports({"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"})
        ]
        self.assertEqual(names, ["telegram"])

    def test_every_channel_can_coexist(self) -> None:
        transports = build_transports(
            {
                "TELEGRAM_BOT_TOKEN": "t",
                "TELEGRAM_CHAT_ID": "1",
                "NTFY_TOPIC": "flights",
                "DISCORD_WEBHOOK_URL": "https://discord.test/hook",
                "WEBHOOK_URL": "https://example.test/hook",
            }
        )
        self.assertEqual([t.name for t in transports], ["telegram", "ntfy", "discord", "webhook"])

    def test_discord_messages_stay_under_its_limit(self) -> None:
        transports = build_transports({"DISCORD_WEBHOOK_URL": "https://discord.test/hook"})
        self.assertLessEqual(transports[0].max_chars, 1900)


class RenderTest(unittest.TestCase):
    def test_alert_contains_route_dates_price_and_link(self) -> None:
        text = render_alert(make_alert())
        self.assertIn("Rome", text)
        self.assertIn("MAD → FCO", text)
        self.assertIn("Tue 9 Feb 2027", text)
        self.assertIn("€39.99", text)
        self.assertIn("FR9602", text)
        self.assertIn("example.test/book", text)

    def test_round_trip_shows_nights(self) -> None:
        fare = make_fare(return_date=make_fare().departure.replace(day=13))
        text = render_alert(make_alert(fare=fare))
        self.assertIn("4 nights", text)

    def test_budget_percentage_is_shown(self) -> None:
        self.assertIn("11% under your €45.00 cap", render_alert(make_alert()))

    def test_drop_reason_explains_the_change(self) -> None:
        alert = make_alert(
            reason="drop",
            fare=make_fare(price=Decimal("30.00")),
            previous_price=Decimal("40.00"),
            previous_at=datetime(2027, 1, 10, 8, 0, tzinfo=UTC),
        )
        text = render_alert(alert)
        self.assertIn("Down 25% from €40.00", text)
        self.assertIn("last alerted Sun 10 Jan 2027", text)

    def test_new_low_is_mentioned_on_first_alert(self) -> None:
        alert = make_alert(
            best_price=Decimal("55.00"),
            best_at=datetime(2027, 1, 5, 8, 0, tzinfo=UTC),
        )
        self.assertIn("New low", render_alert(alert))

    def test_messages_are_chunked_under_the_limit(self) -> None:
        alerts = [
            make_alert(
                fare=make_fare(
                    departure=make_fare().departure.replace(day=day), price=Decimal("20")
                )
            )
            for day in range(1, 11)
        ]
        messages = render_messages(alerts, max_chars=700)
        self.assertGreater(len(messages), 1)
        for message in messages:
            self.assertLessEqual(len(message), 700)
        self.assertTrue(all("FlightWatch" in message for message in messages))

    def test_describe_watch_is_one_line(self) -> None:
        line = describe_watch(make_watch())
        self.assertIn("MAD/FCO", line.replace(" → ", "/"))
        self.assertNotIn("\n", line)


class SpanishRenderTest(unittest.TestCase):
    """The Telegram bot talks Spanish; the CLI and webhooks default to English."""

    def test_alert_in_spanish(self) -> None:
        text = render_alert(make_alert(), lang="es")
        self.assertIn("por persona", text)
        self.assertIn("11% por debajo de tu tope de €45.00", text)
        self.assertIn("solo ida", text)
        self.assertIn("mar 9 feb 2027", text)
        self.assertIn("sale a las 06:00", text)

    def test_header_in_spanish(self) -> None:
        messages = render_messages([make_alert()], lang="es")
        self.assertIn("oferta", messages[0])
        self.assertIn("FlightWatch", messages[0])

    def test_nights_plural_in_spanish(self) -> None:
        fare = make_fare(return_date=make_fare().departure.replace(day=13))
        self.assertIn("4 noches", render_alert(make_alert(fare=fare), lang="es"))
        self.assertIn("4 nights", render_alert(make_alert(fare=fare)))

    def test_drop_line_in_spanish(self) -> None:
        alert = make_alert(
            reason="drop",
            fare=make_fare(price=Decimal("30.00")),
            previous_price=Decimal("40.00"),
            previous_at=datetime(2027, 1, 10, 8, 0, tzinfo=UTC),
        )
        text = render_alert(alert, lang="es")
        self.assertIn("Baja 25% desde €40.00", text)
        self.assertIn("dom 10 ene 2027", text)

    def test_gate_is_shown_when_the_provider_knows_it(self) -> None:
        alert = make_alert(fare=make_fare(gate="Kiwi.com"))
        self.assertIn("🛒 vía Kiwi.com", render_alert(alert, lang="es"))
        self.assertIn("🛒 via Kiwi.com", render_alert(alert))

    def test_unknown_language_falls_back_to_english(self) -> None:
        self.assertEqual(render_alert(make_alert(), lang="fr"), render_alert(make_alert()))


class DispatchTest(unittest.TestCase):
    def test_delivers_to_every_channel(self) -> None:
        first, second = [], []
        outcome = dispatch(
            [make_alert()], [Transport("a", first.append), Transport("b", second.append)]
        )
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.delivered, ["a", "b"])
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)

    def test_a_broken_channel_does_not_stop_the_others(self) -> None:
        good: list[str] = []

        def broken(_: str) -> None:
            raise NotifyError("nope")

        outcome = dispatch(
            [make_alert()], [Transport("bad", broken), Transport("good", good.append)]
        )
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.delivered, ["good"])
        self.assertEqual(outcome.failed[0][0], "bad")
        self.assertEqual(len(good), 1)

    def test_no_alerts_means_no_messages(self) -> None:
        outcome = dispatch([], [Transport("a", lambda _: None)])
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.delivered, ["a"])


if __name__ == "__main__":
    unittest.main()
