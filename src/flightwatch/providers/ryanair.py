"""Ryanair fares via the public ``services-api.ryanair.com`` endpoint.

No API key, no HTML scraping, no headless browser: the same JSON their own
website calls. Prices are per person, live, and include taxes. The API is
undocumented but has been stable for years; treat it as best-effort.

Endpoints used:

* ``oneWayFares``  — cheapest one-way per day, optionally "anywhere"
* ``roundTripFares`` — same for return trips, filtered by duration
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, ClassVar

from .. import net
from ..models import Fare, Watch
from .base import Provider, ProviderError, google_flights_url

log = logging.getLogger(__name__)

BASE = "https://services-api.ryanair.com/farfnd/v4"
PAGE_LIMIT = 50  # the API caps "anywhere" and one-way searches at 50 fares
ROUND_TRIP_LIMIT = 20  # roundTripFares rejects anything above 20 with HTTP 400
PAUSE_S = 0.3  # be a good citizen between route queries


class RyanairProvider(Provider):
    name: ClassVar[str] = "ryanair"
    summary: ClassVar[str] = "Live Ryanair fares, no API key required (supports 'anywhere')."

    def search(self, watch: Watch) -> list[Fare]:
        targets: tuple[str | None, ...] = watch.destinations or (None,)
        total = len(watch.origins) * len(targets)
        done = 0
        fares: list[Fare] = []
        for origin in watch.origins:
            for destination in targets:
                done += 1
                if watch.round_trip:
                    payload = self._round_trip(origin, destination, watch)
                    fares.extend(self._parse_round_trip(payload, watch, origin, destination))
                else:
                    payload = self._one_way(origin, destination, watch)
                    fares.extend(self._parse_one_way(payload, watch, origin, destination))
                if done < total:
                    time.sleep(PAUSE_S)
        return fares

    # -- queries -----------------------------------------------------------
    def _one_way(self, origin: str, destination: str | None, watch: Watch) -> Any:
        params: dict[str, Any] = {
            "departureAirportIataCode": origin,
            "outboundDepartureDateFrom": watch.date_from.isoformat(),
            "outboundDepartureDateTo": watch.date_to.isoformat(),
            "currency": watch.currency,
            "market": watch.market,
            "limit": PAGE_LIMIT,
            "offset": 0,
        }
        if destination:
            params["arrivalAirportIataCode"] = destination
        return self._get("oneWayFares", params)

    def _round_trip(self, origin: str, destination: str | None, watch: Watch) -> Any:
        low, high = watch.trip_days or (0, 30)
        inbound_from = watch.date_from + timedelta(days=low)
        inbound_to = watch.date_to + timedelta(days=high)
        params: dict[str, Any] = {
            "departureAirportIataCode": origin,
            "outboundDepartureDateFrom": watch.date_from.isoformat(),
            "outboundDepartureDateTo": watch.date_to.isoformat(),
            "inboundDepartureDateFrom": inbound_from.isoformat(),
            "inboundDepartureDateTo": inbound_to.isoformat(),
            "durationFrom": low,
            "durationTo": high,
            "currency": watch.currency,
            "market": watch.market,
            "limit": ROUND_TRIP_LIMIT,
            "offset": 0,
        }
        if destination:
            params["arrivalAirportIataCode"] = destination
        return self._get("roundTripFares", params)

    def _get(self, endpoint: str, params: dict[str, Any]) -> Any:
        try:
            payload = net.get_json(f"{BASE}/{endpoint}", params=params)
        except net.HttpError as exc:
            raise ProviderError(f"ryanair: {exc}") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("fares"), list):
            raise ProviderError(
                f"ryanair: unexpected payload from {endpoint}: {str(payload)[:160]}"
            )
        return payload

    # -- parsing -----------------------------------------------------------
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
                return_date = _parse_datetime(inbound.get("departureDate")).date()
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
