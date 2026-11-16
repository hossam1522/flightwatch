"""Ryanair fares via the public ``services-api.ryanair.com`` endpoints.

Two different queries, because the API offers two different things:

* ``…/cheapestPerDay`` — for a known route: one fare per calendar day, so a
  watch for "any day in February" actually sees all 28 days instead of the
  handful of fares the list endpoint decides to return.
* ``…/oneWayFares`` / ``…/roundTripFares`` — for "anywhere": the cheapest 50
  fares over a window. That endpoint is also the fallback when a route has no
  calendar data for the window.

No key, no HTML scraping, no browser: the same JSON their website calls.
Prices are per person and include taxes. The API is undocumented but stable;
treat it as best-effort.

Endpoints used:

* ``oneWayFares/{o}/{d}/cheapestPerDay``  — per-day one-way prices
* ``roundTripFares/{o}/{d}/cheapestPerDay`` — per-day prices for each leg
* ``oneWayFares`` / ``roundTripFares`` — cheapest-N list, incl. "anywhere"
"""

from __future__ import annotations

import calendar as _calendar
import logging
import time
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, ClassVar

from .. import net
from ..models import Fare, Watch
from .base import Provider, ProviderError, google_flights_url

log = logging.getLogger(__name__)

BASE = "https://services-api.ryanair.com/farfnd/v4"
PAGE_LIMIT = 50  # "anywhere" and one-way list searches cap at 50 fares
ROUND_TRIP_LIMIT = 20  # roundTripFares rejects anything above 20 with HTTP 400
MAX_MONTHS = 6
PAUSE_S = 0.3  # be a good citizen between requests


