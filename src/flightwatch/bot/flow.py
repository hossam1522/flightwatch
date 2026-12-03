"""The conversation: a pure state machine from a message to a draft.

The steps live here; the pieces they lean on live next door — parsing (text and
dates), places (airports and countries), calendar (the month grid) and draft
(the dataclass and the watch it becomes). Everything is re-exported so
``from .bot import flow`` keeps working as one namespace.
"""

from __future__ import annotations

from datetime import date

from ..corridors import suggest_return
from ..countries import COUNTRIES, country_code
from ..weekdays import format_weekdays, parse_weekdays
from .airports import (
    alias_is_guess,
    format_airport,
    search_airports,
)
from .calendar import BLANK, _calendar_callback, _calendar_keyboard
from .draft import Draft, summary, to_watch
from .i18n import DEFAULT_LANG, t
from .parsing import (
    ANYWHERE_WORDS,
    CANCEL_WORDS,
    MONTH_NAMES,
    MONTHS,
    NO_LIMIT_WORDS,
    TRIP_OPTIONS,
    _fold,
    _month_bounds,
    _month_from_name,
    _month_passed,
    _shift_month,
    _strip_window_words,
    _window_bounds,
    _window_shortcut,
    fmt_price,
    month_label,
    parse_date_range,
    parse_month,
    parse_price,
)
from .places import (
    _ask_to_confirm,
    _is_guess,
    _place_options,
    _ranked_kind,
    _resolve,
    _set_country_destination,
    _set_country_origin,
    _set_destination,
    _set_origin,
)

__all__ = [
    "BLANK",
    "CANCEL_WORDS",
    "MONTHS",
    "MONTH_NAMES",
    "NO_LIMIT_WORDS",
    "TRIP_OPTIONS",
    "Draft",
    "apply_callback",
    "apply_text",
    "fmt_price",
    "format_weekdays",
    "keyboard",
    "month_label",
    "parse_date_range",
    "parse_month",
    "parse_price",
    "prompt",
    "summary",
    "to_watch",
    "_ask_to_confirm",
    "_calendar_callback",
    "_calendar_keyboard",
    "_fold",
    "_is_guess",
    "_month_bounds",
    "_month_from_name",
    "_month_passed",
    "_place_options",
    "_ranked_kind",
    "_resolve",
    "_set_country_destination",
    "_set_country_origin",
    "_set_destination",
    "_set_origin",
    "_shift_month",
    "_strip_window_words",
    "_window_bounds",
    "_window_shortcut",
]


def prompt(draft: Draft, *, lang: str = DEFAULT_LANG) -> str:
    """The question for the current step."""
    if draft.step == "origin":
        return t(lang, "ask_origin")
    if draft.step == "destination":
        return t(lang, "ask_destination", origin=draft.origin_label or draft.origin)
    if draft.step == "month":
        where = draft.destination_label or t(lang, "anywhere_lower")
        return t(lang, "ask_month", where=where)
    if draft.step == "calendar":
        if draft.cal_start:
            return t(lang, "ask_calendar_end", start=f"{draft.cal_start:%d/%m/%Y}")
        return t(lang, "ask_calendar_start")
    if draft.step == "window":
        return t(lang, "ask_window")
    if draft.step == "weekdays":
        return t(lang, "ask_weekdays")
    if draft.step == "confirm_place":
        return t(
            lang,
            "ask_confirm_place",
            label=draft.pending_label,
            code=draft.pending_code,
            query=draft.query,
        )
    if draft.step == "budget":
        return t(lang, "ask_budget")
    if draft.step == "trip":
        return t(lang, "ask_trip")
    if draft.step == "return_from":
        return t(lang, "ask_return_from")
    if draft.step == "return_city":
        return t(lang, "ask_return_city")
    if draft.step == "choose":
        return t(lang, "ask_choose", query=draft.query)
    return summary(draft, lang=lang)


