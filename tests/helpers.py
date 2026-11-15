"""Shared fixtures: a watch, a fare, and a config built in a temp directory."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from flightwatch.config import Config
from flightwatch.models import Fare, Watch


def make_watch(**overrides: object) -> Watch:
    defaults: dict[str, object] = {
        "name": "Rome",
        "origins": ("MAD",),
        "destinations": ("FCO",),
        "date_from": date(2027, 2, 1),
        "date_to": date(2027, 2, 28),
        "max_price": Decimal("45.00"),
        "providers": ("fake",),
        "cooldown_hours": 12.0,
        "drop_percent": 15.0,
        "max_alerts": 3,
    }
    defaults.update(overrides)
    return Watch(**defaults)  # type: ignore[arg-type]


def make_fare(**overrides: object) -> Fare:
    defaults: dict[str, object] = {
        "provider": "fake",
        "origin": "MAD",
        "destination": "FCO",
        "departure": date(2027, 2, 9),
        "price": Decimal("39.99"),
        "currency": "EUR",
        "destination_name": "Rome Fiumicino",
        "airline": "Ryanair",
        "flight_number": "FR9602",
        "departure_time": "06:00",
        "booking_url": "https://example.test/book",
    }
    defaults.update(overrides)
    return Fare(**defaults)  # type: ignore[arg-type]


def make_config(tmp_path: Path, *watches: Watch) -> Config:
    return Config(
        watches=watches or (make_watch(),),
        path=tmp_path / "config.toml",
        state_path=tmp_path / "state.sqlite3",
    )
