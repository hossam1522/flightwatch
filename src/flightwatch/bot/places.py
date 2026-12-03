"""Turning what people type into airports, countries and confirmed guesses."""

from __future__ import annotations

from ..countries import COUNTRIES, airports_of, country_name, search_countries
from .airports import format_airport, rank_airports, resolve_airport
from .draft import Draft
from .i18n import DEFAULT_LANG, t


def _resolve(text: str, *, lang: str = DEFAULT_LANG) -> tuple[str | None, str | None]:
    result = resolve_airport(text, prefix=False, raw=False, lang=lang)
    if result is None:
        return None, None
    return result


def _ranked_kind(text: str, code: str) -> str:
    for candidate, _label, kind in rank_airports(text, limit=8):
        if candidate == code:
            return kind
    if len(text.strip()) == 3:
        return "raw"
    return "exact"


def _is_guess(kind: str) -> bool:
    """Fuzzy hits and unchecked codes need a yes/no; exact, prefix and alias do not."""
    return kind in {"fuzzy", "raw", "alias"}


def _ask_to_confirm(
    draft: Draft, target: str, code: str, raw: str, *, lang: str = DEFAULT_LANG
) -> Draft:
    draft.step, draft.choose_target, draft.query = "confirm_place", target, raw
    draft.pending_code = code
    draft.pending_label = (
        format_airport(code, lang=lang) if code not in COUNTRIES else country_name(code, lang=lang)
    )
    draft.options = ()
    return draft


def _place_options(text: str, *, lang: str = DEFAULT_LANG) -> tuple[tuple[str, str], ...]:
    """Buttons for an inexact answer: countries, then real matches, then guesses.

    A bare 3-letter code that is not in the table is offered last and labelled
    unchecked, so "Mal" never becomes the airport MAL behind the user's back.
    """
    countries = search_countries(text, limit=2, lang=lang)
    ranked = rank_airports(text, limit=8, lang=lang)
    strong = [(code, label) for code, label, kind in ranked if kind in {"exact", "prefix"}]
    weak = [(code, label) for code, label, kind in ranked if kind in {"alias", "fuzzy"}]
    options = list(countries) if countries and not strong else list(countries) + (strong or weak)
    upper = text.strip().upper()
    if len(upper) == 3 and upper.isalpha() and all(code != upper for code, _label in options):
        options.append((upper, f"{upper} · {t(lang, 'unverified_code')}"))
    return tuple(options[:8])


def _set_origin(draft: Draft, code: str, label: str) -> None:
    draft.origin, draft.origin_codes = code, (code,)
    draft.origin_label, draft.step = label, "destination"
    draft.options, draft.query = (), None


def _set_country_origin(draft: Draft, country: str, *, lang: str = DEFAULT_LANG) -> None:
    codes = airports_of(country, limit=4)
    draft.origin, draft.origin_codes = codes[0], codes
    draft.origin_label = f"{country_name(country, lang=lang)} ({', '.join(codes)})"
    draft.step = "destination"
    draft.options, draft.query = (), None


def _set_destination(draft: Draft, code: str, label: str) -> None:
    draft.destination, draft.destination_country = code, None
    draft.destination_label, draft.step = label, "month"
    draft.options, draft.query = (), None


def _set_country_destination(draft: Draft, country: str, *, lang: str = DEFAULT_LANG) -> None:
    draft.destination, draft.destination_country = None, country
    draft.destination_label, draft.step = country_name(country, lang=lang), "month"
    draft.options, draft.query = (), None