def keyboard(
    draft: Draft, *, today: date | None = None, lang: str = DEFAULT_LANG
) -> list[list[tuple[str, str]]] | None:
    """Inline keyboard for the current step, as ``[[(label, callback), …], …]``."""
    if draft.step == "destination":
        return [[(t(lang, "btn_anywhere"), "f:any")]]
    if draft.step == "month":
        today = today or date.today()
        rows: list[list[tuple[str, str]]] = []
        for offset in range(4):
            year, month = _shift_month(today.year, today.month, offset)
            label = month_label(f"{year:04d}-{month:02d}", lang=lang)
            if rows and len(rows[-1]) < 2:
                rows[-1].append((label, f"f:month:{year:04d}-{month:02d}"))
            else:
                rows.append([(label, f"f:month:{year:04d}-{month:02d}")])
        rows.append([(t(lang, "btn_calendar"), "f:cal:open")])
        return rows

    if draft.step == "calendar":
        return _calendar_keyboard(draft, today or date.today(), lang=lang)
    if draft.step == "window":
        return [
            [(t(lang, "btn_all_month"), "f:win:all")],
            [
                (t(lang, "btn_first_week"), "f:win:first"),
                (t(lang, "btn_last_week"), "f:win:last"),
            ],
            [(t(lang, "btn_custom_dates"), "f:win:custom")],
        ]
    if draft.step == "weekdays":
        return [
            [(t(lang, "btn_any_day"), "f:wd:any")],
            [(t(lang, "btn_mon_thu"), "f:wd:0-3"), (t(lang, "btn_fri_mon"), "f:wd:4-0")],
            [(t(lang, "btn_weekend"), "f:wd:weekend")],
        ]
    if draft.step == "trip":
        return [
            [(t(lang, "btn_one_way"), "f:trip:one")],
            [(t(lang, "btn_nights_3_5"), "f:trip:3-5")],
            [(t(lang, "btn_nights_6_8"), "f:trip:6-8")],
        ]
    if draft.step == "confirm_place":
        return [[(t(lang, "btn_confirm_yes"), "f:yes")], [(t(lang, "btn_confirm_no"), "f:no")]]

    if draft.step == "choose":
        rows = [[(label, f"f:pick:{code}")] for code, label in draft.options]
        rows.append([(t(lang, "btn_search_again"), "f:again")])
        return rows

    if draft.step == "return_from":
        rows = [[(t(lang, "btn_return_same"), "f:return_same")]]
        for code, label in suggest_return(draft.destination or "", limit=3, lang=lang):
            rows.append([(t(lang, "btn_return_corridor", label=label), f"f:return:{code}")])
        rows.append([(t(lang, "btn_return_other"), "f:return_other")])
        return rows
    if draft.step == "confirm":
        return [[(t(lang, "btn_save_alert"), "save"), (t(lang, "btn_cancel"), "cancel")]]
    return None


