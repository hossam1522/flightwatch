"""A tiny in-process Telegram Bot API server.

It speaks just enough of the real API for the bot to run unchanged: getUpdates
with offsets, sendMessage, answerCallbackQuery, setMyCommands. Tests drive the
conversation by pushing updates and asserting on the messages the bot sends.
"""

from __future__ import annotations

import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class FakeTelegram:
    def __init__(self, token: str = "123:TEST", port: int = 0, host: str = "127.0.0.1") -> None:
        self.token = token
        self.updates: list[dict[str, Any]] = []
        self.messages: list[dict[str, Any]] = []
        self.answered: list[str] = []
        self.commands: list[dict[str, str]] = []
        self.next_error: tuple[str, dict[str, Any]] | None = None
        self._update_id = 1000
        self._server = ThreadingHTTPServer((host, port), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> FakeTelegram:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_port}"

    # -- HTTP --------------------------------------------------------------
    def _handler(self) -> type[BaseHTTPRequestHandler]:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - stdlib signature
                length = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(length).decode()
                params = {
                    key: values[0]
                    for key, values in urllib.parse.parse_qs(raw, keep_blank_values=True).items()
                }
                method = self.path.rsplit("/", 1)[-1]
                payload = fake.dispatch(method, params)
                body = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: Any) -> None:  # keep test output clean
                return

        return Handler

    def dispatch(self, method: str, params: dict[str, str]) -> dict[str, Any]:
        if self.next_error and self.next_error[0] == method:
            _, error = self.next_error
            self.next_error = None
            return error
        if method == "getMe":
            return {
                "ok": True,
                "result": {
                    "id": 1,
                    "is_bot": True,
                    "first_name": "FlightWatch",
                    "username": "flightwatch_test",
                },
            }
        if method == "getUpdates":
            offset = int(params.get("offset") or 0)
            pending = [update for update in self.updates if update["update_id"] >= offset]
            self.updates = [update for update in self.updates if update["update_id"] < offset]
            return {"ok": True, "result": pending}
        if method == "sendMessage":
            keyboard = json.loads(params.get("reply_markup") or "null")
            self.messages.append(
                {
                    "chat_id": int(params["chat_id"]),
                    "text": params["text"],
                    "keyboard": keyboard,
                    "html": params.get("parse_mode") == "HTML",
                    "silent": params.get("disable_notification") == "true",
                }
            )
            return {
                "ok": True,
                "result": {
                    "message_id": len(self.messages),
                    "chat": {"id": int(params["chat_id"])},
                    "text": params["text"],
                },
            }
        if method == "answerCallbackQuery":
            self.answered.append(params.get("callback_query_id", ""))
            return {"ok": True, "result": True}
        if method == "setMyCommands":
            self.commands = json.loads(params.get("commands") or "[]")
            return {"ok": True, "result": True}
        if method == "editMessageText":
            return {"ok": True, "result": True}
        return {"ok": True, "result": True}

    # -- test helpers ------------------------------------------------------
    def push_text(
        self, text: str, chat_id: int = 42, *, username: str | None = "hossam"
    ) -> dict[str, Any]:
        self._update_id += 1
        sender: dict[str, Any] = {"id": chat_id, "is_bot": False, "first_name": "Hossam"}
        if username:
            sender["username"] = username
        update = {
            "update_id": self._update_id,
            "message": {
                "message_id": self._update_id,
                "date": 0,
                "chat": {"id": chat_id, "type": "private"},
                "from": sender,
                "text": text,
            },
        }
        self.updates.append(update)
        return update

    def push_callback(self, data: str, chat_id: int = 42) -> dict[str, Any]:
        self._update_id += 1
        update = {
            "update_id": self._update_id,
            "callback_query": {
                "id": f"cb{self._update_id}",
                "from": {"id": chat_id, "is_bot": False, "first_name": "Hossam"},
                "message": {
                    "message_id": 1,
                    "date": 0,
                    "chat": {"id": chat_id, "type": "private"},
                },
                "data": data,
            },
        }
        self.updates.append(update)
        return update

    def take_updates(self) -> list[dict[str, Any]]:
        pending, self.updates = self.updates, []
        return pending

    def texts(self, chat_id: int = 42) -> list[str]:
        return [message["text"] for message in self.messages if message["chat_id"] == chat_id]

    def last_text(self, chat_id: int = 42) -> str:
        texts = self.texts(chat_id)
        return texts[-1] if texts else ""

    def buttons(self, chat_id: int = 42) -> list[str]:
        payloads: list[str] = []
        for message in self.messages:
            if message["chat_id"] != chat_id or not message["keyboard"]:
                continue
            for row in message["keyboard"]["inline_keyboard"]:
                payloads.extend(button["callback_data"] for button in row)
        return payloads

    def clear(self) -> None:
        self.messages.clear()
        self.answered.clear()


__all__ = ["FakeTelegram"]
