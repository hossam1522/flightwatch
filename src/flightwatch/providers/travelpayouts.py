"""Travelpayouts / Aviasales cached fares — all airlines, free token.

What this source is: Aviasales' own cache of fares its users found in the last
few days, across airlines and agencies. Prices carry the agency that found them
(``gate``: Kiwi.com, Clickavia, Tickets…) and, in the v3 endpoints, an affiliate
deep link that can be attributed with your partner ``marker``.

Endpoints used:

* ``/aviasales/v3/grouped_prices`` — cheapest fare per departure date for a
  route and month, with an affiliate link. One request per month.
* ``/v2/prices/month-matrix`` — fallback when grouped prices is empty; one price
  per day, with the agency but no link.
* ``/v1/prices/cheap`` — last-resort fallback for thin routes.
* ``/v1/city-directions`` and ``/v2/prices/latest`` — "anywhere" searches,
  which only know upcoming dates because that is all the cache holds.

Rate limit: 300 requests/minute per token (``X-Rate-Limit``). A run with a
handful of watches uses one to six.

Token: https://www.travelpayouts.com → profile → API token, exported as
``TRAVELPAYOUTS_TOKEN``. Optional: ``TRAVELPAYOUTS_MARKER`` (partner marker,
required to attribute links and monetise) and ``TRAVELPAYOUTS_BASE`` (the
Aviasales domain for your market, default https://www.aviasales.com).
"""

from __future__ import annotations

import logging
import urllib.parse
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar

from .. import net
from ..models import Fare, Watch
from .base import Provider, ProviderError, google_flights_url

log = logging.getLogger(__name__)

BASE = "https://api.travelpayouts.com"
DEFAULT_LINK_BASE = "https://www.aviasales.com"
MAX_MONTHS = 6
MAX_ANYWHERE = 25


