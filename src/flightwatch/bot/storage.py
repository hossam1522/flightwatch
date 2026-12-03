"""Persistence for the bot: who is talking, and what they asked for.

Subscriptions live in one small database. Fare history and alert bookkeeping
stay in the engine's own :class:`~flightwatch.store.Store`, one file per chat:
that way the watch names inside alerts are the human ones, and two users
watching the same route never share dedupe state.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from ..models import Watch

log = logging.getLogger(__name__)

SCHEMA = """
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS users (
    chat_id          INTEGER PRIMARY KEY,
    username         TEXT,
    first_name       TEXT,
    created_at       TEXT NOT NULL,
    last_seen_at     TEXT NOT NULL,
    last_run_at      TEXT,
    interval_minutes INTEGER
);

CREATE TABLE IF NOT EXISTS shares (
    token      TEXT PRIMARY KEY,
    spec       TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS watches (
    chat_id    INTEGER NOT NULL,
    watch_id   TEXT NOT NULL,
    spec       TEXT NOT NULL,
    active     INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    PRIMARY KEY (chat_id, watch_id)
);
"""

DEFAULT_INTERVAL_MINUTES = 120
SCHEMA_VERSION = 3


def _version(db: sqlite3.Connection) -> int:
    row = db.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    return int(row["value"]) if row and str(row["value"]).isdigit() else 1


def _stamp(db: sqlite3.Connection, version: int) -> None:
    db.execute(
        "INSERT INTO meta (key, value) VALUES ('schema_version', ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(version),),
    )


def _migrate_users_source(db: sqlite3.Connection) -> None:
    """v2: referral source on users, added after the first databases existed."""
    columns = {row["name"] for row in db.execute("PRAGMA table_info(users)")}
    if "source" not in columns:
        db.execute("ALTER TABLE users ADD COLUMN source TEXT")


def _migrate_watches_googleflights_web(db: sqlite3.Connection) -> None:
    """v3: append googleflights_web to every stored watch's providers if missing."""
    rows = db.execute("SELECT chat_id, watch_id, spec FROM watches").fetchall()
    for row in rows:
        data = json.loads(row["spec"])
        providers = list(data.get("providers") or ["ryanair"])
        if "googleflights_web" not in providers:
            providers.append("googleflights_web")
            data["providers"] = providers
            db.execute(
                "UPDATE watches SET spec = ? WHERE chat_id = ? AND watch_id = ?",
                (json.dumps(data, ensure_ascii=False), row["chat_id"], row["watch_id"]),
            )


MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {
    2: _migrate_users_source,
    3: _migrate_watches_googleflights_web,
}


@dataclass(frozen=True, slots=True)
class StoredWatch:
    chat_id: int
    watch_id: str
    watch: Watch
    active: bool

    @property
    def label(self) -> str:
        return self.watch.name


def utcnow() -> datetime:
    return datetime.now(UTC)


class BotStore:
    """One connection per call: the bot serves updates and the scheduler in
    separate threads, and SQLite connections are not shareable across them."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)
            current = _version(db)
            for version in sorted(MIGRATIONS):
                if current < version:
                    log.info("bot schema: migrating to v%s", version)
                    MIGRATIONS[version](db)
            _stamp(db, SCHEMA_VERSION)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        """One short-lived connection per operation, committed and closed."""
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    # -- users -------------------------------------------------------------
    def touch_user(
        self,
        chat_id: int,
        *,
        username: str | None = None,
        first_name: str | None = None,
        source: str | None = None,
    ) -> None:
        now = utcnow().isoformat(timespec="seconds")
        clean = (source or "").strip().lower()[:32] or None
        with self._db() as db:
            db.execute(
                "INSERT INTO users (chat_id, username, first_name, created_at, last_seen_at,"
                " source) VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(chat_id) DO UPDATE SET username = excluded.username,"
                " first_name = excluded.first_name, last_seen_at = excluded.last_seen_at,"
                " source = COALESCE(users.source, excluded.source)",
                (chat_id, username, first_name, now, now, clean),
            )

    def chats(self) -> list[int]:
        with self._db() as db:
            return [int(row["chat_id"]) for row in db.execute("SELECT chat_id FROM users")]

    def interval(self, chat_id: int) -> int:
        with self._db() as db:
            row = db.execute(
                "SELECT COALESCE(interval_minutes, ?) AS minutes FROM users WHERE chat_id = ?",
                (DEFAULT_INTERVAL_MINUTES, chat_id),
            ).fetchone()
        return int(row["minutes"]) if row else DEFAULT_INTERVAL_MINUTES

    def set_interval(self, chat_id: int, minutes: int) -> None:
        with self._db() as db:
            db.execute(
                "UPDATE users SET interval_minutes = ? WHERE chat_id = ?", (minutes, chat_id)
            )

    def due_chats(self, *, now: datetime | None = None) -> list[int]:
        """Chats whose next check is due, honouring each chat's own interval."""
        current = now or utcnow()
        with self._db() as db:
            rows = db.execute(
                "SELECT chat_id, last_run_at, COALESCE(interval_minutes, ?) AS minutes FROM users",
                (DEFAULT_INTERVAL_MINUTES,),
            ).fetchall()
        due: list[int] = []
        for row in rows:
            last = row["last_run_at"]
            if not last:
                due.append(int(row["chat_id"]))
                continue
            last_at = datetime.fromisoformat(last)
            if last_at.tzinfo is None:
                last_at = last_at.replace(tzinfo=UTC)
            if current - last_at >= timedelta(minutes=int(row["minutes"])):
                due.append(int(row["chat_id"]))
        return due

    def mark_run(self, chat_id: int, *, now: datetime | None = None) -> None:
        with self._db() as db:
            db.execute(
                "UPDATE users SET last_run_at = ? WHERE chat_id = ?",
                ((now or utcnow()).isoformat(timespec="seconds"), chat_id),
            )

    def last_run(self, chat_id: int) -> datetime | None:
        with self._db() as db:
            row = db.execute(
                "SELECT last_run_at FROM users WHERE chat_id = ?", (chat_id,)
            ).fetchone()
        if row is None or not row["last_run_at"]:
            return None
        value = datetime.fromisoformat(row["last_run_at"])
        return value if value.tzinfo else value.replace(tzinfo=UTC)

    # -- watches -----------------------------------------------------------
    def add_share(self, token: str, watch: Watch) -> None:
        with self._db() as db:
            db.execute(
                "INSERT OR REPLACE INTO shares (token, spec, created_at) VALUES (?, ?, ?)",
                (token, json.dumps(_to_spec(watch)), utcnow().isoformat(timespec="seconds")),
            )

    def share(self, token: str) -> Watch | None:
        with self._db() as db:
            row = db.execute("SELECT spec FROM shares WHERE token = ?", (token,)).fetchone()
        return _from_spec(str(row["spec"])) if row else None

    def schema_version(self) -> int:
        raw = self.get_meta("schema_version")
        return int(raw) if raw and raw.isdigit() else 1

    def get_meta(self, key: str) -> str | None:
        with self._db() as db:
            row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def add_watch(self, chat_id: int, watch: Watch) -> str:
        with self._db() as db:
            rows = db.execute(
                "SELECT watch_id FROM watches WHERE chat_id = ?", (chat_id,)
            ).fetchall()
        numbers = [int(row["watch_id"][1:]) for row in rows if row["watch_id"][1:].isdigit()]
        watch_id = f"w{max(numbers, default=0) + 1}"
        now = utcnow().isoformat(timespec="seconds")
        with self._db() as db:
            # A chat with a watch is a chat the scheduler must consider, even if
            # the subscription was created by something other than a message.
            db.execute(
                "INSERT OR IGNORE INTO users (chat_id, created_at, last_seen_at) VALUES (?, ?, ?)",
                (chat_id, now, now),
            )
            db.execute(
                "INSERT INTO watches (chat_id, watch_id, spec, active, created_at)"
                " VALUES (?, ?, ?, 1, ?)",
                (chat_id, watch_id, json.dumps(_to_spec(watch), ensure_ascii=False), now),
            )
        return watch_id

    def watches(self, chat_id: int, *, active_only: bool = False) -> list[StoredWatch]:
        sql = "SELECT watch_id, spec, active FROM watches WHERE chat_id = ?"
        if active_only:
            sql += " AND active = 1"
        sql += " ORDER BY rowid"
        with self._db() as db:
            rows = db.execute(sql, (chat_id,)).fetchall()
        return [
            StoredWatch(
                chat_id=chat_id,
                watch_id=row["watch_id"],
                watch=_from_spec(row["spec"]),
                active=bool(row["active"]),
            )
            for row in rows
        ]

    def get(self, chat_id: int, watch_id: str) -> StoredWatch | None:
        with self._db() as db:
            row = db.execute(
                "SELECT spec, active FROM watches WHERE chat_id = ? AND watch_id = ?",
                (chat_id, watch_id),
            ).fetchone()
        if row is None:
            return None
        return StoredWatch(
            chat_id=chat_id,
            watch_id=watch_id,
            watch=_from_spec(row["spec"]),
            active=bool(row["active"]),
        )

    def get_by_index(self, chat_id: int, index: int) -> StoredWatch | None:
        watches = self.watches(chat_id)
        if 1 <= index <= len(watches):
            return watches[index - 1]
        return None

    def update_watch(self, chat_id: int, watch_id: str, watch: Watch) -> bool:
        with self._db() as db:
            cursor = db.execute(
                "UPDATE watches SET spec = ? WHERE chat_id = ? AND watch_id = ?",
                (json.dumps(_to_spec(watch), ensure_ascii=False), chat_id, watch_id),
            )
            return cursor.rowcount > 0

    def set_active(self, chat_id: int, watch_id: str, active: bool) -> bool:
        with self._db() as db:
            cursor = db.execute(
                "UPDATE watches SET active = ? WHERE chat_id = ? AND watch_id = ?",
                (1 if active else 0, chat_id, watch_id),
            )
            return cursor.rowcount > 0

    def delete(self, chat_id: int, watch_id: str) -> bool:
        with self._db() as db:
            cursor = db.execute(
                "DELETE FROM watches WHERE chat_id = ? AND watch_id = ?", (chat_id, watch_id)
            )
            return cursor.rowcount > 0

    def delete_user(self, chat_id: int) -> None:
        """Erase the user and every subscription: the GDPR "forget me" path."""
        with self._db() as db:
            db.execute("DELETE FROM watches WHERE chat_id = ?", (chat_id,))
            db.execute("DELETE FROM users WHERE chat_id = ?", (chat_id,))

    # -- per-chat fare database -------------------------------------------
    def chat_db(self, chat_id: int) -> Path:
        directory = self.path.parent / "chats"
        directory.mkdir(parents=True, exist_ok=True)
        return directory / f"{chat_id}.sqlite3"

    def sources(self) -> list[tuple[str, int]]:
        """Users grouped by where they came from (`/start <source>`), biggest first."""
        with self._db() as db:
            rows = db.execute(
                "SELECT COALESCE(source, 'directo') AS source, COUNT(*) AS n"
                " FROM users GROUP BY COALESCE(source, 'directo') ORDER BY n DESC"
            ).fetchall()
        return [(str(row["source"]), int(row["n"])) for row in rows]

    def counts(self) -> dict[str, int]:
        with self._db() as db:
            users = db.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
            watches = db.execute("SELECT COUNT(*) AS n FROM watches WHERE active = 1").fetchone()[
                "n"
            ]
        return {"users": int(users), "watches": int(watches)}


def _to_spec(watch: Watch) -> dict[str, object]:
    return {
        "name": watch.name,
        "origins": list(watch.origins),
        "destinations": list(watch.destinations),
        "date_from": watch.date_from.isoformat(),
        "date_to": watch.date_to.isoformat(),
        "max_price": str(watch.max_price) if watch.max_price is not None else None,
        "currency": watch.currency,
        "round_trip": watch.round_trip,
        "trip_days": list(watch.trip_days) if watch.trip_days else None,
        "providers": list(watch.providers),
        "cooldown_hours": watch.cooldown_hours,
        "drop_percent": watch.drop_percent,
        "max_alerts": watch.max_alerts,
        "market": watch.market,
        "adults": watch.adults,
        "return_from": watch.return_from,
        "destination_country": watch.destination_country,
        "depart_weekdays": list(watch.depart_weekdays) if watch.depart_weekdays else None,
        "legs": list(watch.legs) if watch.legs else None,
        "leg_stay_days": watch.leg_stay_days,
    }


def _from_spec(spec: str) -> Watch:
    data = json.loads(spec)
    from datetime import date as _date

    return Watch(
        name=str(data["name"]),
        origins=tuple(data["origins"]),
        destinations=tuple(data["destinations"]),
        date_from=_date.fromisoformat(data["date_from"]),
        date_to=_date.fromisoformat(data["date_to"]),
        max_price=Decimal(data["max_price"]) if data.get("max_price") else None,
        currency=str(data.get("currency", "EUR")),
        round_trip=bool(data.get("round_trip", False)),
        trip_days=tuple(data["trip_days"]) if data.get("trip_days") else None,
        providers=tuple(data.get("providers") or ("ryanair",)),
        cooldown_hours=float(data.get("cooldown_hours", 12)),
        drop_percent=float(data.get("drop_percent", 15)),
        max_alerts=int(data.get("max_alerts", 3)),
        market=str(data.get("market", "es-es")),
        adults=int(data.get("adults", 1)),
        return_from=data.get("return_from") or None,
        destination_country=data.get("destination_country") or None,
        depart_weekdays=tuple(data["depart_weekdays"]) if data.get("depart_weekdays") else None,
        legs=tuple(data["legs"]) if data.get("legs") else None,
        leg_stay_days=int(data.get("leg_stay_days", 2)),
    )
