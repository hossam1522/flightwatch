"""Render alerts as human text and fan them out to every configured channel.

Formatting is plain text on purpose: Telegram, Discord, Slack, ntfy and email
all accept it, and nobody has to escape Markdown in a fare alert. Delivery is
best-effort per channel — one dead webhook must not swallow the others or take
the cron run down with it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from . import net
from .models import Alert, Watch, fmt_date, fmt_money

log = logging.getLogger(__name__)

DEFAULT_MAX_CHARS = 3500

STRINGS = {
    "en": {
        "header": "✈️ FlightWatch — {count} fare{s} worth booking",
        "one_way": "one way",
        "nights": "{n} night{s}",
        "per_traveller": "per traveller",
        "under_cap": "{pct:.0f}% under your {cap} cap",
        "within_cap": "within your {cap} cap",
        "down": "📉 Down {pct:.0f}% from {price} (last alerted {when})",
        "new_low": "📉 New low · previous best {price} ({when})",
        "departs": "departs",
        "gate": "via",
        "back_from": "return from",
        "legs": "legs",
    },
    "es": {
        "header": "✈️ FlightWatch — {count} oferta{s} que merece la pena",
        "one_way": "solo ida",
        "nights": "{n} noche{s}",
        "per_traveller": "por persona",
        "under_cap": "{pct:.0f}% por debajo de tu tope de {cap}",
        "within_cap": "dentro de tu tope de {cap}",
        "down": "📉 Baja {pct:.0f}% desde {price} (último aviso {when})",
        "new_low": "📉 Mínimo nuevo · antes {price} ({when})",
        "departs": "sale a las",
        "gate": "vía",
        "back_from": "vuelta desde",
        "legs": "tramos",
    },
}


class NotifyError(RuntimeError):
    """A channel rejected or could not receive a message."""


@dataclass(slots=True)
class Transport:
    """One delivery channel: a name, a callable, and a size limit."""

    name: str
    send: Callable[[str], None]
    max_chars: int = DEFAULT_MAX_CHARS


def build_transports(env: Mapping[str, str]) -> list[Transport]:
    """Instantiate every channel whose configuration is present in ``env``."""
    transports: list[Transport] = []
    telegram = _telegram(env)
    if telegram:
        transports.append(telegram)
    ntfy = _ntfy(env)
    if ntfy:
        transports.append(ntfy)
    discord = _discord(env)
    if discord:
        transports.append(discord)
    webhook = _webhook(env)
    if webhook:
        transports.append(webhook)
    return transports


def _telegram(env: Mapping[str, str]) -> Transport | None:
    token, chat_id = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
    if not (token and chat_id):
        return None
    url = f"https://api.telegram.org/bot{token}/sendMessage"

    def send(text: str) -> None:
        try:
            net.post_json(
                url,
                {"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
                attempts=2,
            )
        except net.HttpError as exc:
            raise NotifyError(f"telegram: {exc}") from exc

    return Transport("telegram", send, max_chars=3800)


def _ntfy(env: Mapping[str, str]) -> Transport | None:
    topic = env.get("NTFY_TOPIC")
    if not topic:
        return None
    server = env.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    headers = {"Title": "FlightWatch", "Tags": "airplane", "Priority": "default"}
    if token := env.get("NTFY_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    url = f"{server}/{topic}"

    def send(text: str) -> None:
        try:
            net.post_text(url, text, headers=headers, attempts=2)
        except net.HttpError as exc:
            raise NotifyError(f"ntfy: {exc}") from exc

    return Transport("ntfy", send, max_chars=3800)


def _discord(env: Mapping[str, str]) -> Transport | None:
    url = env.get("DISCORD_WEBHOOK_URL")
    if not url:
        return None

    def send(text: str) -> None:
        try:
            net.post_json(url, {"content": text}, attempts=2)
        except net.HttpError as exc:
            raise NotifyError(f"discord: {exc}") from exc

    return Transport("discord", send, max_chars=1800)


def _webhook(env: Mapping[str, str]) -> Transport | None:
    url = env.get("WEBHOOK_URL")
    if not url:
        return None

    def send(text: str) -> None:
        try:
            net.post_json(url, {"text": text, "source": "flightwatch"}, attempts=2)
        except net.HttpError as exc:
            raise NotifyError(f"webhook: {exc}") from exc

    return Transport("webhook", send, max_chars=20000)


def render_alert(alert: Alert, lang: str = "en") -> str:
    """One alert block: route, dates, price, why it matters, and where to book."""
    norm = "es" if (lang or "").strip().lower().startswith("es") else "en"
    strings = STRINGS[norm]
    fare, watch = alert.fare, alert.watch
    lines = [f"▸ {watch.name}"]
    if fare.note:
        # Multi-city: the chain says more than "MAD → MAD"
        route = watch.route_label(lang=norm)
    else:
        route = f"{fare.origin} → {fare.destination}"
        if fare.destination_name:
            route += f"  ({fare.destination_name})"
    lines.append(route)

    if fare.return_date is None:
        lines.append(f"🗓 {fmt_date(fare.departure, norm)} · {strings['one_way']}")
    else:
        nights = fare.trip_days or 0
        plural = "" if nights == 1 else "s"
        nights_text = strings["nights"].format(n=nights, s=plural)
        lines.append(
            f"🗓 {fmt_date(fare.departure, norm)} → {fmt_date(fare.return_date, norm)}"
            f" · {nights_text}"
        )

    price = f"💸 {fmt_money(fare.price, fare.currency)} {strings['per_traveller']}"
    if watch.max_price is not None and watch.max_price > 0:
        cap = fmt_money(watch.max_price, watch.currency)
        saving = (watch.max_price - fare.price) / watch.max_price * 100
        if saving >= 1:
            price += " · " + strings["under_cap"].format(pct=saving, cap=cap)
        else:
            price += " · " + strings["within_cap"].format(cap=cap)
    lines.append(price)

    if alert.reason == "drop" and alert.previous_price is not None:
        drop = (alert.previous_price - fare.price) / alert.previous_price * 100
        when = fmt_date(alert.previous_at.date(), norm) if alert.previous_at else "-"
        lines.append(
            strings["down"].format(
                pct=drop,
                price=fmt_money(alert.previous_price, fare.currency),
                when=when,
            )
        )
    elif alert.best_price is not None and alert.best_price > fare.price:
        when = fmt_date(alert.best_at.date(), norm) if alert.best_at else "-"
        lines.append(
            strings["new_low"].format(price=fmt_money(alert.best_price, fare.currency), when=when)
        )

    if fare.note:
        lines.append(f"🧩 {strings['legs']}: {fare.note}")

    flight = " ".join(part for part in (fare.airline, fare.flight_number) if part)
    if flight:
        if fare.departure_time:
            flight += f" · {strings['departs']} {fare.departure_time}"
        if fare.return_date and fare.return_origin and fare.open_jaw:
            lines.append(f"↩️ {strings['back_from']} {fare.return_origin}")
        lines.append(f"🛫 {flight}")
    if fare.gate:
        lines.append(f"🛒 {strings['gate']} {fare.gate}")
    if fare.booking_url:
        lines.append(f"🔎 {fare.booking_url}")
    return "\n".join(lines)


def render_messages(
    alerts: list[Alert], *, max_chars: int = DEFAULT_MAX_CHARS, lang: str = "en"
) -> list[str]:
    """Group alert blocks into as few messages as the channel's size limit allows."""
    if not alerts:
        return []
    norm = "es" if (lang or "").strip().lower().startswith("es") else "en"
    strings = STRINGS[norm]
    header = strings["header"].format(count=len(alerts), s="" if len(alerts) == 1 else "s")
    messages: list[str] = []
    current = header
    for alert in alerts:
        block = "\n\n" + render_alert(alert, norm)
        if len(current) + len(block) > max_chars and current != header:
            messages.append(current)
            current = f"{header} (cont.){block}"
        else:
            current += block
    messages.append(current)
    return messages


