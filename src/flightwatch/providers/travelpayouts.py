"""Travelpayouts / Aviasales cached fares — all airlines, free token.

Two endpoints, both cached data from Aviasales' own searches:

* ``/v2/prices/month-matrix?origin&destination&month`` — one price per calendar
  day for a route and month, with the agency that found it in ``gate``.
* ``/v1/city-directions?origin`` — the cheapest fare to ~30 destinations, which
  is what makes "anywhere" work for this provider too.

Prices are cached (found in the last days by real users), so this is a watcher
source, not a booking engine: a fare can be hours old and may already be gone.
The free tier allows 300 requests/minute per token (``X-Rate-Limit``), far more
than a watch needs.

Get a token at https://www.travelpayouts.com (Profile → API token) and export it
as ``TRAVELPAYOUTS_TOKEN``.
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
MAX_ANYWHERE = 25


class TravelpayoutsProvider(Provider):
    name: ClassVar[str] = "travelpayouts"
    summary: ClassVar[str] = (
        "Cached fares for all airlines, incl. 'anywhere' (free token, 300 req/min)."
    )
    env_vars: ClassVar[tuple[str, ...]] = ("TRAVELPAYOUTS_TOKEN",)
    requires_destination: ClassVar[bool] = False

    def search(self, watch: Watch) -> list[Fare]:
        token = self.env.get("TRAVELPAYOUTS_TOKEN")
        if not token:
            raise ProviderError("travelpayouts: TRAVELPAYOUTS_TOKEN is not set")

        fares: list[Fare] = []
        for origin in watch.origins:
            if watch.destinations:
                for destination in watch.destinations:
                    fares.extend(self._calendar(origin, destination, watch, token))
            else:
                fares.extend(self._anywhere(origin, watch, token))
        return fares

    # -- known route: per-day cache ----------------------------------------
    def _calendar(self, origin: str, destination: str, watch: Watch, token: str) -> list[Fare]:
        fares: list[Fare] = []
        for month in _months(watch.date_from, watch.date_to):
            rows = self._month_matrix(origin, destination, month, watch, token)
            if not rows:
                fares.extend(self._cheap(origin, destination, month, watch, token))
                continue
            for row in rows:
                fare = self._from_row(row, origin, destination, watch)
                if fare is not None:
                    fares.append(fare)
        return fares

    def _month_matrix(
        self, origin: str, destination: str, month: date, watch: Watch, token: str
    ) -> list[dict[str, Any]]:
        payload = self._get(
            "/v2/prices/month-matrix",
            {
                "origin": origin,
                "destination": destination,
                "month": month.isoformat(),
                "currency": watch.currency.lower(),
                "show_to_affiliates": "true",
                "token": token,
            },
        )
        rows = payload.get("data")
        if not isinstance(rows, list):
            raise ProviderError("travelpayouts: unexpected month-matrix payload")
        return [row for row in rows if isinstance(row, dict)]

    def _cheap(
        self, origin: str, destination: str, month: date, watch: Watch, token: str
    ) -> list[Fare]:
        """Fallback for routes the matrix has nothing for: the classic cheap list."""
        payload = self._get(
            "/v1/prices/cheap",
            {
                "origin": origin,
                "destination": destination,
                "depart_date": month.strftime("%Y-%m"),
                "currency": watch.currency.lower(),
                "token": token,
            },
        )
        data = payload.get("data")
        if not isinstance(data, dict):
            return []
        fares: list[Fare] = []
        for caveat in data.values():
            if not isinstance(caveat, dict):
                continue
            for item in caveat.values():
                if not isinstance(item, dict):
                    continue
                departure = _parse_datetime(item.get("departure_at"))
                price = _money(item.get("price"))
                if departure is None or price is None:
                    continue
                return_at = _parse_datetime(item.get("return_at"))
                return_date = return_at.date() if return_at else None
                if not _matches_trip_style(watch, return_date):
                    continue
                fares.append(
                    Fare(
                        provider=self.name,
                        origin=origin.upper(),
                        destination=destination.upper(),
                        departure=departure.date(),
                        return_date=return_date,
                        price=price,
                        currency=watch.currency,
                        airline=item.get("airline"),
                        flight_number=_flight_number(item),
                        departure_time=departure.strftime("%H:%M"),
                        booking_url=google_flights_url(
                            origin, destination, departure.date(), return_date
                        ),
                    )
                )
        return fares

    def _from_row(
        self, row: dict[str, Any], origin: str, destination: str, watch: Watch
    ) -> Fare | None:
        row_class = row.get("trip_class")
        if row_class not in (0, "0", None):
            return None
        try:
            departure = date.fromisoformat(str(row["depart_date"]))
        except (KeyError, ValueError):
            return None
        price = _money(row.get("value"))
        if price is None or price <= 0:
            return None
        raw_return = str(row.get("return_date") or "")[:10]
        try:
            return_date = date.fromisoformat(raw_return) if raw_return else None
        except ValueError:
            return_date = None
        if not _matches_trip_style(watch, return_date):
            return None
        gate = str(row.get("gate") or "").strip() or None
        return Fare(
            provider=self.name,
            origin=origin.upper(),
            destination=destination.upper(),
            departure=departure,
            return_date=return_date,
            price=price,
            currency=watch.currency,
            gate=gate,
            booking_url=google_flights_url(origin, destination, departure, return_date),
        )

    # -- anywhere ----------------------------------------------------------
    def _anywhere(self, origin: str, watch: Watch, token: str) -> list[Fare]:
        fares = self._anywhere_directions(origin, watch, token)
        if fares:
            return fares
        # City directions only knows the cheapest upcoming fares; the broader
        # "latest" feed covers a couple more weeks when the window is near.
        return self._anywhere_latest(origin, watch, token)

    def _anywhere_directions(self, origin: str, watch: Watch, token: str) -> list[Fare]:
        payload = self._get(
            "/v1/city-directions",
            {"origin": origin, "currency": watch.currency.lower(), "token": token},
        )
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ProviderError("travelpayouts: unexpected city-directions payload")

        fares: list[Fare] = []
        for item in data.values():
            if not isinstance(item, dict):
                continue
            destination = str(item.get("destination") or "").upper()
            departure = _parse_datetime(item.get("departure_at"))
            price = _money(item.get("price"))
            if not destination or departure is None or price is None:
                continue
            return_at = _parse_datetime(item.get("return_at"))
            return_date = return_at.date() if return_at else None
            if not _matches_trip_style(watch, return_date):
                continue
            fares.append(
                Fare(
                    provider=self.name,
                    origin=origin.upper(),
                    destination=destination,
                    departure=departure.date(),
                    return_date=return_date,
                    price=price,
                    currency=watch.currency,
                    airline=item.get("airline"),
                    flight_number=_flight_number(item),
                    departure_time=departure.strftime("%H:%M"),
                    booking_url=google_flights_url(
                        origin, destination, departure.date(), return_date
                    ),
                )
            )
        fares = [fare for fare in fares if _in_window(fare, watch)]
        fares.sort(key=lambda fare: fare.price)
        return fares[:MAX_ANYWHERE]

    def _anywhere_latest(self, origin: str, watch: Watch, token: str) -> list[Fare]:
        payload = self._get(
            "/v2/prices/latest",
            {
                "origin": origin,
                "period_type": "month",
                "page": 1,
                "limit": 100,
                "show_to_affiliates": "true",
                "sorting": "price",
                "trip_class": 0,
                "currency": watch.currency.lower(),
                "token": token,
            },
        )
        rows = payload.get("data")
        if not isinstance(rows, list):
            return []
        fares: list[Fare] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            destination = str(row.get("destination") or "").upper()
            try:
                departure = date.fromisoformat(str(row.get("depart_date")))
            except (TypeError, ValueError):
                continue
            price = _money(row.get("value"))
            if not destination or price is None:
                continue
            raw_return = str(row.get("return_date") or "")[:10]
            try:
                return_date = date.fromisoformat(raw_return) if raw_return else None
            except ValueError:
                return_date = None
            if not _matches_trip_style(watch, return_date):
                continue
            fare = Fare(
                provider=self.name,
                origin=origin.upper(),
                destination=destination,
                departure=departure,
                return_date=return_date,
                price=price,
                currency=watch.currency,
                gate=str(row.get("gate") or "").strip() or None,
                booking_url=google_flights_url(origin, destination, departure, return_date),
            )
            if _in_window(fare, watch):
                fares.append(fare)
        fares.sort(key=lambda fare: fare.price)
        return fares[:MAX_ANYWHERE]

    # -- transport ---------------------------------------------------------
    def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            payload = net.get_json(f"{BASE}{path}", params=params)
        except net.HttpError as exc:
            raise ProviderError(f"travelpayouts: {exc}") from exc
        if not isinstance(payload, dict):
            raise ProviderError(f"travelpayouts: unexpected payload from {path}")
        if payload.get("success") is False or payload.get("error"):
            raise ProviderError(f"travelpayouts: {payload.get('error') or 'request rejected'}")
        return payload


def _in_window(fare: Fare, watch: Watch) -> bool:
    """Cheap pre-filter so an anywhere search does not return next year's noise."""
    return watch.date_from <= fare.departure <= watch.date_to


def _matches_trip_style(watch: Watch, return_date: date | None) -> bool:
    """One-way watches only take one-way prices; return trips only take pairs.

    Aviasales caches mostly round trips, and a round-trip total shown to somebody
    watching a one-way would be a lie.
    """
    return return_date is not None if watch.round_trip else return_date is None


def _months(start: date, end: date, *, cap: int = MAX_MONTHS) -> list[date]:
    months: list[date] = []
    cursor = start.replace(day=1)
    while cursor <= end and len(months) < cap:
        months.append(cursor)
        cursor = (cursor + timedelta(days=32)).replace(day=1)
    return months


def _money(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None


def _flight_number(item: dict[str, Any]) -> str | None:
    airline, number = item.get("airline"), item.get("flight_number")
    if airline and number:
        return f"{airline}{number}"
    return None


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