def apply_text(
    draft: Draft, text: str, *, today: date | None = None, lang: str = DEFAULT_LANG
) -> tuple[Draft, str | None]:
    """Advance the draft with a typed answer. Returns ``(draft, error)``."""
    today = today or date.today()
    raw = text.strip()
    if _fold(raw) in CANCEL_WORDS:
        return draft, "cancel"

    if draft.step == "choose":
        target = draft.choose_target or "origin"
        draft.step, draft.options, draft.choose_target = target, (), None
        return apply_text(draft, text, today=today, lang=lang)

    if draft.step == "origin":
        code, label = _resolve(raw, lang=lang)
        if code is not None:
            if alias_is_guess(raw, code):
                return _ask_to_confirm(draft, "origin", code, raw, lang=lang), None
            _set_origin(draft, code, label or format_airport(code, lang=lang))
            return draft, None
        country = country_code(raw)
        if country:
            _set_country_origin(draft, country, lang=lang)
            return draft, None
        options = _place_options(raw, lang=lang)
        if len(options) == 1:
            code, label = options[0]
            if _is_guess(_ranked_kind(raw, code)):
                return _ask_to_confirm(draft, "origin", code, raw, lang=lang), None
            if code in COUNTRIES:
                _set_country_origin(draft, code, lang=lang)
            else:
                _set_origin(draft, code, format_airport(code, lang=lang))
            return draft, None
        if options:
            draft.step, draft.choose_target, draft.query = "choose", "origin", raw
            draft.options = tuple(options)
            return draft, None
        return draft, t(lang, "err_unknown_origin")

    if draft.step == "destination":
        if _fold(raw) in ANYWHERE_WORDS:
            draft.destination, draft.destination_country = None, None
            draft.destination_label, draft.step = None, "month"
            return draft, None
        country = country_code(raw)
        if country:
            _set_country_destination(draft, country, lang=lang)
            return draft, None
        code, label = _resolve(raw, lang=lang)
        if code is not None and alias_is_guess(raw, code):
            return _ask_to_confirm(draft, "destination", code, raw, lang=lang), None
        if code is None:
            options = _place_options(raw, lang=lang)
            if len(options) == 1:
                picked, _ = options[0]
                if _is_guess(_ranked_kind(raw, picked)):
                    return _ask_to_confirm(draft, "destination", picked, raw, lang=lang), None
                if picked in COUNTRIES:
                    _set_country_destination(draft, picked, lang=lang)
                    return draft, None
                code, label = picked, format_airport(picked, lang=lang)
            elif options:
                draft.step, draft.choose_target, draft.query = "choose", "destination", raw
                draft.options = tuple(options)
                return draft, None
            else:
                return draft, t(lang, "err_unknown_destination")
        if code in (draft.origin_codes or (draft.origin,)):
            return draft, t(lang, "err_same_origin_dest")
        _set_destination(draft, code, label or format_airport(code, lang=lang))
        return draft, None

    if draft.step == "month":
        month = parse_month(raw, today)
        if month is None:
            month = parse_month(_strip_window_words(raw), today)
        if month is None:
            return draft, t(lang, "err_unknown_month")
        if _month_passed(month, today):
            return draft, t(lang, "err_past_month")
        draft.month = month
        draft.day_from, draft.day_to = None, None
        shortcut = _window_shortcut(raw, month)
        if shortcut:
            draft.day_from, draft.day_to = shortcut
            draft.step = "weekdays"
        else:
            draft.step = "window"
        return draft, None

    if draft.step == "window":
        # Typing a number here means "todo el mes, y mi presupuesto es este":
        # nobody should have to answer a question they did not ask for.
        amount, price_error = parse_price(raw, lang=lang)
        if amount is not None and price_error is None:
            draft.day_from, draft.day_to = _month_bounds(draft.month or "")
            draft.max_price, draft.step = amount, "trip"
            return draft, None
        if _fold(raw) in ANYWHERE_WORDS or _fold(raw) in {
            "todo el mes",
            "todo",
            "mes completo",
            "all month",
            "whole month",
            "full month",
            "entire month",
        }:
            draft.day_from, draft.day_to = _month_bounds(draft.month or "")
            draft.step = "weekdays"
            return draft, None
        shortcut = _window_shortcut(raw, draft.month or "")
        if shortcut:
            draft.day_from, draft.day_to = shortcut
            draft.step = "weekdays"
            return draft, None
        window = parse_date_range(raw, draft.month or "")
        if window is None:
            return draft, t(lang, "err_unknown_window")
        draft.day_from, draft.day_to = window
        draft.step = "weekdays"
        return draft, None

    if draft.step == "weekdays":
        try:
            days = parse_weekdays(raw)
        except ValueError:
            days = None
            if _fold(raw) not in {
                "cualquiera",
                "cualquier dia",
                "todos",
                "ninguno",
                "no",
                "any",
                "any day",
                "all",
                "none",
            }:
                return draft, t(lang, "err_unknown_weekdays")
        draft.weekdays = days
        draft.step = "budget"
        return draft, None

    if draft.step == "budget":
        value, error = parse_price(raw, lang=lang)
        if error:
            return draft, error
        draft.max_price, draft.step = value, "trip"
        return draft, None

    if draft.step == "trip":
        return draft, t(lang, "err_use_trip_buttons")

    if draft.step == "return_city":
        code, label = _resolve(raw, lang=lang)
        if code is None:
            matches = search_airports(raw, limit=1, lang=lang)
            if matches:
                code, label = matches[0]
        if code is None:
            return draft, t(lang, "err_unknown_return_city")
        if code == draft.destination:
            return draft, t(lang, "err_return_same_as_dest")
        draft.return_from, draft.return_label, draft.step = code, label, "confirm"
        return draft, None

    if draft.step == "return_from":
        return draft, t(lang, "err_use_return_buttons")

    return draft, t(lang, "err_use_save_buttons")


