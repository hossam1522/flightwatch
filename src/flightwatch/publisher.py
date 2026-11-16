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
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .bot.airports import format_airport
from .bot.api import TelegramAPI
from .models import Fare, Watch, fmt_money
from .providers import PROVIDERS
from .providers.base import Provider

log = logging.getLogger(__name__)

DEFAULT_ORIGINS = ("MAD",)
DEFAULT_PER_ORIGIN = 2
DEFAULT_SLOTS = (9,)
# Leisure airports worth checking for a return trip, rotated by day so a channel
# does not repeat the same four destinations every morning.
ROUND_TRIP_CANDIDATES = (
    "FCO",
    "CIA",
    "LIS",
    "OPO",
    "RAK",
    "AGA",
    "TNG",
    "NDR",
    "PMO",
    "CTA",
    "BUD",
    "PRG",
    "VIE",
    "AMS",
    "BER",
    "KRK",
    "DUB",
    "LON",
    "MIL",
    "PAR",
)
DEFAULT_HORIZON_DAYS = 60
REPOST_DAYS = 7
DISCLAIMER = "Precios vistos hoy en la búsqueda; sujetos a disponibilidad."
AFFILIATE_NOTE = (
    "🔗 Algunos enlaces son de afiliado: si reservas, me llevo una comisión sin coste para ti."
)

SCHEMA_VERSION = 1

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


def enabled(env: Mapping[str, str] | None = None) -> bool:
    source = env if env is not None else os.environ
    return bool(source.get("CHANNEL_ID")) and source.get("CHANNEL_ENABLED", "1") != "0"


def origins_from_env(env: Mapping[str, str] | None = None) -> tuple[str, ...]:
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


def collect_round_trips(
    origins: tuple[str, ...],
    *,
    env: dict[str, str] | None = None,
    per_origin: int = DEFAULT_PER_ORIGIN,
    max_price: Decimal | None = None,
    nights: tuple[int, int] = (2, 7),
    today: date | None = None,
) -> dict[str, list[Fare]]:
    """Cheapest return trips to a rotating shortlist of leisure destinations."""
    env = dict(env if env is not None else os.environ)
    start = today or date.today()
    rotation = _rotate(ROUND_TRIP_CANDIDATES, start.toordinal())
    by_origin: dict[str, list[Fare]] = {}
    for origin in origins:
        destinations = tuple(code for code in rotation if code != origin)[: per_origin * 2]
        watch = Watch(
            name=f"channel-rt-{origin}",
            origins=(origin,),
            destinations=destinations,
            date_from=start + timedelta(days=7),
            date_to=start + timedelta(days=45),
            max_price=max_price,
            round_trip=True,
            trip_days=nights,
            providers=tuple(name for name in ("ryanair",) if name in PROVIDERS),
            market=env.get("CHANNEL_MARKET", "es-es"),
        )
        found: list[Fare] = []
        for name in watch.providers:
            provider_cls = PROVIDERS.get(name)
            if provider_cls is None or not provider_cls.available(env):
                continue
            try:
                found.extend(provider_cls(env=env).search(watch))
            except Exception as exc:  # noqa: BLE001
                log.warning("channel: %s failed for %s (round trip): %s", name, origin, exc)
        deals = _best_per_destination(found, watch)
        if deals:
            by_origin[origin] = deals[:per_origin]
    return by_origin


def _rotate(items: tuple[str, ...], seed: int) -> tuple[str, ...]:
    if not items:
        return items
    offset = seed % len(items)
    return items[offset:] + items[:offset]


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
            destination = fare.destination_name or format_airport(fare.destination)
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
    if any(
        fare.booking_url and "marker=" in fare.booking_url
        for group in by_origin.values()
        for fare in group
    ):
        lines.append(AFFILIATE_NOTE)
    return "\n".join(lines).strip()


class ChannelStore:
    """What the channel already said, so it does not say it again tomorrow."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)
            db.execute(
                "INSERT INTO meta (key, value) VALUES ('schema_version', ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(SCHEMA_VERSION),),
            )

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

    def record_slot_attempt(self, key: str, error: str, *, now: datetime | None = None) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO meta (key, value) VALUES (?, '1')"
                " ON CONFLICT(key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)",
                (f"attempts:{key}",),
            )
            db.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (f"attempt_at:{key}", (now or datetime.now()).isoformat(timespec="seconds")),
            )
            db.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (f"error:{key}", error[:300]),
            )

    def _meta(self, key: str) -> str | None:
        with self._db() as db:
            row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else None

    def slot_attempts(self, key: str) -> int:
        raw = self._meta(f"attempts:{key}")
        return int(raw) if raw and raw.isdigit() else 0

    def slot_last_attempt(self, key: str) -> datetime | None:
        raw = self._meta(f"attempt_at:{key}")
        return datetime.fromisoformat(raw) if raw else None

    def slot_error(self, key: str) -> str | None:
        return self._meta(f"error:{key}")

    def schema_version(self) -> int:
        with self._db() as db:
            row = db.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        return int(row["value"]) if row and str(row["value"]).isdigit() else 1

    def slot_done(self, key: str) -> bool:
        with self._db() as db:
            row = db.execute("SELECT value FROM meta WHERE key = ?", (f"slot:{key}",)).fetchone()
        return bool(row and row["value"] == "1")

    def mark_slot(self, key: str) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO meta (key, value) VALUES (?, '1')"
                " ON CONFLICT(key) DO UPDATE SET value = '1'",
                (f"slot:{key}",),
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
    trip: str = "one-way",
    dry_run: bool = False,
) -> Digest:
    """Build today's digest, skip what was already posted, and send it."""
    env = dict(env if env is not None else os.environ)
    origins = origins or origins_from_env(env)
    store = ChannelStore(Path(data_dir) / "channel.sqlite3")
    fresh: dict[str, list[Fare]] = {}

    if trip == "round-trip":
        collected = collect_round_trips(
            origins, env=env, per_origin=per_origin * 3, max_price=max_price
        )
    else:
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
    api.send_message(chat_id, text, html=True)
    store.mark_posted(fares)
    store.set_last_publish_date(date.today().isoformat())
    return digest


