"""Daily deals digest for a public Telegram channel.

The channel is the growth engine: a shareable feed of *general* deals ("from
Madrid, this week: Porto €19") rather than anybody's private watches. It reuses
the providers directly — no watches, no per-user state — and remembers what it
already posted so the feed does not repeat itself every day.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote

from .bot.api import TelegramAPI
from .models import Fare, Watch, fmt_money
from .providers import PROVIDERS
from .providers.base import Provider

log = logging.getLogger(__name__)

DEFAULT_ORIGINS = ("MAD",)
DEFAULT_PER_ORIGIN = 2
DEFAULT_HORIZON_DAYS = 60
REPOST_DAYS = 7
DISCLAIMER = "Precios vistos hoy en la búsqueda; sujetos a disponibilidad."

SCHEMA = """
CREATE TABLE IF NOT EXISTS posted (
    identity   TEXT PRIMARY KEY,
    price      TEXT NOT NULL,
    posted_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


@dataclass(slots=True)
class Digest:
    text: str
    fares: list[Fare]
    origins: tuple[str, ...]

    @property
    def empty(self) -> bool:
        return not self.fares


def enabled(env: dict[str, str] | None = None) -> bool:
    source = env if env is not None else os.environ
    return bool(source.get("CHANNEL_ID")) and source.get("CHANNEL_ENABLED", "1") != "0"


def origins_from_env(env: dict[str, str] | None = None) -> tuple[str, ...]:
    source = env if env is not None else os.environ
    raw = source.get("CHANNEL_ORIGINS", ",".join(DEFAULT_ORIGINS))
    return tuple(code.strip().upper() for code in raw.split(",") if code.strip())


def collect(
    origins: tuple[str, ...],
    *,
    env: dict[str, str] | None = None,
    per_origin: int = DEFAULT_PER_ORIGIN,
    max_price: Decimal | None = None,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    today: date | None = None,
) -> dict[str, list[Fare]]:
    """Cheapest one-way fares from each origin, best destination first."""
    env = dict(env if env is not None else os.environ)
    start = today or date.today()
    watch = Watch(
        name="channel",
        origins=origins,
        destinations=(),
        date_from=start + timedelta(days=1),
        date_to=start + timedelta(days=horizon_days),
        max_price=max_price,
        providers=tuple(name for name in ("ryanair", "travelpayouts") if name in PROVIDERS),
        market=env.get("CHANNEL_MARKET", "es-es"),
    )

    by_origin: dict[str, list[Fare]] = {}
    for origin in origins:
        single = replace(watch, name=f"channel-{origin}", origins=(origin,))
        found: list[Fare] = []
        for name in single.providers:
            provider_cls = PROVIDERS.get(name)
            if provider_cls is None or not provider_cls.available(env):
                continue
            provider: Provider = provider_cls(env=env)
            try:
                found.extend(provider.search(single))
            except Exception as exc:  # noqa: BLE001 - one source must not stop the feed
                log.warning("channel: %s failed for %s: %s", name, origin, exc)
        deals = _best_per_destination(found, single)
        if deals:
            by_origin[origin] = deals[:per_origin]
    return by_origin


def _best_per_destination(fares: list[Fare], watch: Watch) -> list[Fare]:
    """One row per destination (the cheapest date), cheapest destination first."""
    best: dict[str, Fare] = {}
    for fare in fares:
        if not watch.allows(fare):
            continue
        current = best.get(fare.destination)
        if current is None or fare.price < current.price:
            best[fare.destination] = fare
    return sorted(best.values(), key=lambda fare: (fare.price, fare.departure))


def render(by_origin: dict[str, list[Fare]], *, today: date | None = None) -> str:
    """The message a channel would receive. Plain enough to read in a notification."""
    start = today or date.today()
    origins = tuple(by_origin)
    if not origins:
        return ""
    names = ", ".join(origins)
    lines = [
        f"✈️ <b>Chollos desde {names}</b>",
        f"<i>{start:%d/%m} · lo más barato de las próximas semanas</i>",
        "",
    ]
    for origin, fares in by_origin.items():
        lines.append(f"<b>Desde {origin}</b>")
        for fare in fares:
            when = f"{fare.departure:%d/%m}"
            price = fmt_money(fare.price, fare.currency)
            destination = fare.destination_name or fare.destination
            link = fare.booking_url or ""
            row = f"· {destination} · {when} · " + (
                f'<a href="{link}">{price}</a>' if link else price
            )
            if fare.return_date:
                row += f" · ida y vuelta ({fare.trip_days} noches)"
            else:
                row += " · solo ida"
            lines.append(row)
        lines.append("")
    lines.append(DISCLAIMER)
    return "\n".join(lines).strip()


class ChannelStore:
    """What the channel already said, so it does not say it again tomorrow."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    def recently_posted(self, *, days: int = REPOST_DAYS, now: datetime | None = None) -> set[str]:
        cutoff = (now or datetime.now(UTC)) - timedelta(days=days)
        with self._db() as db:
            rows = db.execute(
                "SELECT identity FROM posted WHERE posted_at >= ?",
                (cutoff.isoformat(timespec="seconds"),),
            ).fetchall()
        return {row["identity"] for row in rows}

    def mark_posted(self, fares: list[Fare], *, now: datetime | None = None) -> None:
        stamp = (now or datetime.now(UTC)).isoformat(timespec="seconds")
        with self._db() as db:
            db.executemany(
                "INSERT INTO posted (identity, price, posted_at) VALUES (?, ?, ?)"
                " ON CONFLICT(identity) DO UPDATE SET price = excluded.price,"
                " posted_at = excluded.posted_at",
                [(_identity(fare), str(fare.price), stamp) for fare in fares],
            )

    def last_publish_date(self) -> str:
        with self._db() as db:
            row = db.execute("SELECT value FROM meta WHERE key = 'last_date'").fetchone()
        return str(row["value"]) if row else ""

    def set_last_publish_date(self, value: str) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO meta (key, value) VALUES ('last_date', ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (value,),
            )


def attribution(env: dict[str, str]) -> str:
    """Partner ID, optionally with a SubID: ``806700.canal``."""
    partner = str(env.get("TRAVELPAYOUTS_MARKER") or "").strip()
    subid = "".join(
        ch for ch in str(env.get("TRAVELPAYOUTS_SUBID") or "").lower() if ch.isalnum() or ch == "_"
    )
    if not partner:
        return ""
    return f"{partner}.{subid}" if subid else partner


def affiliate_link(fare: Fare, env: dict[str, str]) -> str | None:
    """An Aviasales search deep link carrying our marker.

    Used when a fare has no affiliate link of its own (Ryanair). Ryanair pays no
    commission either way, so this is about giving the reader a bookable link
    that can earn when Aviasales has the route from another airline.
    """
    marker = attribution(env)
    if not marker:
        return None
    base = env.get("TRAVELPAYOUTS_BASE", "https://www.aviasales.com").rstrip("/")
    departure = fare.departure.strftime("%d%m")
    back = fare.return_date.strftime("%d%m") if fare.return_date else ""
    return f"{base}/search/{fare.origin}{departure}{fare.destination}{back}1?marker={quote(marker)}"


def link_env(env: dict[str, str]) -> dict[str, str]:
    """Attribution for channel links: its own SubID, so stats split from the bot."""
    merged = {**env}
    merged["TRAVELPAYOUTS_SUBID"] = env.get("CHANNEL_SUBID", "canal")
    return merged


def with_links(fares: list[Fare], env: dict[str, str]) -> list[Fare]:
    """Give every deal a link, preferring a real affiliate one when we have it."""
    mode = env.get("CHANNEL_LINK_MODE", "affiliate").strip().lower()
    linked: list[Fare] = []
    for fare in fares:
        current = fare.booking_url or ""
        if "marker=" in current:  # already an attributed deep link from the API
            linked.append(fare)
            continue
        candidate = None
        if mode == "affiliate":
            candidate = affiliate_link(fare, env) or current or None
        elif mode == "provider":
            candidate = current or affiliate_link(fare, env)
        else:
            candidate = current or None
        linked.append(replace(fare, booking_url=candidate) if candidate != current else fare)
    return linked


def _identity(fare: Fare) -> str:
    return "|".join(
        (
            fare.provider,
            fare.origin,
            fare.destination,
            fare.departure.isoformat(),
            fare.return_date.isoformat() if fare.return_date else "",
        )
    )


def publish_once(
    api: TelegramAPI | None,
    chat_id: str | int,
    *,
    data_dir: str | Path = ".",
    env: dict[str, str] | None = None,
    origins: tuple[str, ...] | None = None,
    per_origin: int = DEFAULT_PER_ORIGIN,
    max_price: Decimal | None = None,
    dry_run: bool = False,
) -> Digest:
    """Build today's digest, skip what was already posted, and send it."""
    env = dict(env if env is not None else os.environ)
    origins = origins or origins_from_env(env)
    store = ChannelStore(Path(data_dir) / "channel.sqlite3")
    fresh: dict[str, list[Fare]] = {}

    collected = collect(origins, env=env, per_origin=per_origin * 3, max_price=max_price)
    seen = store.recently_posted()
    for origin, fares in collected.items():
        picked = with_links(
            [fare for fare in fares if _identity(fare) not in seen][:per_origin], link_env(env)
        )
        if picked:
            fresh[origin] = picked

    text = render(fresh, today=date.today())
    fares = [fare for group in fresh.values() for fare in group]
    digest = Digest(text=text, fares=fares, origins=tuple(fresh))
    if digest.empty:
        return digest
    if dry_run:
        return digest
    if api is None:
        raise RuntimeError("publishing needs a Telegram API client")
    api.send_message(chat_id, text, html=True)  # type: ignore[arg-type]
    store.mark_posted(fares)
    store.set_last_publish_date(date.today().isoformat())
    return digest


def run_daily(
    api: TelegramAPI,
    chat_id: str | int,
    *,
    data_dir: str | Path = ".",
    env: dict[str, str] | None = None,
    hour: int = 9,
    stop: threading.Event | None = None,
) -> None:
    """Publish once a day at ``hour`` (server time), forever."""
    store = ChannelStore(Path(data_dir) / "channel.sqlite3")
    stop = stop or threading.Event()
    while not stop.is_set():
        try:
            now = datetime.now()
            if now.hour >= hour and store.last_publish_date() != now.date().isoformat():
                digest = publish_once(api, chat_id, data_dir=data_dir, env=env)
                log.info("channel: %s fares published", len(digest.fares))
        except Exception:  # noqa: BLE001 - the daily loop must survive a bad day
            log.exception("channel publish failed")
        stop.wait(300)


def describe(env: dict[str, str] | None = None) -> str:
    source = env if env is not None else os.environ
    if not enabled(source):
        return "channel: off (set CHANNEL_ID to a public channel and add the bot as admin)"
    per_origin = source.get("CHANNEL_PER_ORIGIN", DEFAULT_PER_ORIGIN)
    origins = ", ".join(origins_from_env(source))
    return (
        f"channel: {source.get('CHANNEL_ID')} · origins {origins}"
        f" · hour {source.get('CHANNEL_HOUR', '9')} · per origin {per_origin}"
    )
