"""Travelpayouts (Aviasales) cached fares — all airlines, free token.

Get a token at https://www.travelpayouts.com/developers/api and export it as
``TRAVELPAYOUTS_TOKEN``. The free tier serves cached prices (hours to a couple
of days old), which is fine for watching and useless for a last-minute booking —
that trade-off is why it is a second provider, not the first one.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar

from .. import net
from ..models import Fare, Watch
from .base import Provider, ProviderError, google_flights_url

log = logging.getLogger(__name__)

BASE = "https://api.travelpayouts.com"
MAX_MONTHS = 6


class TravelpayoutsProvider(Provider):
    name: ClassVar[str] = "travelpayouts"
    summary: ClassVar[str] = "Cached fares for all airlines (free Travelpayouts token required)."
    env_vars: ClassVar[tuple[str, ...]] = ("TRAVELPAYOUTS_TOKEN",)
    requires_destination: ClassVar[bool] = True

    def search(self, watch: Watch) -> list[Fare]:
        token = self.env.get("TRAVELPAYOUTS_TOKEN")
        if not token:
            raise ProviderError("travelpayouts: TRAVELPAYOUTS_TOKEN is not set")
        self._require_destinations(watch)

        fares: list[Fare] = []
        for origin in watch.origins:
            for destination in watch.destinations:
                for month in _months(watch.date_from, watch.date_to):
                    data = self._cheap(origin, destination, month, watch, token)
                    fares.extend(self._parse(data, origin, watch))
        return fares

    def _cheap(self, origin: str, destination: str, month: date, watch: Watch, token: str) -> Any:
        try:
            payload = net.get_json(
                f"{BASE}/v1/prices/cheap",
                params={
                    "origin": origin,
                    "destination": destination,
                    "depart_date": month.strftime("%Y-%m"),
                    "currency": watch.currency.lower(),
                    "token": token,
                },
            )
        except net.HttpError as exc:
            raise ProviderError(f"travelpayouts: {exc}") from exc
        if not isinstance(payload, dict):
            raise ProviderError("travelpayouts: unexpected payload")
        if payload.get("success") is False:
            raise ProviderError(f"travelpayouts: {payload.get('error') or 'request rejected'}")
        return payload.get("data") or {}

    def _parse(self, data: Any, origin: str, watch: Watch) -> list[Fare]:
        if not isinstance(data, dict):
            return []
        fares: list[Fare] = []
        for destination_code, bucket in data.items():
            if not isinstance(bucket, dict):
                continue
            for item in bucket.values():
                fare = self._build(item, origin, str(destination_code).upper(), watch)
                if fare is not None:
                    fares.append(fare)
        return fares

    def _build(self, item: Any, origin: str, destination: str, watch: Watch) -> Fare | None:
        if not isinstance(item, dict):
            return None
        departure = _parse_datetime(item.get("departure_at"))
        if departure is None:
            return None
        try:
            price = Decimal(str(item["price"])).quantize(Decimal("0.01"))
        except (KeyError, InvalidOperation, ValueError):
            return None
        return_fare = _parse_datetime(item.get("return_at"))
        return_date = return_fare.date() if return_fare else None
        return Fare(
            provider=self.name,
            origin=origin.upper(),
            destination=destination.upper(),
            departure=departure.date(),
            return_date=return_date,
            price=price,
            currency=watch.currency,
            airline=item.get("airline"),
            flight_number=item.get("flight_number"),
            departure_time=departure.strftime("%H:%M"),
            booking_url=google_flights_url(origin, destination, departure.date(), return_date),
        )


def _months(start: date, end: date) -> list[date]:
    """First day of every month touched by the window, capped for politeness."""
    months: list[date] = []
    cursor = start.replace(day=1)
    while cursor <= end and len(months) < MAX_MONTHS:
        months.append(cursor)
        cursor = (cursor + timedelta(days=32)).replace(day=1)
    return months


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
