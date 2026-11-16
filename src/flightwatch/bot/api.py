"""Minimal Telegram Bot API client.

Only the five calls a fares bot needs: getMe, getUpdates, sendMessage,
answerCallbackQuery and setMyCommands. Form-encoded bodies, long polling, no
SDK. Errors never echo the URL, because the URL contains the bot token.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.parse
from collections.abc import Mapping
from typing import Any

from .. import net

log = logging.getLogger(__name__)

DEFAULT_BASE = "https://api.telegram.org"
MAX_TEXT = 4000  # Telegram's hard limit is 4096; leave room for safety


class TelegramError(RuntimeError):
    """The Bot API answered ``ok: false`` or the transport failed."""

    def __init__(self, message: str, *, code: int = 0, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


class TelegramAPI:
    def __init__(self, token: str, *, base: str = DEFAULT_BASE) -> None:
        if not token or ":" not in token:
            raise ValueError("bot token looks invalid (expected something like 123456:AAH…)")
        self.token = token
        self.base = base.rstrip("/")

    # -- transport ---------------------------------------------------------
    def call(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        http_timeout: float = 30.0,
        attempts: int = 1,
    ) -> Any:
        body = urllib.parse.urlencode(
            {key: _encode(value) for key, value in (params or {}).items() if value is not None}
        ).encode()
        url = f"{self.base}/bot{self.token}/{method}"
        try:
            raw, _ = net.request(
                "POST",
                url,
                data=body,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=http_timeout,
                attempts=attempts,
            )
        except net.HttpError as exc:
            payload = _json_or_empty(exc.body)
            code = int(payload.get("error_code") or exc.status or 0)
            retry_after = (payload.get("parameters") or {}).get("retry_after")
            description = payload.get("description") or exc.body[:200] or "transport error"
            raise TelegramError(
                f"{method}: {description}", code=code, retry_after=retry_after
            ) from exc

        payload = _json_or_empty(raw.decode("utf-8", errors="replace"))
        if not payload.get("ok"):
            code = int(payload.get("error_code") or 0)
            retry_after = (payload.get("parameters") or {}).get("retry_after")
            raise TelegramError(
                f"{method}: {payload.get('description') or 'unknown error'}",
                code=code,
                retry_after=retry_after,
            )
        return payload.get("result")

    # -- calls -------------------------------------------------------------
    def get_me(self) -> dict[str, Any]:
        return self.call("getMe", http_timeout=15)

    def get_updates(
        self, offset: int | None = None, *, long_poll: int = 25
    ) -> list[dict[str, Any]]:
        result = self.call(
            "getUpdates",
            {
                "offset": offset,
                "timeout": long_poll,
                "allowed_updates": ["message", "callback_query"],
            },
            http_timeout=long_poll + 15,
        )
        return list(result or [])

    def send_message(
        self,
        chat_id: int | str,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        preview: bool = False,
        html: bool = False,
        silent: bool = False,
    ) -> dict[str, Any]:
        if len(text) > MAX_TEXT:
            text = text[: MAX_TEXT - 1] + "…"
        params: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": "true" if not preview else "false",
        }
        if html:
            params["parse_mode"] = "HTML"
        if reply_markup:
            params["reply_markup"] = reply_markup
        if silent:
            # Delivered now, shown now, just without a sound: quiet hours must
            # never turn into "missed the deal".
            params["disable_notification"] = "true"
        for attempt in (1, 2):
            try:
                return self.call("sendMessage", params, http_timeout=20, attempts=2)
            except TelegramError as exc:
                if exc.code == 429 and exc.retry_after and attempt == 1:
                    log.warning("rate limited by Telegram, sleeping %ss", exc.retry_after)
                    time.sleep(float(exc.retry_after))
                    continue
                raise
        raise TelegramError("sendMessage: gave up after rate limiting")

    def answer_callback(self, callback_id: str, text: str | None = None) -> None:
        try:
            self.call(
                "answerCallbackQuery",
                {"callback_query_id": callback_id, "text": text},
                http_timeout=15,
            )
        except TelegramError as exc:  # a stale callback is not worth failing the update
            log.debug("answerCallbackQuery failed: %s", exc)

    def set_commands(self, commands: list[tuple[str, str]]) -> None:
        try:
            self.call(
                "setMyCommands",
                {
                    "commands": [
                        {"command": name, "description": description}
                        for name, description in commands
                    ]
                },
                http_timeout=15,
            )
        except TelegramError as exc:
            log.warning("setMyCommands failed: %s", exc)

    def edit_message(self, chat_id: int, message_id: int, text: str) -> None:
        try:
            self.call(
                "editMessageText",
                {"chat_id": chat_id, "message_id": message_id, "text": text[:MAX_TEXT]},
                http_timeout=20,
            )
        except TelegramError as exc:
            log.debug("editMessageText failed: %s", exc)


def _encode(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _json_or_empty(payload: Any) -> dict[str, Any]:
    if isinstance(payload, dict):
        return payload
    try:
        parsed = json.loads(payload or "{}")
    except (json.JSONDecodeError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}