@dataclass(slots=True)
class DispatchResult:
    delivered: list[str]
    failed: list[tuple[str, str]]

    @property
    def ok(self) -> bool:
        return not self.failed


def dispatch(
    alerts: list[Alert], transports: list[Transport], *, lang: str = "en"
) -> DispatchResult:
    """Send ``alerts`` through every transport, isolating failures per channel."""
    delivered: list[str] = []
    failed: list[tuple[str, str]] = []
    for transport in transports:
        try:
            for message in render_messages(alerts, max_chars=transport.max_chars, lang=lang):
                transport.send(message)
            delivered.append(transport.name)
            log.info("notified via %s", transport.name)
        except Exception as exc:  # noqa: BLE001 - a channel failure is data, not a crash
            log.warning("notification via %s failed: %s", transport.name, exc)
            failed.append((transport.name, str(exc)))
    return DispatchResult(delivered=delivered, failed=failed)


def describe_watch(watch: Watch) -> str:
    """One-line summary used by ``flightwatch doctor`` and the CLI footer."""
    window = f"{watch.date_from.isoformat()} → {watch.date_to.isoformat()}"
    budget = (
        f"under {fmt_money(watch.max_price, watch.currency)}" if watch.max_price else "any price"
    )
    kind = "round trip" if watch.round_trip else "one way"
    providers = ", ".join(watch.providers)
    return f"{watch.name}: {watch.route_label()} · {window} · {kind} · {budget} · {providers}"
