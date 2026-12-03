"""Text and date parsing for the Telegram flow.

Pure functions: no draft, no network and no clock of their own (``today`` is
always passed in). This is the part of the conversation that is easiest to get
wrong, so it lives alone and is tested directly.
"""

from __future__ import annotations

import calendar
import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation

from .i18n import DEFAULT_LANG, resolve_lang, t

MONTHS = (
    "ene",
    "feb",
    "mar",
    "abr",
    "may",
    "jun",
    "jul",
    "ago",
    "sep",
    "oct",
    "nov",
    "dic",
)

MONTHS_BY_LANG = {
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    "es": MONTHS,
}

MONTH_NAMES = {
    "enero": 1,
    "january": 1,
    "jan": 1,
    "febrero": 2,
    "february": 2,
    "feb": 2,
    "marzo": 3,
    "march": 3,
    "abril": 4,
    "april": 4,
    "apr": 4,
    "mayo": 5,
    "junio": 6,
    "june": 6,
    "jun": 6,
    "julio": 7,
    "july": 7,
    "jul": 7,
    "agosto": 8,
    "august": 8,
    "aug": 8,
    "septiembre": 9,
    "setiembre": 9,
    "september": 9,
    "sept": 9,
    "octubre": 10,
    "october": 10,
    "oct": 10,
    "noviembre": 11,
    "november": 11,
    "nov": 11,
    "diciembre": 12,
    "december": 12,
    "dec": 12,
}

ANYWHERE_WORDS = {
    "donde sea",
    "dondequiera",
    "cualquier sitio",
    "cualquiera",
    "cualquier destino",
    "anywhere",
    "any",
    "todas",
}

NO_LIMIT_WORDS = {
    "sin limite",
    "sin límite",
    "sin presupuesto",
    "no limit",
    "unlimited",
    "none",
    "no",
    "-",
    "ninguno",
    "ninguna",
    "any",
    "any price",
    "no importa",
    "lo que sea",
    "da igual",
    "cualquiera",
}

CANCEL_WORDS = {"cancelar", "cancel", "salir", "exit"}

TRIP_OPTIONS = {
    "one": (False, None),
    "3-5": (True, (3, 5)),
    "6-8": (True, (6, 8)),
}


def fmt_price(amount: Decimal) -> str:
    """45.00 → '45 €', 44.98 → '44,98 €'."""
    text = f"{amount:.2f}".rstrip("0").rstrip(".").replace(".", ",")
    return f"{text} €"


def month_label(month: str, *, lang: str = DEFAULT_LANG) -> str:
    year, number = (int(part) for part in month.split("-"))
    names = MONTHS_BY_LANG[resolve_lang(lang)]
    return f"{names[number - 1]} {year}"


def parse_month(text: str, today: date) -> str | None:
    """Parse ``2027-03``, ``03/2027``, ``marzo``, ``march 2027``, ``next month``."""
    value = re.sub(r"\s+", " ", _fold(text))
    if value in {"este mes", "this month", "mes actual"}:
        return f"{today.year:04d}-{today.month:02d}"
    if value in {"proximo mes", "el que viene", "next month"}:
        year, month = _shift_month(today.year, today.month, 1)
        return f"{year:04d}-{month:02d}"

    match = re.fullmatch(r"(\d{4})-(\d{1,2})", value)
    if match:
        year, month = int(match.group(1)), int(match.group(2))
    else:
        match = re.fullmatch(r"(\d{1,2})[/-](\d{4})", value)
        if match:
            month, year = int(match.group(1)), int(match.group(2))
        else:
            match = re.fullmatch(r"([a-z]+)(?: (?:de|of))?(?: (\d{4}))?", value)
            if not match:
                return None
            name, year_text = match.group(1), match.group(2)
            named_month = _month_from_name(name)
            if named_month is None:
                return None
            month = named_month
            year = int(year_text) if year_text else today.year
            if year_text is None and (year, month) < (today.year, today.month):
                year += 1
    if not 1 <= month <= 12 or not 2000 <= year <= 2100:
        return None
    return f"{year:04d}-{month:02d}"


def parse_price(text: str, *, lang: str = DEFAULT_LANG) -> tuple[Decimal | None, str | None]:
    """Parse a budget. ``(None, None)`` means "no limit", which is valid."""
    value = text.strip().lower().replace("€", "").replace("eur", "").strip()
    if _fold(value) in NO_LIMIT_WORDS:
        return None, None
    try:
        amount = Decimal(value.replace(",", "."))
    except InvalidOperation:
        return None, t(lang, "err_price_nan")
    if amount <= 0:
        return None, t(lang, "err_price_nonpositive")
    if amount > 10000:
        return None, t(lang, "err_price_too_high")
    return amount.quantize(Decimal("0.01")), None


