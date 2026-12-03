"""Google Flights fares via direct HTML scraping of the public search page.

No API key or third-party wrapper is needed: we encode the query into the
base64 protobuf ``?tfs=`` parameter, fetch the search page with a consent
cookie, and extract the itinerary rows embedded in the ``ds:1`` script tag.

Because each request pulls a full ~2.5 MB HTML page for a single departure
date, this provider samples the watch window every ``GFWEB_SAMPLE_STEP`` days,
caps requests per run via ``GFWEB_MAX_REQUESTS``, pauses politely between
calls, and sets a 12-hour cache TTL. Personal use only.
"""

from __future__ import annotations

import base64
import json
import logging
import random
import re
import time
from collections.abc import Mapping
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, ClassVar

from .. import net
from ..models import Fare, Watch
from .base import Provider, ProviderError, google_flights_url

log = logging.getLogger(__name__)

SEARCH_URL = "https://www.google.com/travel/flights/search"
DEFAULT_SAMPLE_STEP = 3
DEFAULT_MAX_REQUESTS = 12
REQUEST_TIMEOUT = 45.0

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Cookie": "CONSENT=YES+cb.20240101-00-p0.en+FX+410",
    "Accept-Language": "en-US,en;q=0.9",
}

_DS1_RE = re.compile(r'<script[^>]*class="ds:1"[^>]*>(.*?)</script>', re.S)


def _sleep(seconds: float) -> None:
    """Pause between requests; isolated at module level so tests can patch it."""
    time.sleep(seconds)


# -- protobuf tfs encoder --------------------------------------------------
def _varint(value: int) -> bytes:
    if value < 0:
        raise ValueError(f"varint requires a non-negative integer, got {value}")
    out = bytearray()
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _tag(field: int, wire_type: int) -> bytes:
    return _varint((field << 3) | wire_type)


def _ld(field: int, payload: bytes) -> bytes:
    return _tag(field, 2) + _varint(len(payload)) + payload


def _airport(iata: str) -> bytes:
    return _ld(2, iata.upper().encode("utf-8"))


def _flight_data(origin: str, destination: str, departure: date) -> bytes:
    return (
        _ld(2, departure.isoformat().encode("utf-8"))
        + _ld(13, _airport(origin))
        + _ld(14, _airport(destination))
    )


def encode_tfs(legs: list[tuple[str, str, date]], *, adults: int = 1, seat: int = 1) -> str:
    """Encode flight legs into Google Flights' base64 ``tfs`` protobuf parameter."""
    parts = [_ld(3, _flight_data(origin, destination, dep)) for origin, destination, dep in legs]
    # Proto3 packs repeated enum field 8 (passengers) as length-delimited varints.
    passenger_bytes = b"".join(_varint(1) for _ in range(max(1, adults)))
    parts.append(_ld(8, passenger_bytes))
    parts.append(_tag(9, 0) + _varint(seat))
    trip = 1 if len(legs) > 1 else 2  # ROUND_TRIP=1, ONE_WAY=2
    parts.append(_tag(19, 0) + _varint(trip))
    return base64.b64encode(b"".join(parts)).decode("ascii")


