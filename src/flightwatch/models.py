"""Domain types shared by the config, providers, engine and notifiers.

Two objects matter here:

* :class:`Watch` — what the user asked for (routes, date window, budget).
* :class:`Fare`  — one concrete, bookable itinerary a provider found.

Both are frozen dataclasses: nothing downstream mutates a fare, which keeps the
alert/dedupe logic easy to reason about.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from .countries import country_name, country_of

CURRENCY_SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£"}

WEEKDAYS = {
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
    "es": ("lun", "mar", "mié", "jue", "vie", "sáb", "dom"),
}
MONTHS = {
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    "es": ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"),
}


def fmt_money(value: Decimal, currency: str = "EUR") -> str:
    """Format an amount the way a human reads it, without depending on locale."""
    symbol = CURRENCY_SYMBOLS.get(currency.upper())
    if symbol:
        return f"{symbol}{value:,.2f}"
    return f"{value:,.2f} {currency.upper()}"


def fmt_date(value: date, lang: str = "en") -> str:
    """Format a date as ``Fri 12 Feb 2027`` / ``vie 12 feb 2027``."""
    norm = "es" if (lang or "").strip().lower().startswith("es") else "en"
    weekdays = WEEKDAYS[norm]
    months = MONTHS[norm]
    return f"{weekdays[value.weekday()]} {value.day} {months[value.month - 1]} {value.year}"


@dataclass(frozen=True, slots=True)
class Fare:
    """A single itinerary a provider returned, normalised to one shape."""

    provider: str
    origin: str
    destination: str
    departure: date
    price: Decimal
    currency: str = "EUR"
    return_date: date | None = None
    destination_name: str | None = None
    airline: str | None = None
    flight_number: str | None = None
    departure_time: str | None = None
    booking_url: str | None = None
    gate: str | None = None  # where the cached fare was found (e.g. "Kiwi.com")
    return_origin: str | None = None  # open-jaw: the inbound starts somewhere else
    note: str | None = None  # multi-city: the legs and their dates, for the alert

    @property
    def trip_days(self) -> int | None:
        """Nights away, or ``None`` for a one-way fare."""
        if self.return_date is None:
            return None
        return (self.return_date - self.departure).days

    @property
    def route(self) -> str:
        return f"{self.origin} → {self.destination}"

    @property
    def open_jaw(self) -> bool:
        """Returning from a different airport than the one you landed at."""
        return bool(self.return_origin and self.return_origin != self.destination)

    @property
    def inbound_route(self) -> str | None:
        if not self.return_date or not self.return_origin:
            return None
        return f"{self.return_origin} → {self.origin}"

    def identity(self) -> tuple[str, ...]:
        """Stable key: the same flight on the same dates is one thing to track.

        Price and booking URL are deliberately excluded — those are what move.
        """
        return (
            self.provider,
            self.origin,
            self.destination,
            self.departure.isoformat(),
            self.return_date.isoformat() if self.return_date else "",
            (self.return_origin or "").upper(),
            self.currency.upper(),
        )


@dataclass(frozen=True, slots=True)
class Watch:
    """A standing question: any flight from here to there, then, under this?"""

    name: str
    origins: tuple[str, ...]
    destinations: tuple[str, ...]
    date_from: date
    date_to: date
    max_price: Decimal | None = None
    currency: str = "EUR"
    round_trip: bool = False
    trip_days: tuple[int, int] | None = None
    providers: tuple[str, ...] = ("ryanair",)
    cooldown_hours: float = 12.0
    drop_percent: float = 15.0
    max_alerts: int = 3
    market: str = "en-gb"
    adults: int = 1
    return_from: str | None = None  # open-jaw: fly back from another airport
    legs: tuple[str, ...] | None = None  # multi-city chain: MAD → FCO → VCE → MAD
    leg_stay_days: int = 2  # nights between legs of a multi-city trip
    destination_country: str | None = None  # "anywhere in Italy"
    depart_weekdays: tuple[int, ...] | None = None  # 0=Monday; "only fly out Mon-Thu"

    @property
    def anywhere(self) -> bool:
        return not self.destinations

    def route_label(self, *, lang: str = "en") -> str:
        """Human route summary, localised without altering separators."""
        is_es = (lang or "").strip().lower().startswith("es")
        origins = "/".join(self.origins)
        if self.destinations:
            destinations = "/".join(self.destinations)
        elif self.destination_country:
            destinations = country_name(self.destination_country, lang=lang)
        else:
            destinations = "donde sea" if is_es else "anywhere"
        label = f"{origins} → {destinations}"
        if self.legs:
            return " → ".join(self.legs)
        if self.return_from:
            back = "vuelta desde" if is_es else "return from"
            label += f" ({back} {self.return_from})"
        if self.depart_weekdays:
            from .weekdays import format_weekdays

            departs = "sale" if is_es else "departs"
            label += f" · {departs} {format_weekdays(self.depart_weekdays, lang=lang)}"
        return label

    def allows(self, fare: Fare) -> bool:
        """Does this fare answer the watch? Pure function, no I/O."""
        if fare.origin.upper() not in self.origins:
            return False
        if self.destinations and fare.destination.upper() not in self.destinations:
            return False
        if self.destination_country and country_of(fare.destination) != self.destination_country:
            return False
        if not (self.date_from <= fare.departure <= self.date_to):
            return False
        if self.depart_weekdays and fare.departure.weekday() not in self.depart_weekdays:
            return False
        if fare.currency.upper() != self.currency.upper():
            return False
        if self.round_trip and fare.return_date is None:
            return False
        if self.return_from and (fare.return_origin or "").upper() != self.return_from:
            return False
        if self.trip_days and fare.return_date is not None:
            low, high = self.trip_days
            if not low <= fare.trip_days <= high:  # type: ignore[operator]
                return False
        return not (self.max_price is not None and fare.price > self.max_price)


@dataclass(frozen=True, slots=True)
class Alert:
    """A fare worth telling the user about, with the context to justify it."""

    watch: Watch
    fare: Fare
    reason: str  # "first" (first time under budget) or "drop" (new low)
    previous_price: Decimal | None = None
    previous_at: datetime | None = None
    best_price: Decimal | None = None
    best_at: datetime | None = None

    @property
    def watch_name(self) -> str:
        return self.watch.name