def _month_bounds(month: str) -> tuple[date, date]:
    year, number = (int(part) for part in month.split("-"))
    return date(year, number, 1), date(year, number, calendar.monthrange(year, number)[1])


def _window_bounds(month: str, option: str) -> tuple[date, date]:
    """``first``, ``last`` (7 days) or ``all``."""
    first, last = _month_bounds(month)
    if option == "first":
        return first, date(first.year, first.month, min(7, last.day))
    if option == "last":
        return date(last.year, last.month, max(1, last.day - 6)), last
    return first, last


def _strip_window_words(text: str) -> str:
    """ "última semana de diciembre" → "diciembre" so the month parser still works."""
    value = _fold(text)
    for phrase in (
        "la ultima semana de",
        "la primera semana de",
        "ultima semana de",
        "primera semana de",
        "la ultima semana del",
        "primera semana del",
        "ultima semana",
        "primera semana",
        "the last week of",
        "the first week of",
        "last week of",
        "first week of",
        "last week",
        "first week",
    ):
        value = value.replace(phrase, "")
    return value.strip()


def _window_shortcut(text: str, month: str) -> tuple[date, date] | None:
    value = _fold(text)
    if (
        "ultima semana" in value
        or "finales del mes" in value
        or "last week" in value
        or "end of month" in value
        or "end of the month" in value
    ):
        return _window_bounds(month, "last")
    if (
        "primera semana" in value
        or "principios del mes" in value
        or "first week" in value
        or "start of month" in value
        or "beginning of month" in value
    ):
        return _window_bounds(month, "first")
    return None


def parse_date_range(text: str, month: str) -> tuple[date, date] | None:
    """``23-30``, ``del 23 al 30``, ``23/12 a 2/1``, ``23 dic - 2 ene``, ``23 dec to 2 jan``."""
    value = _fold(text)
    year, month_number = (int(part) for part in month.split("-"))

    def ordered(start: date | None, end: date | None) -> tuple[date, date] | None:
        if start and end and end < start:
            try:
                end = end.replace(year=end.year + 1)
            except ValueError:
                return None
        return (start, end) if start and end and start <= end else None

    def build(day: int, month_value: int, base_year: int) -> date | None:
        for candidate_year in (base_year, base_year + 1):
            try:
                return date(candidate_year, month_value, day)
            except ValueError:
                continue
        return None

    match = re.search(
        r"(\d{1,2})\s*[/-]\s*(\d{1,2})\s*(?:a|al|hasta|to|-|–)\s*(\d{1,2})\s*[/-]\s*(\d{1,2})",
        value,
    )
    if match:
        day_a, month_a, day_b, month_b = (int(part) for part in match.groups())
        start = build(day_a, month_a, year)
        end = build(day_b, month_b, year)
        return ordered(start, end)

    match = re.search(
        r"(\d{1,2})\s*(?:(?:de|of)\s*)?([a-z]+)\s*(?:a|al|hasta|to|-|–)\s*"
        r"(\d{1,2})\s*(?:(?:de|of)\s*)?([a-z]+)",
        value,
    )
    if match:
        day_from_text, name_a, day_to_text, name_b = match.groups()
        month_from = _month_from_name(name_a)
        month_to = _month_from_name(name_b)
        if month_from is not None and month_to is not None:
            start = build(int(day_from_text), month_from, year)
            end = build(int(day_to_text), month_to, year)
            return ordered(start, end)

    match = re.search(r"(\d{1,2})\s*(?:a|al|hasta|to|-|–)\s*(\d{1,2})", value)
    if match:
        day_a, day_b = int(match.group(1)), int(match.group(2))
        if day_b < day_a:
            return None
        start = build(day_a, month_number, year)
        end = build(day_b, month_number, year)
        return ordered(start, end)
    return None


def _month_from_name(name: str) -> int | None:
    if name in MONTH_NAMES:
        return MONTH_NAMES[name]
    for full, number in MONTH_NAMES.items():
        if name and full.startswith(name[:3]):
            return number
    return None


def _month_passed(month: str, today: date) -> bool:
    year, number = (int(part) for part in month.split("-"))
    return (year, number) < (today.year, today.month)


def _shift_month(year: int, month: int, offset: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + offset
    return index // 12, index % 12 + 1


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).strip().lower()
