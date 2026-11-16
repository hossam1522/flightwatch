from __future__ import annotations

import unittest

from flightwatch.bot.api import TelegramAPI, TelegramError
from tests.fake_telegram import FakeTelegram


class TelegramAPITest(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = FakeTelegram().start()
        self.addCleanup(self.fake.stop)
        self.api = TelegramAPI("123:TEST", base=self.fake.base_url)

    def test_rejects_a_token_that_is_not_a_token(self) -> None:
        with self.assertRaises(ValueError):
            TelegramAPI("")

    def test_get_me(self) -> None:
        self.assertEqual(self.api.get_me()["username"], "flightwatch_test")

    def test_send_message_encodes_keyboard_and_html(self) -> None:
        self.api.send_message(
            42,
            "<b>hola</b>",
            reply_markup={"inline_keyboard": [[{"text": "a", "callback_data": "b"}]]},
            html=True,
        )
        message = self.fake.messages[0]
        self.assertEqual(message["chat_id"], 42)
        self.assertTrue(message["html"])
        self.assertEqual(message["keyboard"]["inline_keyboard"][0][0]["callback_data"], "b")

    def test_long_text_is_truncated(self) -> None:
        self.api.send_message(42, "x" * 5000)
        self.assertLessEqual(len(self.fake.messages[0]["text"]), 4000)

    def test_api_errors_become_telegram_errors_without_the_token(self) -> None:
        self.fake.next_error = (
            "sendMessage",
            {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"},
        )
        with self.assertRaises(TelegramError) as ctx:
            self.api.send_message(42, "hola")
        message = str(ctx.exception)
        self.assertIn("chat not found", message)
        self.assertNotIn("123:TEST", message)

    def test_get_updates_honours_the_offset(self) -> None:
        first = self.fake.push_text("/start")
        second = self.fake.push_text("/help")
        fetched = self.api.get_updates(0)
        self.assertEqual(
            [update["update_id"] for update in fetched], [first["update_id"], second["update_id"]]
        )
        self.assertEqual(self.api.get_updates(second["update_id"] + 1), [])

    def test_callback_answers_are_swallowed_when_they_fail(self) -> None:
        self.fake.next_error = (
            "answerCallbackQuery",
            {"ok": False, "error_code": 400, "description": "query is too old"},
        )
        self.api.answer_callback("cb1")  # must not raise

    def test_set_commands(self) -> None:
        self.api.set_commands([("new", "Nueva alerta")])
        self.assertEqual(self.fake.commands[0]["command"], "new")

    def test_network_failure_is_a_telegram_error(self) -> None:
        api = TelegramAPI("123:TEST", base="http://127.0.0.1:1")
        with self.assertRaises(TelegramError):
            api.get_me()


if __name__ == "__main__":
    unittest.main()


class SilentMessageTest(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = FakeTelegram().start()
        self.addCleanup(self.fake.stop)
        self.api = TelegramAPI("123:TEST", base=self.fake.base_url)

    def test_silent_sets_disable_notification(self) -> None:
        self.api.send_message(42, "chollo a las 4:00", silent=True)
        self.assertTrue(self.fake.messages[-1]["silent"])
        self.api.send_message(42, "chollo de día")
        self.assertFalse(self.fake.messages[-1]["silent"])


if __name__ == "__main__":
    unittest.main()
