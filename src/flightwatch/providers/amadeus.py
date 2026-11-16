"""Amadeus Self-Service flight offers — GDS-grade fares, free test tier.

Amadeus mixes airlines, so it is the closest thing here to a real metasearch
result set. Two caveats worth knowing before you point it at a watch:

* It needs an Amadeus account — set ``AMADEUS_CLIENT_ID`` and
  ``AMADEUS_CLIENT_SECRET``. Self-Service signups closed in July 2026, so for a
  new setup use Travelpayouts instead; this provider is kept for keys that
  already exist.
* Its API takes fixed dates, not ranges. This provider therefore samples up to
  ``SAMPLE_DATES`` departure dates across the watch window instead of asking for
  every day, which keeps the free monthly quota usable.

Status: implemented and unit-tested against recorded payloads; the live calls
need your own credentials, so CI does not exercise them.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.parse
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar

from .. import net
from ..models import Fare, Watch
from .base import Provider, ProviderError, google_flights_url

log = logging.getLogger(__name__)

DEFAULT_HOST = "https://test.travel.api.amadeus.com"
SAMPLE_DATES = 3
MAX_OFFERS = 10


class AmadeusProvider(Provider):
    name: ClassVar[str] = "amadeus"
    summary: ClassVar[str] = (
        "Legacy: Amadeus closed Self-Service signups in July 2026; works with existing keys."
    )
    env_vars: ClassVar[tuple[str, ...]] = ("AMADEUS_CLIENT_ID", "AMADEUS_CLIENT_SECRET")
    requires_destination: ClassVar[bool] = True

    def __init__(self, env: Any = None) -> None:
        super().__init__(env)
        self._token: str | None = None
        self._expires_at = 0.0

    def search(self, watch: Watch) -> list[Fare]:
        self._require_destinations(watch)
        host = self.env.get("AMADEUS_HOST", DEFAULT_HOST).rstrip("/")
        token = self._access_token(host)
        fares: list[Fare] = []
        for origin in watch.origins:
            for destination in watch.destinations:
                for departure in _sample_dates(watch):
                    payload = self._offers(host, token, origin, destination, departure, watch)
                    fares.extend(self._parse(payload, origin, destination, watch))
        return fares

    # -- auth --------------------------------------------------------------
    def _access_token(self, host: str) -> str:
        if self._token and time.time() < self._expires_at - 30:
            return self._token
        client_id = self.env.get("AMADEUS_CLIENT_ID")
        client_secret = self.env.get("AMADEUS_CLIENT_SECRET")
        if not (client_id and client_secret):
            raise ProviderError("amadeus: AMADEUS_CLIENT_ID / AMADEUS_CLIENT_SECRET are not set")
        body = urllib.parse.urlencode(
            {
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
            }
        ).encode()
        try:
            raw, _ = net.request(
                "POST",
                f"{host}/v1/security/oauth2/token",
                data=body,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        except net.HttpError as exc:
            raise ProviderError(f"amadeus: token request failed ({exc})") from exc
        try:
            payload = json.loads(raw)
            self._token = str(payload["access_token"])
            self._expires_at = time.time() + float(payload.get("expires_in", 1799))
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise ProviderError(f"amadeus: unexpected token payload ({exc})") from exc
        return self._token

    # -- search ------------------------------------------------------------
    def _offers(
        self,
        host: str,
        token: str,
        origin: str,
        destination: str,
        departure: date,
        watch: Watch,
    ) -> Any:
        params: dict[str, Any] = {
            "originLocationCode": origin,
            "destinationLocationCode": destination,
            "departureDate": departure.isoformat(),
            "adults": watch.adults,
            "currencyCode": watch.currency,
            "max": MAX_OFFERS,
            "nonStop": "false",
        }
        if watch.round_trip and watch.trip_days:
            params["returnDate"] = (departure + timedelta(days=watch.trip_days[0])).isoformat()
        try:
            payload = net.get_json(
                f"{host}/v2/shopping/flight-offers",
                params=params,
                headers={"Authorization": f"Bearer {token}"},
            )
        except net.HttpError as exc:
            if exc.status == 401:
                self._token = None
            raise ProviderError(f"amadeus: {exc}") from exc
        return payload

    def _parse(self, payload: Any, origin: str, destination: str, watch: Watch) -> list[Fare]:
        offers = (payload or {}).get("data") if isinstance(payload, dict) else None
        if not isinstance(offers, list):
            return []
        fares: list[Fare] = []
        for offer in offers:
            fare = self._build(offer, origin, destination, watch)
            if fare is not None:
                fares.append(fare)
        return fares

    def _build(self, offer: Any, origin: str, destination: str, watch: Watch) -> Fare | None:
        if not isinstance(offer, dict):
            return None
        try:
            itineraries = offer["itineraries"]
            outbound = itineraries[0]["segments"][0]
            departure = datetime.fromisoformat(outbound["departure"]["at"])
            price = Decimal(str(offer["price"]["grandTotal"])).quantize(Decimal("0.01"))
            currency = offer["price"].get("currency", watch.currency)
            return_date: date | None = None
            if len(itineraries) > 1:
                inbound_segments = itineraries[1]["segments"]
                return_date = datetime.fromisoformat(inbound_segments[-1]["departure"]["at"]).date()
        except (KeyError, IndexError, TypeError, ValueError, InvalidOperation) as exc:
            log.debug("amadeus: skipping malformed offer: %s", exc)
            return None
        return Fare(
            provider=self.name,
            origin=str(outbound.get("departure", {}).get("iataCode", origin)).upper(),
            destination=str(outbound.get("arrival", {}).get("iataCode", destination)).upper(),
            departure=departure.date(),
            return_date=return_date,
            price=price,
            currency=str(currency).upper(),
            airline=outbound.get("carrierCode"),
            flight_number=outbound.get("number")
            and f"{outbound.get('carrierCode')}{outbound['number']}",
            departure_time=departure.strftime("%H:%M"),
            booking_url=google_flights_url(origin, destination, departure.date(), return_date),
        )


def _sample_dates(watch: Watch, count: int = SAMPLE_DATES) -> list[date]:
    """Spread a few departure dates across the window instead of querying every day."""
    span = (watch.date_to - watch.date_from).days
    if span < 0:
        return []
    if span == 0:
        return [watch.date_from]
    step = max(span // max(count - 1, 1), 1)
    dates = [watch.date_from + timedelta(days=step * i) for i in range(count)]
    seen: list[date] = []
    for value in dates:
        if value <= watch.date_to and value not in seen:
            seen.append(value)
    return seen