# -- provider --------------------------------------------------------------
class GoogleFlightsWebProvider(Provider):
    """Free Google Flights provider backed by public HTML result pages."""

    name: ClassVar[str] = "googleflights_web"
    summary: ClassVar[str] = (
        "Google Flights web scraper (free, no key): samples dates across the window."
    )
    requires_destination: ClassVar[bool] = True
    license: ClassVar[str] = "unofficial"
    commercial_ok: ClassVar[bool] = False
    licence_note: ClassVar[str] = (
        "Scrapes the public Google Flights result page. Personal use only;"
        " not licensed for redistribution."
    )
    cache_ttl: ClassVar[float] = 43200.0

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        super().__init__(env=env)
        self.sample_step = _int_env(self.env, "GFWEB_SAMPLE_STEP", DEFAULT_SAMPLE_STEP, minimum=1)
        self.max_requests = _int_env(
            self.env, "GFWEB_MAX_REQUESTS", DEFAULT_MAX_REQUESTS, minimum=1
        )

    def search(self, watch: Watch) -> list[Fare]:
        self._require_destinations(watch)
        dates = self._sample_dates(watch)
        if not dates:
            return []

        nights = (watch.trip_days[0] + watch.trip_days[1]) // 2 if watch.trip_days else 3
        currency = watch.currency.upper()
        queries: list[tuple[str, str, date, date | None]] = [
            (
                origin,
                destination,
                departure,
                departure + timedelta(days=nights) if watch.round_trip else None,
            )
            for origin in watch.origins
            for destination in watch.destinations
            for departure in dates
        ]

        fares: list[Fare] = []
        errors: list[ProviderError] = []
        for index, (origin, destination, departure, return_date) in enumerate(queries):
            if index >= self.max_requests:
                log.info(
                    "googleflights_web: reached GFWEB_MAX_REQUESTS=%d; truncating search (%d/%d)",
                    self.max_requests,
                    index,
                    len(queries),
                )
                break
            if index > 0:
                _sleep(random.uniform(1.5, 3.0))
            try:
                html = self._fetch(
                    origin, destination, departure, return_date, currency, watch.adults
                )
                fares.extend(
                    self._parse(html, origin, destination, departure, return_date, currency)
                )
            except ProviderError as exc:
                # One bad date (consent page, 429, reflowed markup) must not throw
                # away the fares the other sampled dates did return.
                log.debug("googleflights_web: %s; continuing", exc)
                errors.append(exc)

        if errors and not fares:
            raise errors[0]  # every request failed: the engine should log a real error
        return _dedupe_and_sort(fares)

    def _sample_dates(self, watch: Watch) -> list[date]:
        span = (watch.date_to - watch.date_from).days
        if span < 0:
            return []
        allowed = set(watch.depart_weekdays) if watch.depart_weekdays else None
        candidates: list[date] = []
        for offset in range(span + 1):
            day = watch.date_from + timedelta(days=offset)
            if allowed is None or day.weekday() in allowed:
                candidates.append(day)
        return candidates[:: self.sample_step]

    def _fetch(
        self,
        origin: str,
        destination: str,
        departure: date,
        return_date: date | None,
        currency: str,
        adults: int,
    ) -> str:
        legs = [(origin, destination, departure)]
        if return_date is not None:
            legs.append((destination, origin, return_date))
        tfs = encode_tfs(legs, adults=adults)
        try:
            return net.get_text(
                SEARCH_URL,
                params={"tfs": tfs, "hl": "en", "curr": currency},
                headers=HEADERS,
                timeout=REQUEST_TIMEOUT,
                attempts=1,
            )
        except net.HttpError as exc:
            raise ProviderError(f"googleflights_web: {exc}") from exc

    def _parse(
        self,
        html: str,
        origin: str,
        destination: str,
        departure: date,
        return_date: date | None,
        currency: str,
    ) -> list[Fare]:
        match = _DS1_RE.search(html)
        if match is None:
            if "ConsentUi" in html:
                raise ProviderError("googleflights_web: blocked by Google consent page (ConsentUi)")
            raise ProviderError("googleflights_web: result script (ds:1) not found in page")

        raw = match.group(1)
        if "data:" not in raw:
            raise ProviderError("googleflights_web: result script contains no data payload")
        after_data = raw.split("data:", 1)[1].lstrip()
        try:
            payload, _ = json.JSONDecoder().raw_decode(after_data)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"googleflights_web: invalid JSON in ds:1: {exc}") from exc

        if (
            not isinstance(payload, list)
            or len(payload) <= 3
            or not isinstance(payload[3], list)
            or not payload[3]
        ):
            return []
        rows = payload[3][0]
        if not isinstance(rows, list):
            return []

        fares: list[Fare] = []
        for row in rows:
            fare = _parse_row(row, origin, destination, departure, return_date, currency, self.name)
            if fare is not None:
                fares.append(fare)
        return fares