class TravelpayoutsProvider(Provider):
    name: ClassVar[str] = "travelpayouts"
    summary: ClassVar[str] = (
        "Cached fares for all airlines, incl. 'anywhere' (free token, 300 req/min)."
    )
    env_vars: ClassVar[tuple[str, ...]] = ("TRAVELPAYOUTS_TOKEN",)
    requires_destination: ClassVar[bool] = False
    supports_open_jaw: ClassVar[bool] = True
    license: ClassVar[str] = "official"
    commercial_ok: ClassVar[bool] = True
    licence_note: ClassVar[str] = (
        "Travelpayouts affiliate programme: allowed commercially. Add TRAVELPAYOUTS_MARKER "
        "so the deep links are attributed to you."
    )

    def __init__(self, env: Any = None) -> None:
        super().__init__(env)
        self._link_base = self.env.get("TRAVELPAYOUTS_BASE", DEFAULT_LINK_BASE).rstrip("/")
        self._attribution = _attribution(self.env)

    def search(self, watch: Watch) -> list[Fare]:
        token = self.env.get("TRAVELPAYOUTS_TOKEN")
        if not token:
            raise ProviderError("travelpayouts: TRAVELPAYOUTS_TOKEN is not set")

        fares: list[Fare] = []
        for origin in watch.origins:
            if watch.destinations:
                for destination in watch.destinations:
                    if watch.return_from:
                        fares.extend(self._open_jaw(origin, destination, watch, token))
                    else:
                        fares.extend(self._calendar(origin, destination, watch, token))
            else:
                fares.extend(self._anywhere(origin, watch, token))
        return fares

    # -- known route -------------------------------------------------------
    def _calendar(self, origin: str, destination: str, watch: Watch, token: str) -> list[Fare]:
        fares: list[Fare] = []
        for month in _months(watch.date_from, watch.date_to):
            found = self._grouped(origin, destination, month, watch, token)
            if not found:
                found = self._month_matrix(origin, destination, month, watch, token)
            if not found:
                found = self._cheap(origin, destination, month, watch, token)
            found.extend(self._prices_for_dates(origin, destination, month, watch, token))
            fares.extend(found)
        return fares

    def _grouped(
        self, origin: str, destination: str, month: date, watch: Watch, token: str
    ) -> list[Fare]:
        payload = self._get(
            "/aviasales/v3/grouped_prices",
            {
                "origin": origin,
                "destination": destination,
                "departure_at": month.strftime("%Y-%m"),
                "one_way": "true" if not watch.round_trip else "false",
                "currency": watch.currency.lower(),
                "token": token,
            },
        )
        data = payload.get("data")
        if not isinstance(data, dict):
            return []
        fares: list[Fare] = []
        for day, item in data.items():
            if not isinstance(item, dict):
                continue
            fare = self._fare_from(item, origin, destination, watch, fallback_day=day)
            if fare is not None:
                fares.append(fare)
        return fares

    def _prices_for_dates(
        self, origin: str, destination: str, month: date, watch: Watch, token: str
    ) -> list[Fare]:
        """Second opinion per route: includes connections and paginates 100 at a time.

        `grouped_prices` returns the cheapest of each day; this endpoint returns
        individual offers, so a cheap itinerary with a stop shows up even when the
        direct flight of that day is expensive.
        """
        payload = self._get(
            "/aviasales/v3/prices_for_dates",
            {
                "origin": origin,
                "destination": destination,
                "departure_at": month.strftime("%Y-%m"),
                "one_way": "true" if not watch.round_trip else "false",
                "currency": watch.currency.lower(),
                "sorting": "price",
                "direct": "false",
                "limit": 100,
                "page": 1,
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
            fare = self._fare_from(row, origin, destination, watch)
            if fare is not None and _in_window(fare, watch):
                fares.append(fare)
        return fares

    def _month_matrix(
        self, origin: str, destination: str, month: date, watch: Watch, token: str
    ) -> list[Fare]:
        payload = self._get(
            "/v2/prices/month-matrix",
            {
                "origin": origin,
                "destination": destination,
                "month": month.isoformat(),
                "one_way": "true" if not watch.round_trip else "false",
                "currency": watch.currency.lower(),
                "show_to_affiliates": "true",
                "token": token,
            },
        )
        rows = payload.get("data")
        if not isinstance(rows, list):
            raise ProviderError("travelpayouts: unexpected month-matrix payload")
        fares: list[Fare] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            fare = self._fare_from(row, origin, destination, watch, value_key="value")
            if fare is not None:
                fares.append(fare)
        return fares

    def _cheap(
        self, origin: str, destination: str, month: date, watch: Watch, token: str
    ) -> list[Fare]:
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
        for bucket in data.values():
            if not isinstance(bucket, dict):
                continue
            for item in bucket.values():
                if isinstance(item, dict):
                    fare = self._fare_from(item, origin, destination, watch)
                    if fare is not None:
                        fares.append(fare)
        return fares

    def _fare_from(
        self,
        item: dict[str, Any],
        origin: str,
        destination: str,
        watch: Watch,
        *,
        fallback_day: str | None = None,
        value_key: str = "price",
    ) -> Fare | None:
        """One cached fare, whichever endpoint produced it."""
        if item.get("trip_class") not in (0, "0", None):
            return None
        # Two schemas: v3/cheap use `departure_at`/`return_at` (datetimes),
        # month-matrix uses `depart_date`/`return_date` (plain dates).
        departure = _parse_datetime(item.get("departure_at")) or _parse_date(
            item.get("depart_date")
        )
        if departure is None and fallback_day:
            departure = _parse_date(fallback_day)
        if departure is None:
            return None
        price = _money(item.get(value_key))
        if price is None or price <= 0:
            return None
        return_at = _parse_datetime(item.get("return_at")) or _parse_date(item.get("return_date"))
        return_date = return_at.date() if isinstance(return_at, datetime) else return_at
        if not _matches_trip_style(watch, return_date):
            return None
        return Fare(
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
            gate=str(item.get("gate") or "").strip() or None,
            booking_url=self._link(
                item.get("link"), origin, destination, departure.date(), return_date
            ),
        )

    def _link(
        self,
        link: Any,
        origin: str,
        destination: str,
        departure: date,
        return_date: date | None,
    ) -> str:
        """Affiliate deep link when the API offers one, Google Flights otherwise."""
        if isinstance(link, str) and link.strip():
            url = link.strip()
            if url.startswith("/"):
                url = f"{self._link_base}{url}"
            if self._attribution:
                separator = "&" if "?" in url else "?"
                url = f"{url}{separator}marker={urllib.parse.quote(self._attribution)}"
            return url
        return google_flights_url(origin, destination, departure, return_date)

    def _open_jaw(self, origin: str, destination: str, watch: Watch, token: str) -> list[Fare]:
        """Out to A and back from B: two one-way searches, paired by trip length."""
        cheapest = replace(
            watch,
            round_trip=False,
            return_from=None,
            destinations=(destination,),
            origins=(origin,),
        )
        outbound = self._calendar(origin, destination, cheapest, token)
        back_watch = replace(
            cheapest,
            origins=(watch.return_from or "",),
            destinations=(origin,),
        )
        inbound = self._calendar(watch.return_from or "", origin, back_watch, token)

        low, high = watch.trip_days or (0, 30)
        paired: list[Fare] = []
        for out in outbound:
            options = [
                back for back in inbound if low <= (back.departure - out.departure).days <= high
            ]
            if not options:
                continue
            back = min(options, key=lambda fare: fare.price)
            paired.append(
                replace(
                    out,
                    price=out.price + back.price,
                    return_date=back.departure,
                    return_origin=back.origin,
                    booking_url=out.booking_url,
                )
            )
        return paired

    # -- anywhere ----------------------------------------------------------
    def _anywhere(self, origin: str, watch: Watch, token: str) -> list[Fare]:
        fares = self._anywhere_directions(origin, watch, token)
        if fares:
            return fares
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
            if not destination:
                continue
            fare = self._fare_from(item, origin, destination, watch)
            if fare is not None and _in_window(fare, watch):
                fares.append(fare)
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
            if not destination:
                continue
            fare = self._fare_from(row, origin, destination, watch, value_key="value")
            if fare is not None and _in_window(fare, watch):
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


def _attribution(env: Any) -> str:
    """``marker`` param: the Partner ID, optionally with a SubID for reporting.

    Travelpayouts calls the Partner ID "marker" and lets you append ``.subid``
    to split statistics per surface (bot, channel, web). SubIDs may only contain
    letters, digits and underscores.
    """
    partner = str(env.get("TRAVELPAYOUTS_MARKER") or "").strip()
    subid = str(env.get("TRAVELPAYOUTS_SUBID") or "").strip().lower()
    if subid:
        subid = "".join(ch for ch in subid if ch.isalnum() or ch == "_")[:64]
    if not partner:
        return ""
    return f"{partner}.{subid}" if subid else partner


def _matches_trip_style(watch: Watch, return_date: date | None) -> bool:
    """One-way watches only take one-way prices; return trips only take pairs.

    Aviasales caches mostly round trips, and a round-trip total shown to somebody
    watching a one-way would be a lie.
    """
    return return_date is not None if watch.round_trip else return_date is None


def _in_window(fare: Fare, watch: Watch) -> bool:
    """Cheap pre-filter so an anywhere search does not return next year's noise."""
    return watch.date_from <= fare.departure <= watch.date_to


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


def _parse_date(value: Any) -> datetime | None:
    """Parse ``2027-02-01`` (and tolerates a datetime string) into a date."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        return datetime.fromisoformat(text[:19])
    except ValueError:
        return None


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
