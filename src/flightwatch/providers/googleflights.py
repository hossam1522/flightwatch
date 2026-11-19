"""Google Flights fares through the RapidAPI listing (FlightPowers).

It is a third-party reseller of Google Flights results: the widest coverage of
anything here (Vueling, Iberia, easyJet, Wizz...), but with a hard quota — 50
requests a month on the free plan — so this provider carries its own 24-hour
cache and uses the cheapest-dates endpoint (one request returns a whole month).

Personal use: the data belongs to Google and the listing is not licensed for
redistribution, so `commercial_ok` is False.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any, ClassVar

from .. import net
from ..models import Fare, Watch
from .base import Provider, ProviderError

HOST = "google-flights-live-api.p.rapidapi.com"
BASE = f"https://{HOST}/api/google_flights"
MAX_ROUND_TRIP_PROBES = 2
MONTH_DAYS = 31


class GoogleFlightsProvider(Provider):
    name: ClassVar[str] = "googleflights"
    summary: ClassVar[str] = (
        "Google Flights live fares via RapidAPI: widest coverage,"
        " 50 requests/month on the free plan."
    )
    env_vars: ClassVar[tuple[str, ...]] = ("RAPIDAPI_KEY",)
    requires_destination: ClassVar[bool] = True
    license: ClassVar[str] = "unofficial"
    commercial_ok: ClassVar[bool] = False
    licence_note: ClassVar[str] = (
        "Reseller of Google Flights results. Personal use only; not licensed for redistribution."
    )
    # One sweep a day keeps a single route at ~30 requests/month.
    cache_ttl: ClassVar[float] = 86400.0

    def __init__(self, env: dict[str, str] | None = None) -> None:
        super().__init__(env=env)
        key = (self.env.get("RAPIDAPI_KEY") or "").strip()
        if not key:
            raise ProviderError("googleflights: RAPIDAPI_KEY is not set")
        self.key = key

    # -- HTTP --------------------------------------------------------------
    def _post(self, path: str, payload: dict[str, Any]) -> Any:
        data = net.post_json(
            f"{BASE}{path}",
            payload,
            headers={
                "x-rapidapi-key": self.key,
                "x-rapidapi-host": HOST,
                "Content-Type": "application/json",
            },
            attempts=1,
        )
        if data is None:
            raise ProviderError(f"googleflights: empty response from {path}")
        return data

    # -- search ------------------------------------------------------------
    def search(self, watch: Watch) -> list[Fare]:
        fares: list[Fare] = []
        for origin in watch.origins:
            for destination in watch.destinations:
                fares.extend(self._for_route(origin, destination, watch))
        return fares

    def _for_route(self, origin: str, destination: str, watch: Watch) -> list[Fare]:
        month = watch.date_from.strftime("%Y-%m")
        payload = {
            "from_airport": origin,
            "to_airport": destination,
            "month": month,
            "currency": watch.currency.upper(),
            "adults": watch.adults,
        }
        data = self._post("/cheapest_dates/v1", payload)
        days = data.get("dates") if isinstance(data, dict) else None
        if not isinstance(days, list):
            return []
        priced = [
            (str(row.get("departure_date")), Decimal(str(row.get("price"))))
            for row in days
            if isinstance(row, dict) and row.get("departure_date") and row.get("price") is not None
        ]
        window = [(day, price) for day, price in priced if _in_window(day, watch)]
        if not window:
            return []
        if not watch.round_trip:
            return [
                Fare(
                    provider=self.name,
                    origin=origin,
                    destination=destination,
                    departure=date.fromisoformat(day),
                    price=price,
                    currency=watch.currency,
                    booking_url=_dates_link(origin, destination, day, watch.currency),
                )
                for day, price in window
            ]
        return self._round_trips(origin, destination, watch, window)

    def _round_trips(
        self,
        origin: str,
        destination: str,
        watch: Watch,
        window: list[tuple[str, Decimal]],
    ) -> list[Fare]:
        nights = (watch.trip_days[0] + watch.trip_days[1]) // 2 if watch.trip_days else 3
        cheapest = sorted(window, key=lambda item: item[1])[:MAX_ROUND_TRIP_PROBES]
        fares: list[Fare] = []
        for day, _estimated in cheapest:
            departure = date.fromisoformat(day)
            back = departure + timedelta(days=nights)
            payload = {
                "from_airport": origin,
                "to_airport": destination,
                "departure_date": departure.isoformat(),
                "return_date": back.isoformat(),
                "currency": watch.currency.upper(),
                "adults": watch.adults,
            }
            try:
                offers = self._post("/roundtrip/v1", payload)
            except ProviderError:
                continue
            if not isinstance(offers, list) or not offers:
                continue
            best = min(
                (offer for offer in offers if offer.get("total_price_as_number") is not None),
                key=lambda offer: float(offer["total_price_as_number"]),
                default=None,
            )
            if best is None:
                continue
            fares.append(
                Fare(
                    provider=self.name,
                    origin=origin,
                    destination=destination,
                    departure=departure,
                    return_date=back,
                    price=Decimal(str(best["total_price_as_number"])).quantize(Decimal("0.01")),
                    currency=watch.currency,
                    airline=best.get("airline"),
                    gate=None,
                    booking_url=best.get("buy_link")
                    or _dates_link(origin, destination, departure.isoformat(), watch.currency),
                )
            )
        return fares


def _in_window(day: str, watch: Watch) -> bool:
    try:
        value = date.fromisoformat(day)
    except ValueError:
        return False
    return watch.date_from <= value <= watch.date_to


def _dates_link(origin: str, destination: str, day: str, currency: str) -> str:
    return (
        "https://www.google.com/travel/flights?q="
        f"Flights+from+{origin}+to+{destination}+on+{day}&curr={currency.lower()}"
    )
