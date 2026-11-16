from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from flightwatch.store import Store
from tests.helpers import make_fare

NOW = datetime(2027, 1, 15, 9, 0, tzinfo=UTC)


class StoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.store = Store(Path(self._tmp.name) / "nested" / "state.sqlite3")
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self.store.close)

    def test_creates_missing_directories(self) -> None:
        self.assertTrue(self.store.path.exists())

    def test_records_and_reads_back_the_best_price(self) -> None:
        fare = make_fare(price=Decimal("42.00"))
        self.store.record_fares("Rome", [fare], now=NOW - timedelta(days=2))
        self.store.record_fares(
            "Rome", [make_fare(price=Decimal("38.50"))], now=NOW - timedelta(days=1)
        )
        best = self.store.best_price("Rome", fare)
        self.assertIsNotNone(best)
        assert best is not None
        self.assertEqual(best[0], Decimal("38.50"))

    def test_best_price_respects_the_cutoff(self) -> None:
        fare = make_fare(price=Decimal("42.00"))
        self.store.record_fares("Rome", [fare], now=NOW - timedelta(days=5))
        self.store.record_fares("Rome", [make_fare(price=Decimal("20.00"))], now=NOW)
        best = self.store.best_price("Rome", fare, before=NOW - timedelta(days=1))
        assert best is not None
        self.assertEqual(best[0], Decimal("42.00"))

    def test_alert_roundtrip_and_upsert(self) -> None:
        fare = make_fare()
        self.assertIsNone(self.store.last_alert("Rome", fare))
        self.store.record_alert("Rome", fare, now=NOW)
        first = self.store.last_alert("Rome", fare)
        assert first is not None
        self.assertEqual(first, (Decimal("39.99"), NOW))
        self.store.record_alert(
            "Rome", make_fare(price=Decimal("31.00")), now=NOW + timedelta(hours=2)
        )
        updated = self.store.last_alert("Rome", fare)
        assert updated is not None
        self.assertEqual(updated[0], Decimal("31.00"))

    def test_alerts_are_scoped_per_watch(self) -> None:
        self.store.record_alert("Rome", make_fare(), now=NOW)
        self.assertIsNone(self.store.last_alert("Lisbon", make_fare()))

    def test_history_and_summary(self) -> None:
        self.store.record_fares("Rome", [make_fare(price=Decimal("40"))], now=NOW)
        self.store.record_fares("Rome", [make_fare(price=Decimal("35"))], now=NOW)
        rows = self.store.history("Rome")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["price"], "35")
        summary = self.store.summary()
        self.assertEqual(summary[0]["samples"], 2)
        self.assertEqual(summary[0]["best_price"], 35.0)
        self.assertEqual(len(self.store.lows("Rome")), 1)

    def test_best_by_watch_keeps_the_cheapest_row_per_watch(self) -> None:
        self.store.record_fares("Rome", [make_fare(price=Decimal("40"))], now=NOW)
        self.store.record_fares("Rome", [make_fare(price=Decimal("33"))], now=NOW)
        self.store.record_fares(
            "Lisbon", [make_fare(destination="LIS", price=Decimal("60"))], now=NOW
        )
        best = self.store.best_by_watch()
        self.assertEqual(best["Rome"][0], Decimal("33"))
        self.assertEqual(best["Rome"][2], "FCO")
        self.assertEqual(best["Lisbon"][0], Decimal("60"))

    def test_runs_are_tracked(self) -> None:
        run_id = self.store.start_run(now=NOW)
        self.store.finish_run(run_id, fares_seen=12, alerts_sent=2, errors=["boom"], now=NOW)
        row = self.store._db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        assert row is not None
        self.assertEqual(row["fares_seen"], 12)
        self.assertEqual(row["alerts_sent"], 2)
        self.assertEqual(row["errors"], "boom")
        self.assertEqual(row["finished_at"], NOW.isoformat(timespec="seconds"))


if __name__ == "__main__":
    unittest.main()


class SchemaVersionTest(unittest.TestCase):
    def test_databases_record_their_version(self) -> None:
        from flightwatch.bot.storage import BotStore
        from flightwatch.publisher import ChannelStore

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root / "engine.sqlite3")
            self.assertEqual(store.schema_version(), 1)
            store.close()

            bot = BotStore(root / "bot.sqlite3")
            self.assertEqual(bot.schema_version(), 2)

            channel = ChannelStore(root / "channel.sqlite3")
            self.assertEqual(channel.schema_version(), 1)
