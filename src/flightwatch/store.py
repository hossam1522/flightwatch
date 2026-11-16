"""SQLite-backed memory: price history and per-itinerary alert bookkeeping.

The watcher runs unattended, so its most important job after fetching is *not
repeating itself*. Two tables carry that:

* ``fares``  — every itinerary that matched a watch, with a timestamp. This is
  what lets an alert say "lowest price in 21 days".
* ``alerts`` — one row per itinerary ever announced. The primary key is the
  itinerary identity, so "have I told the user about this flight?" is a lookup,
  not a heuristic.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from .models import Fare

SCHEMA_VERSION = 1

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fares (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    watch       TEXT NOT NULL,
    provider    TEXT NOT NULL,
    origin      TEXT NOT NULL,
    destination TEXT NOT NULL,
    departure   TEXT NOT NULL,
    return_date TEXT NOT NULL,
    currency    TEXT NOT NULL,
    price       TEXT NOT NULL,
    airline     TEXT,
    flight_number TEXT,
    seen_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS fares_identity
    ON fares(watch, provider, origin, destination, departure, return_date, seen_at);
CREATE INDEX IF NOT EXISTS fares_watch_seen ON fares(watch, seen_at);

CREATE TABLE IF NOT EXISTS alerts (
    watch       TEXT NOT NULL,
    provider    TEXT NOT NULL,
    origin      TEXT NOT NULL,
    destination TEXT NOT NULL,
    departure   TEXT NOT NULL,
    return_date TEXT NOT NULL,
    currency    TEXT NOT NULL,
    price       TEXT NOT NULL,
    notified_at TEXT NOT NULL,
    PRIMARY KEY (watch, provider, origin, destination, departure, return_date)
);

CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    fares_seen  INTEGER NOT NULL DEFAULT 0,
    alerts_sent INTEGER NOT NULL DEFAULT 0,
    errors      TEXT NOT NULL DEFAULT ''
);
"""


def utcnow() -> datetime:
    return datetime.now(UTC)