def apply_callback(
    draft: Draft, data: str, *, lang: str = DEFAULT_LANG
) -> tuple[Draft, str | None]:
    """Advance the draft with a button press. ``data`` is the callback payload."""
    data = data.removeprefix("f:")
    if data == "any" and draft.step == "destination":
        draft.destination, draft.destination_label, draft.step = None, None, "month"
        return draft, None
    if data.startswith("month:") and draft.step == "month":
        draft.month, draft.step = data.removeprefix("month:"), "budget"
        return draft, None
    if data.startswith("trip:") and draft.step == "trip":
        option = TRIP_OPTIONS.get(data.removeprefix("trip:"))
        if option is None:
            return draft, t(lang, "err_invalid_option")
        draft.round_trip, draft.trip_days = option
        if draft.round_trip and draft.destination:
            draft.step = "return_from"
        else:
            draft.step = "confirm"
        return draft, None

    if data.startswith("pick:") and draft.step == "choose":
        code = data.split(":", 1)[1].upper()
        target = draft.choose_target or "origin"
        draft.options, draft.choose_target, draft.query = (), None, None
        if target == "origin":
            if code in COUNTRIES:
                _set_country_origin(draft, code, lang=lang)
            else:
                _set_origin(draft, code, format_airport(code, lang=lang))
        else:
            if code in COUNTRIES:
                _set_country_destination(draft, code, lang=lang)
            elif code in (draft.origin_codes or (draft.origin,)):
                draft.step = "choose"
                return draft, t(lang, "err_pick_same_as_origin")
            else:
                _set_destination(draft, code, format_airport(code, lang=lang))
        return draft, None

    if data == "cal:open" and draft.step == "month":
        # Leave cal_month unset when no month was chosen: the grid then falls back
        # to the `today` it is rendered with, not to the wall clock, so the first
        # month shown is the one the conversation is working from.
        draft.cal_month = draft.month or None
        draft.cal_start = None
        draft.step = "calendar"
        return draft, None

    if data.startswith("cal:") and draft.step == "calendar":
        return _calendar_callback(draft, data.removeprefix("cal:"), lang=lang)

    if data.startswith("win:") and draft.step == "window":
        window_option = data.split(":", 1)[1]
        if window_option == "custom":
            return draft, t(lang, "err_win_custom")
        window = _window_bounds(draft.month or "", window_option)
        draft.day_from, draft.day_to = window
        draft.step = "weekdays"
        return draft, None

    if data.startswith("wd:") and draft.step == "weekdays":
        day_option = data.split(":", 1)[1]
        if day_option == "any":
            draft.weekdays = None
        elif day_option == "weekend":
            draft.weekdays = (5, 6)
        else:
            draft.weekdays = parse_weekdays(day_option)
        draft.step = "budget"
        return draft, None

    if data in {"yes", "no"} and draft.step == "confirm_place":
        target = draft.choose_target or "origin"
        pending_code, pending_label = draft.pending_code, draft.pending_label
        draft.pending_code, draft.pending_label, draft.query = None, None, None
        if data == "no":
            draft.step = target
            return draft, None
        if target == "origin":
            if pending_code in COUNTRIES:
                _set_country_origin(draft, pending_code or "", lang=lang)
            else:
                _set_origin(draft, pending_code or "", pending_label or "")
        else:
            if pending_code in COUNTRIES:
                _set_country_destination(draft, pending_code or "", lang=lang)
            else:
                _set_destination(draft, pending_code or "", pending_label or "")
        return draft, None

    if data == "again" and draft.step == "choose":
        draft.step = draft.choose_target or "origin"
        draft.options, draft.choose_target, draft.query = (), None, None
        return draft, None

    if data.startswith("return:") and draft.step == "return_from":
        code = data.split(":", 1)[1].upper()
        draft.return_from = code
        draft.return_label = format_airport(code, lang=lang).split(" (")[0]
        draft.step = "confirm"
        return draft, None

    if data == "return_same" and draft.step == "return_from":
        draft.return_from, draft.return_label, draft.step = None, None, "confirm"
        return draft, None

    if data == "return_other" and draft.step == "return_from":
        draft.step = "return_city"
        return draft, None
    return draft, t(lang, "err_stale_button")
