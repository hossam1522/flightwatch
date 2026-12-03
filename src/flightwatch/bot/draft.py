"""The draft a conversation builds, and the watch it turns into."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from ..models import Watch
from ..weekdays import format_weekdays
from .i18n import DEFAULT_LANG, resolve_lang, t
from .parsing import MONTHS_BY_LANG, fmt_price, month_label


@dataclass(slots=True)
class Draft:
    """A half-built watch, while the conversation walks through the steps."""

    chat_id: int
    step: str = "origin"
    origin: str | None = None
    origin_codes: tuple[str, ...] = ()  # several airports when the origin is a country
    origin_label: str | None = None
    destination: str | None = None
    destination_country: str | None = None
    destination_label: str | None = None
    month: str | None = None
    max_price: Decimal | None = None
    round_trip: bool = False
    trip_days: tuple[int, int] | None = None
    return_from: str | None = None
    return_label: str | None = None
    # "choose": the typed text matched several places, so we offer buttons.
    options: tuple[tuple[str, str], ...] = ()
    choose_target: str | None = None
    query: str | None = None
    # "confirm": we guessed a place (typo, unchecked code) and want a yes/no.
    pending_code: str | None = None
    pending_label: str | None = None
    # A month is the default window; a week or a date range narrows it.
    day_from: date | None = None
    day_to: date | None = None
    cal_month: str | None = None  # month shown in the calendar picker
    cal_start: date | None = None  # first day picked there
    weekdays: tuple[int, ...] | None = None

    @property
    def anywhere(self) -> bool:
        return self.destination is None and self.destination_country is None

    def route(self, *, lang: str = DEFAULT_LANG) -> str:
        origins = "/".join(self.origin_codes or ((self.origin,) if self.origin else ()))
        if self.destination_country:
            return f"{origins} → {self.destination_label}"
        if self.anywhere:
            return f"{origins} → {t(lang, 'anywhere_lower')}"
        return f"{origins} → {self.destination}"


def to_watch(
    draft: Draft,
    *,
    today: date | None = None,
    providers: tuple[str, ...] = ("ryanair",),
    lang: str = DEFAULT_LANG,
) -> Watch:
    """Build the real watch. Raises ``ValueError`` if the draft is incomplete."""
    today = today or date.today()
    if not draft.origin or not draft.month:
        raise ValueError("incomplete draft")
    year, month = (int(part) for part in draft.month.split("-"))
    first = date(year, month, 1)
    last = date(year, month, calendar.monthrange(year, month)[1])
    start = max(first, today)
    end = last
    if draft.day_from and draft.day_to:
        start = max(draft.day_from, today)
        end = draft.day_to
    destination = (draft.destination,) if draft.destination else ()
    resolved = resolve_lang(lang)
    return Watch(
        name=f"{draft.route(lang=resolved)} · {month_label(draft.month, lang=resolved)}",
        origins=draft.origin_codes or (draft.origin,),
        destinations=destination,
        destination_country=draft.destination_country,
        depart_weekdays=draft.weekdays,
        date_from=start,
        date_to=end,
        max_price=draft.max_price,
        currency="EUR",
        round_trip=draft.round_trip,
        trip_days=draft.trip_days,
        providers=tuple(providers),
        market="es-es" if resolved == "es" else "en-gb",
        return_from=draft.return_from,
        # Two offers per search is plenty in a chat; more feels like spam.
        max_alerts=2,
    )


def summary(draft: Draft, *, lang: str = DEFAULT_LANG) -> str:
    """What the user is about to save, in their own words."""
    resolved = resolve_lang(lang)
    months = MONTHS_BY_LANG[resolved]
    lines = [f"<b>{draft.route(lang=resolved)}</b>"]
    if draft.origin_label:
        lines.append(f"🛫 {draft.origin_label}")
    if draft.destination_label:
        lines.append(f"🛬 {draft.destination_label}")
    if draft.month:
        month_text = month_label(draft.month, lang=resolved)
        if draft.day_from and draft.day_to:
            span = f"{draft.day_from.day} {months[draft.day_from.month - 1]}"
            if draft.day_from.month != draft.day_to.month:
                span += f" – {draft.day_to.day} {months[draft.day_to.month - 1]}"
            elif draft.day_from.day != draft.day_to.day:
                span += f" – {draft.day_to.day}"
            lines.append(t(resolved, "summary_dates_span", month=month_text, span=span))
        else:
            lines.append(t(resolved, "summary_dates_all", month=month_text))
    if draft.weekdays:
        lines.append(
            t(resolved, "summary_weekdays", days=format_weekdays(draft.weekdays, lang=resolved))
        )
    if draft.max_price is not None:
        lines.append(t(resolved, "summary_budget", price=fmt_price(draft.max_price)))
    else:
        lines.append(t(resolved, "summary_no_budget"))
    if draft.round_trip:
        low, high = draft.trip_days or (0, 0)
        extra = (
            t(resolved, "summary_return_from", place=draft.return_label or draft.return_from)
            if draft.return_from
            else ""
        )
        lines.append(t(resolved, "summary_round_trip", low=low, high=high, extra=extra))
    else:
        lines.append(t(resolved, "summary_one_way"))
    lines.append(t(resolved, "summary_save_prompt"))
    return "\n".join(lines)