# -- helpers ---------------------------------------------------------------
def _int_env(env: Mapping[str, str], key: str, default: int, *, minimum: int) -> int:
    raw = (env.get(key) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, value)


def _parse_date_tuple(raw: Any) -> date | None:
    if not isinstance(raw, (list, tuple)) or len(raw) < 3:
        return None
    year, month, day = raw[0], raw[1], raw[2]
    if any(isinstance(part, bool) or not isinstance(part, int) for part in (year, month, day)):
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _format_time(raw: Any) -> str | None:
    if not isinstance(raw, (list, tuple)):
        return None
    hour = raw[0] if len(raw) > 0 and raw[0] is not None else 0
    minute = raw[1] if len(raw) > 1 and raw[1] is not None else 0
    if isinstance(hour, bool) or isinstance(minute, bool):
        return None
    if not isinstance(hour, int) or not isinstance(minute, int):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return f"{hour:02d}:{minute:02d}"


def _parse_row(
    row: Any,
    origin: str,
    destination: str,
    queried_departure: date,
    return_date: date | None,
    currency: str,
    provider_name: str,
) -> Fare | None:
    try:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            return None
        flight, pricing = row[0], row[1]
        if not isinstance(flight, (list, tuple)) or len(flight) < 3:
            return None
        if not isinstance(pricing, (list, tuple)) or not pricing:
            return None
        price_block = pricing[0]
        if not isinstance(price_block, (list, tuple)) or len(price_block) < 2:
            return None
        raw_price = price_block[1]
        if raw_price is None or isinstance(raw_price, bool):
            return None
        price = Decimal(str(raw_price))
        if price <= 0:
            return None

        segments = flight[2]
        if not isinstance(segments, (list, tuple)) or not segments:
            return None
        first_seg = segments[0]
        if not isinstance(first_seg, (list, tuple)):
            return None

        dep_date = (
            _parse_date_tuple(first_seg[20] if len(first_seg) > 20 else None) or queried_departure
        )
        dep_time = _format_time(first_seg[8] if len(first_seg) > 8 else None)

        airline_names = (
            flight[1] if len(flight) > 1 and isinstance(flight[1], (list, tuple)) else ()
        )
        clean_names = [
            name.strip() for name in airline_names if isinstance(name, str) and name.strip()
        ]
        if clean_names:
            airline: str | None = ", ".join(clean_names)
        elif flight[0]:
            airline = str(flight[0])
        else:
            airline = None

        stops = len(segments) - 1
        note = "directo" if stops == 0 else f"{stops} escala(s)"

        last_seg = segments[-1]
        dest_name: str | None = None
        if (
            isinstance(last_seg, (list, tuple))
            and len(last_seg) > 5
            and isinstance(last_seg[5], str)
        ):
            dest_name = last_seg[5].strip() or None

        req_origin = origin.upper()
        req_dest = destination.upper()
        return Fare(
            provider=provider_name,
            origin=req_origin,
            destination=req_dest,
            departure=dep_date,
            return_date=return_date,
            price=price,
            currency=currency.upper(),
            destination_name=dest_name,
            airline=airline,
            departure_time=dep_time,
            booking_url=google_flights_url(req_origin, req_dest, dep_date, return_date),
            note=note,
        )
    except (IndexError, TypeError, ValueError, ArithmeticError) as exc:
        log.debug("googleflights_web: skipping malformed row: %s", exc)
        return None


def _dedupe_and_sort(fares: list[Fare]) -> list[Fare]:
    seen: set[tuple[str, date, Decimal, str | None]] = set()
    unique: list[Fare] = []
    for fare in fares:
        key = (fare.destination, fare.departure, fare.price, fare.airline)
        if key in seen:
            continue
        seen.add(key)
        unique.append(fare)
    unique.sort(key=lambda fare: (fare.price, fare.departure))
    return unique