class RyanairProvider(Provider):
    name: ClassVar[str] = "ryanair"
    summary: ClassVar[str] = "Live Ryanair fares, no API key required (supports 'anywhere')."
    supports_open_jaw: ClassVar[bool] = True
    license: ClassVar[str] = "unofficial"
    commercial_ok: ClassVar[bool] = False
    licence_note: ClassVar[str] = (
        "Public endpoint used by ryanair.com. No licence for commercial redistribution: "
        "personal use only, keep the polling interval sane."
    )

    def __init__(self, env: Any = None) -> None:
        super().__init__(env)
        self._requests = 0

    def search(self, watch: Watch) -> list[Fare]:
        if watch.return_from:
            return self._open_jaw(watch)
        fares: list[Fare] = []
        for origin in watch.origins:
            if watch.destinations:
                for destination in watch.destinations:
                    found = self._calendar(origin, destination, watch)
                    if not found:
                        log.debug(
                            "ryanair: no calendar data for %s-%s, using the list endpoint",
                            origin,
                            destination,
                        )
                        found = self._list_search(origin, destination, watch)
                    fares.extend(found)
            else:
                fares.extend(self._list_search(origin, None, watch))
        return fares

    # -- open-jaw: out to A, back from B ----------------------------------
    def _open_jaw(self, watch: Watch) -> list[Fare]:
        """Two one-way calendars paired by the trip window.

        Ryanair prices each leg separately, so an open-jaw trip is the sum of the
        cheapest outbound on a day and the cheapest return from another airport
        inside `trip_days`.
        """
        cache: dict[tuple[str, str], list[Fare]] = {}
        fares: list[Fare] = []
        for origin in watch.origins:
            for destination in watch.destinations:
                outbound = self._one_way_legs(origin, destination, watch, cache)
                inbound = self._one_way_legs(watch.return_from or "", origin, watch, cache)
                fares.extend(_pair_open_jaw(outbound, inbound, watch))
        return fares

    def _one_way_legs(
        self, origin: str, destination: str, watch: Watch, cache: dict[tuple[str, str], list[Fare]]
    ) -> list[Fare]:
        key = (origin.upper(), destination.upper())
        if key in cache:
            return cache[key]
        clone = replace(
            watch,
            origins=(origin,),
            destinations=(destination,),
            round_trip=False,
            return_from=None,
            trip_days=None,
        )
        legs = self._calendar(origin, destination, clone)
        if not legs:
            legs = self._list_search(origin, destination, clone)
        cache[key] = legs
        return legs

    # -- per-day calendar --------------------------------------------------
    def _calendar(self, origin: str, destination: str, watch: Watch) -> list[Fare]:
        """One request per month; every day of the month comes back priced."""
        fares: list[Fare] = []
        for month in _months(watch.date_from, watch.date_to):
            if watch.round_trip:
                fares.extend(self._round_trip_month(origin, destination, month, watch))
            else:
                payload = self._get(
                    f"oneWayFares/{origin}/{destination}/cheapestPerDay",
                    {
                        "outboundMonthOfDate": month.isoformat(),
                        "currency": watch.currency,
                        "market": watch.market,
                    },
                )
                fares.extend(self._leg(payload.get("outbound"), origin, destination, watch))
        return fares

    def _round_trip_month(
        self, origin: str, destination: str, month: date, watch: Watch
    ) -> list[Fare]:
        low, high = watch.trip_days or (0, 30)
        params = {
            "outboundMonthOfDate": month.isoformat(),
            "inboundMonthOfDate": month.isoformat(),
            "durationFrom": low,
            "durationTo": high,
            "currency": watch.currency,
            "market": watch.market,
        }
        payload = self._get(f"roundTripFares/{origin}/{destination}/cheapestPerDay", params)

        inbound = self._leg(payload.get("inbound"), destination, origin, watch)
        if _needs_next_month(watch, month, high):
            # Trips that start near the end of the month return in the next one.
            following = _shift_month(month, 1)
            extra = self._get(
                f"roundTripFares/{origin}/{destination}/cheapestPerDay",
                {**params, "inboundMonthOfDate": following.isoformat()},
            )
            inbound.extend(self._leg(extra.get("inbound"), destination, origin, watch))

        outbound = self._leg(payload.get("outbound"), origin, destination, watch)
        return _pair_legs(outbound, inbound, watch)

    def _leg(self, node: Any, origin: str, destination: str, watch: Watch) -> list[Fare]:
        """Turn one leg's per-day list into fares."""
        fares: list[Fare] = []
        for item in (node or {}).get("fares", []) if isinstance(node, dict) else []:
            if not isinstance(item, dict) or item.get("soldOut") or item.get("unavailable"):
                continue
            departure = _parse_datetime(item.get("departureDate"))
            price = _price(item)
            if departure is None or price is None or price <= 0:
                continue
            fares.append(
                Fare(
                    provider=self.name,
                    origin=origin.upper(),
                    destination=destination.upper(),
                    departure=departure.date(),
                    price=price,
                    currency=(item.get("price") or {}).get("currencyCode") or watch.currency,
                    airline="Ryanair",
                    departure_time=departure.strftime("%H:%M"),
                    booking_url=google_flights_url(origin, destination, departure.date(), None),
                )
            )
        return fares

    # -- cheapest-N list (anywhere + fallback) -----------------------------
    def _list_search(self, origin: str, destination: str | None, watch: Watch) -> list[Fare]:
        if watch.round_trip:
            payload = self._get(
                "roundTripFares",
                {
                    **_list_params(origin, destination, watch),
                    "inboundDepartureDateFrom": (
                        watch.date_from + timedelta(days=(watch.trip_days or (0, 30))[0])
                    ).isoformat(),
                    "inboundDepartureDateTo": (
                        watch.date_to + timedelta(days=(watch.trip_days or (0, 30))[1])
                    ).isoformat(),
                    "durationFrom": (watch.trip_days or (0, 30))[0],
                    "durationTo": (watch.trip_days or (0, 30))[1],
                    "limit": ROUND_TRIP_LIMIT,
                },
            )
            return self._parse_round_trip(payload, watch, origin, destination)
        payload = self._get(
            "oneWayFares", {**_list_params(origin, destination, watch), "limit": PAGE_LIMIT}
        )
        return self._parse_one_way(payload, watch, origin, destination)

    def _get(self, path: str, params: dict[str, Any]) -> Any:
        if self._requests:
            time.sleep(PAUSE_S)
        self._requests += 1
        try:
            payload = net.get_json(f"{BASE}/{path}", params=params)
        except net.HttpError as exc:
            raise ProviderError(f"ryanair: {exc}") from exc
        if not isinstance(payload, dict):
            raise ProviderError(f"ryanair: unexpected payload from {path}: {str(payload)[:160]}")
        if "fares" not in payload and not isinstance(payload.get("outbound"), dict):
            raise ProviderError(f"ryanair: unexpected payload from {path}: {str(payload)[:160]}")
        return payload

    # -- parsing: list payloads -------------------------------------------
    def _parse_one_way(
        self, payload: dict[str, Any], watch: Watch, origin: str, destination: str | None
    ) -> list[Fare]:
        fares: list[Fare] = []
        for item in payload.get("fares", []):
            outbound = item.get("outbound") or {}
            fare = self._build(outbound, None, None, watch, origin, destination)
            if fare is not None:
                fares.append(fare)
        return fares

    def _parse_round_trip(
        self, payload: dict[str, Any], watch: Watch, origin: str, destination: str | None
    ) -> list[Fare]:
        fares: list[Fare] = []
        for item in payload.get("fares", []):
            outbound = item.get("outbound") or {}
            inbound = item.get("inbound")
            fare = self._build(outbound, inbound, item.get("summary"), watch, origin, destination)
            if fare is not None:
                fares.append(fare)
        return fares

    def _build(
        self,
        outbound: dict[str, Any],
        inbound: dict[str, Any] | None,
        summary: dict[str, Any] | None,
        watch: Watch,
        origin: str,
        destination: str | None,
    ) -> Fare | None:
        try:
            departure = _parse_datetime(outbound.get("departureDate"))
            dep_airport = outbound.get("departureAirport") or {}
            arr_airport = outbound.get("arrivalAirport") or {}
            # `summary.price` is the round-trip total; the legs carry one-way prices.
            price = _price(summary or {}) or _price(outbound)
            return_date: date | None = None
            if inbound:
                inbound_at = _parse_datetime(inbound.get("departureDate"))
                return_date = inbound_at.date() if inbound_at else None
            if price is None or departure is None:
                return None
            fare = Fare(
                provider=self.name,
                origin=(dep_airport.get("iataCode") or origin).upper(),
                destination=(arr_airport.get("iataCode") or destination or "").upper(),
                departure=departure.date(),
                return_date=return_date,
                price=price,
                currency=(summary or outbound).get("price", {}).get("currencyCode")
                or watch.currency,
                destination_name=arr_airport.get("name"),
                airline="Ryanair",
                flight_number=outbound.get("flightNumber"),
                departure_time=departure.strftime("%H:%M"),
                booking_url=google_flights_url(
                    dep_airport.get("iataCode") or origin,
                    arr_airport.get("iataCode") or destination or "",
                    departure.date(),
                    return_date,
                ),
            )
        except (AttributeError, TypeError, ValueError) as exc:
            log.debug("ryanair: skipping malformed fare: %s", exc)
            return None
        if fare.price <= 0 or not fare.destination:
            return None
        return fare