def slots_from_env(env: Mapping[str, str] | None = None) -> tuple[int, ...]:
    source = env if env is not None else os.environ
    raw = source.get("CHANNEL_SLOTS") or source.get("CHANNEL_HOUR") or "9"
    hours = []
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if chunk.isdigit() and 0 <= int(chunk) <= 23:
            hours.append(int(chunk))
    return tuple(sorted(set(hours))) or DEFAULT_SLOTS


def trip_for_slot(env: Mapping[str, str] | None, index: int) -> str:
    """Alternate one-way and return trips when the channel is set to mixed."""
    source = env if env is not None else os.environ
    mode = (source.get("CHANNEL_TRIP") or "one-way").strip().lower()
    if mode in {"round-trip", "both", "mixed"}:
        return "round-trip" if index % 2 else "one-way"
    return "one-way"


MAX_SLOT_ATTEMPTS = 3
RETRY_AFTER = timedelta(minutes=15)


def run_daily(
    api: TelegramAPI,
    chat_id: str | int,
    *,
    data_dir: str | Path = ".",
    env: dict[str, str] | None = None,
    hour: int = 9,
    stop: threading.Event | None = None,
    admin_chat: str | int | None = None,
) -> None:
    """Publish at every configured slot (server time), once each, with retries."""
    env = dict(env if env is not None else os.environ)
    store = ChannelStore(Path(data_dir) / "channel.sqlite3")
    configured = env.get("CHANNEL_SLOTS") or env.get("CHANNEL_HOUR")
    slots = slots_from_env(env) if configured else ((hour,) if 0 <= hour <= 23 else DEFAULT_SLOTS)
    stop = stop or threading.Event()
    while not stop.is_set():
        now = datetime.now()
        for index, slot in enumerate(slots):
            key = f"{now.date().isoformat()}:{slot:02d}"
            if now.hour < slot:
                continue

            def publish_slot(slot_index: int = index) -> Digest:
                return publish_once(
                    api,
                    chat_id,
                    data_dir=data_dir,
                    env=env,
                    trip=trip_for_slot(env, slot_index),
                )

            outcome = process_slot(store, key, now=now, publish=publish_slot)
            if outcome == "published":
                log.info("channel: slot %02d published", slot)
            elif outcome == "gave_up":
                _tell_admin(
                    api,
                    admin_chat,
                    f"⚠️ Franja {slot:02d} sin publicar tras {MAX_SLOT_ATTEMPTS} intentos:"
                    f" {store.slot_error(key) or 'sin detalle'}",
                )
        stop.wait(240)


def process_slot(
    store: ChannelStore, key: str, *, now: datetime, publish: Callable[[], Any]
) -> str:
    """One slot, with retries and a give-up that is reported, not silent.

    Returns ``done`` (already), ``waiting`` (retry too soon), ``published``,
    ``failed`` (will retry) or ``gave_up``.
    """
    if store.slot_done(key):
        return "done"
    attempts = store.slot_attempts(key)
    if attempts >= MAX_SLOT_ATTEMPTS:
        store.mark_slot(key)
        return "gave_up"
    last_try = store.slot_last_attempt(key)
    if last_try and now - last_try < RETRY_AFTER:
        return "waiting"
    try:
        publish()
    except Exception as exc:  # noqa: BLE001 - a bad provider is not a crash
        log.warning("channel: slot %s failed (attempt %s): %s", key, attempts + 1, exc)
        store.record_slot_attempt(key, str(exc), now=now)
        remaining = store.slot_attempts(key) < MAX_SLOT_ATTEMPTS
        if not remaining:
            store.mark_slot(key)
        return "failed" if remaining else "gave_up"
    store.mark_slot(key)
    return "published"


def _tell_admin(api: TelegramAPI | None, admin_chat: str | int | None, text: str) -> None:
    if api is None or not admin_chat:
        log.warning("channel: %s", text)
        return
    try:
        api.send_message(admin_chat, text)
    except Exception as exc:  # noqa: BLE001 - never let the alarm break the loop
        log.warning("channel: cannot tell the admin: %s", exc)


def describe(env: dict[str, str] | None = None) -> str:
    source = env if env is not None else os.environ
    if not enabled(source):
        return "channel: off (set CHANNEL_ID to a public channel and add the bot as admin)"
    per_origin = source.get("CHANNEL_PER_ORIGIN", DEFAULT_PER_ORIGIN)
    origins = ", ".join(origins_from_env(source))
    return (
        f"channel: {source.get('CHANNEL_ID')} · origins {origins}"
        f" · slots {', '.join(str(s) for s in slots_from_env(source))}"
        f" · trip {source.get('CHANNEL_TRIP', 'one-way')} · per origin {per_origin}"
    )