class Store:
    """Thin, explicit wrapper over one SQLite file. Not thread-safe by design."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        self._db.execute(
            "INSERT INTO meta (key, value) VALUES ('schema_version', ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(SCHEMA_VERSION),),
        )
        self._db.commit()

    def schema_version(self) -> int:
        row = self._db.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        return int(row["value"]) if row and str(row["value"]).isdigit() else 1

    # -- lifecycle ---------------------------------------------------------
    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- fares -------------------------------------------------------------
    def record_fares(self, watch: str, fares: list[Fare], *, now: datetime | None = None) -> None:
        stamp = (now or utcnow()).isoformat(timespec="seconds")
        rows = [
            (
                watch,
                fare.provider,
                fare.origin,
                fare.destination,
                fare.departure.isoformat(),
                fare.return_date.isoformat() if fare.return_date else "",
                fare.currency.upper(),
                str(fare.price),
                fare.airline,
                fare.flight_number,
                stamp,
            )
            for fare in fares
        ]
        if rows:
            self._db.executemany(
                "INSERT INTO fares (watch, provider, origin, destination, departure, return_date,"
                " currency, price, airline, flight_number, seen_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            self._db.commit()

    def best_price(
        self, watch: str, fare: Fare, *, before: datetime | None = None
    ) -> tuple[Decimal, datetime] | None:
        """Cheapest price ever seen for this exact itinerary (optionally up to ``before``)."""
        identity, params = _identity(watch, fare)
        sql = f"SELECT price, seen_at FROM fares WHERE {identity}"
        if before is not None:
            sql += " AND seen_at < ?"
            params.append(before.isoformat(timespec="seconds"))
        sql += " ORDER BY CAST(price AS REAL) ASC LIMIT 1"
        row = self._db.execute(sql, params).fetchone()
        return _price_row(row)

    # -- alerts ------------------------------------------------------------
    def last_alert(self, watch: str, fare: Fare) -> tuple[Decimal, datetime] | None:
        identity, params = _identity(watch, fare)
        row = self._db.execute(
            f"SELECT price, notified_at FROM alerts WHERE {identity}", params
        ).fetchone()
        if row is None:
            return None
        return Decimal(row["price"]), datetime.fromisoformat(row["notified_at"])

    def record_alert(self, watch: str, fare: Fare, *, now: datetime | None = None) -> None:
        self._db.execute(
            "INSERT INTO alerts (watch, provider, origin, destination, departure, return_date,"
            " currency, price, notified_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(watch, provider, origin, destination, departure, return_date)"
            " DO UPDATE SET price = excluded.price, notified_at = excluded.notified_at",
            (
                watch,
                fare.provider,
                fare.origin,
                fare.destination,
                fare.departure.isoformat(),
                fare.return_date.isoformat() if fare.return_date else "",
                fare.currency.upper(),
                str(fare.price),
                (now or utcnow()).isoformat(timespec="seconds"),
            ),
        )
        self._db.commit()

    # -- reporting ---------------------------------------------------------
    def stats_by_watch(self) -> dict[str, tuple[Decimal, int, datetime | None]]:
        """Cheapest price seen, how many times, and when — one row per watch."""
        rows = self._db.execute(
            "SELECT watch, MIN(CAST(price AS REAL)) AS cheapest, COUNT(*) AS seen,"
            " MAX(seen_at) AS last FROM fares GROUP BY watch"
        ).fetchall()
        return {
            str(row["watch"]): (
                Decimal(f"{row['cheapest']:.2f}"),
                int(row["seen"]),
                datetime.fromisoformat(row["last"]).replace(tzinfo=None) if row["last"] else None,
            )
            for row in rows
            if row["cheapest"] is not None
        }

    def last_alert_by_watch(self) -> dict[str, datetime]:
        rows = self._db.execute(
            "SELECT watch, MAX(notified_at) AS last FROM alerts GROUP BY watch"
        ).fetchall()
        return {
            str(row["watch"]): datetime.fromisoformat(row["last"]).replace(tzinfo=None)
            for row in rows
            if row["last"]
        }

    def history(self, watch: str | None = None, *, limit: int = 20) -> list[sqlite3.Row]:
        sql = (
            "SELECT watch, provider, origin, destination, departure, return_date, currency,"
            " price, seen_at FROM fares"
        )
        params: list[object] = []
        if watch:
            sql += " WHERE watch = ?"
            params.append(watch)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        return list(self._db.execute(sql, params))

    def lows(self, watch: str | None = None, *, limit: int = 10) -> list[sqlite3.Row]:
        """Cheapest itineraries per route, all time — the "what did I miss?" view."""
        sql = (
            "SELECT watch, provider, origin, destination, departure, return_date, currency,"
            " MIN(CAST(price AS REAL)) AS best_price, COUNT(*) AS samples"
            " FROM fares"
        )
        params: list[object] = []
        if watch:
            sql += " WHERE watch = ?"
            params.append(watch)
        sql += (
            " GROUP BY watch, provider, origin, destination, departure, return_date"
            " ORDER BY best_price ASC LIMIT ?"
        )
        params.append(limit)
        return list(self._db.execute(sql, params))

    def best_by_watch(self) -> dict[str, tuple[Decimal, date, str]]:
        """Cheapest fare ever recorded per watch: watch → (price, departure, destination)."""
        rows = self._db.execute(
            "SELECT watch, price, departure, destination FROM ("
            "  SELECT watch, price, departure, destination,"
            "         ROW_NUMBER() OVER (PARTITION BY watch ORDER BY CAST(price AS REAL)) AS rn"
            "  FROM fares"
            ") WHERE rn = 1"
        )
        return {
            row["watch"]: (
                Decimal(row["price"]),
                date.fromisoformat(row["departure"]),
                row["destination"],
            )
            for row in rows
        }

    def summary(self) -> list[sqlite3.Row]:
        return list(
            self._db.execute(
                "SELECT watch, COUNT(*) AS samples, MIN(seen_at) AS first_seen,"
                " MAX(seen_at) AS last_seen, MIN(CAST(price AS REAL)) AS best_price"
                " FROM fares GROUP BY watch ORDER BY watch"
            )
        )

    # -- runs --------------------------------------------------------------
    def start_run(self, *, now: datetime | None = None) -> int:
        cursor = self._db.execute(
            "INSERT INTO runs (started_at) VALUES (?)",
            ((now or utcnow()).isoformat(timespec="seconds"),),
        )
        self._db.commit()
        return int(cursor.lastrowid or 0)

    def finish_run(
        self,
        run_id: int,
        *,
        fares_seen: int,
        alerts_sent: int,
        errors: list[str],
        now: datetime | None = None,
    ) -> None:
        self._db.execute(
            "UPDATE runs SET finished_at = ?, fares_seen = ?, alerts_sent = ?,"
            " errors = ? WHERE id = ?",
            (
                (now or utcnow()).isoformat(timespec="seconds"),
                fares_seen,
                alerts_sent,
                "\n".join(errors)[:4000],
                run_id,
            ),
        )
        self._db.commit()


def _identity(watch: str, fare: Fare) -> tuple[str, list[object]]:
    return (
        "watch = ? AND provider = ? AND origin = ? AND destination = ?"
        " AND departure = ? AND return_date = ? AND currency = ?",
        [
            watch,
            fare.provider,
            fare.origin,
            fare.destination,
            fare.departure.isoformat(),
            fare.return_date.isoformat() if fare.return_date else "",
            fare.currency.upper(),
        ],
    )


def _price_row(row: sqlite3.Row | None) -> tuple[Decimal, datetime] | None:
    if row is None:
        return None
    return Decimal(row["price"]), datetime.fromisoformat(row["seen_at"])