def _list_params(origin: str, destination: str | None, watch: Watch) -> dict[str, Any]:
    params: dict[str, Any] = {
        "departureAirportIataCode": origin,
        "outboundDepartureDateFrom": watch.date_from.isoformat(),
        "outboundDepartureDateTo": watch.date_to.isoformat(),
        "currency": watch.currency,
        "market": watch.market,
        "offset": 0,
    }
    if destination:
        params["arrivalAirportIataCode"] = destination
    return params


def _pair_open_jaw(outbound: list[Fare], inbound: list[Fare], watch: Watch) -> list[Fare]:
    """Cheapest return per outbound day, keeping the return airport from the watch."""
    low, high = watch.trip_days or (0, 30)
    paired: list[Fare] = []
    for out in outbound:
        options = [back for back in inbound if low <= (back.departure - out.departure).days <= high]
        if not options:
            continue
        back = min(options, key=lambda fare: fare.price)
        paired.append(
            replace(
                out,
                price=out.price + back.price,
                return_date=back.departure,
                return_origin=back.origin,
                booking_url=google_flights_url(out.origin, out.destination, out.departure, None),
            )
        )
    return paired


def _pair_legs(outbound: list[Fare], inbound: list[Fare], watch: Watch) -> list[Fare]:
    """Cheapest return trip per departure day: the calendar gives each leg separately."""
    low, high = watch.trip_days or (0, 30)
    paired: list[Fare] = []
    for out in outbound:
        options = [back for back in inbound if low <= (back.departure - out.departure).days <= high]
        if not options:
            continue
        back = min(options, key=lambda fare: fare.price)
        paired.append(
            replace(
                out,
                price=out.price + back.price,
                return_date=back.departure,
                booking_url=google_flights_url(
                    out.origin, out.destination, out.departure, back.departure
                ),
            )
        )
    return paired


def _months(start: date, end: date, *, cap: int = MAX_MONTHS) -> list[date]:
    months: list[date] = []
    cursor = start.replace(day=1)
    while cursor <= end and len(months) < cap:
        months.append(cursor)
        cursor = _shift_month(cursor, 1)
    return months


def _shift_month(value: date, offset: int) -> date:
    index = value.year * 12 + (value.month - 1) + offset
    return date(index // 12, index % 12 + 1, 1)


def _needs_next_month(watch: Watch, month: date, duration_high: int) -> bool:
    """True when a trip starting at the end of this month returns after it."""
    last_day = date(month.year, month.month, _calendar.monthrange(month.year, month.month)[1])
    return min(watch.date_to, last_day) + timedelta(days=duration_high) > last_day


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _price(node: dict[str, Any]) -> Decimal | None:
    price = (node.get("price") or {}).get("value")
    if price is None:
        return None
    try:
        return Decimal(str(price)).quantize(Decimal("0.01"))
    except (ArithmeticError, ValueError):
        return None
