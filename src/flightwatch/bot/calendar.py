"""The month grid: Telegram has no date picker, so we draw one."""

from __future__ import annotations

import calendar
from datetime import date

from .draft import Draft
from .i18n import DEFAULT_LANG, resolve_lang, t
from .parsing import _month_bounds, _shift_month, month_label

BLANK = (" ", "f:cal:noop")
_WEEKDAY_INITIALS = {
    "en": ("M", "T", "W", "T", "F", "S", "S"),
    "es": ("L", "M", "X", "J", "V", "S", "D"),
}


def _calendar_keyboard(
    draft: Draft, today: date, *, lang: str = DEFAULT_LANG
) -> list[list[tuple[str, str]]]:
    """A month grid: header, weekday initials, days, and a footer."""
    month = draft.cal_month or today.strftime("%Y-%m")
    year, number = (int(part) for part in month.split("-"))
    prev_year, prev_month = _shift_month(year, number, -1)
    next_year, next_month = _shift_month(year, number, 1)
    initials = _WEEKDAY_INITIALS[resolve_lang(lang)]
    rows: list[list[tuple[str, str]]] = [
        [
            ("◀️", f"f:cal:nav:{prev_year:04d}-{prev_month:02d}"),
            (month_label(month, lang=lang), "f:cal:noop"),
            ("▶️", f"f:cal:nav:{next_year:04d}-{next_month:02d}"),
        ],
        [(initial, "f:cal:noop") for initial in initials],
    ]
    week: list[tuple[str, str]] = [BLANK] * date(year, number, 1).weekday()
    for day in range(1, calendar.monthrange(year, number)[1] + 1):
        current = date(year, number, day)
        if current < today:
            week.append((f"·{day}", "f:cal:noop"))
        elif draft.cal_start == current:
            week.append((f"▶{day}", f"f:cal:d:{current.isoformat()}"))
        else:
            week.append((str(day), f"f:cal:d:{current.isoformat()}"))
        if len(week) == 7:
            rows.append(week)
            week = []
    if week:
        rows.append(week + [BLANK] * (7 - len(week)))
    footer: list[tuple[str, str]] = [(t(lang, "btn_all_month"), f"f:cal:month:{month}")]
    if draft.cal_start:
        footer.insert(0, (t(lang, "btn_cal_reset"), "f:cal:reset"))
    rows.append(footer)
    return rows


def _calendar_callback(
    draft: Draft, action: str, *, lang: str = DEFAULT_LANG
) -> tuple[Draft, str | None]:
    today = date.today()
    if action == "noop":
        return draft, None
    if action.startswith("nav:"):
        draft.cal_month = action.split(":", 1)[1]
        return draft, None
    if action == "reset":
        draft.cal_start = None
        return draft, None
    if action.startswith("month:"):
        month = action.split(":", 1)[1]
        draft.month = month
        draft.day_from, draft.day_to = _month_bounds(month)
        draft.cal_start, draft.step = None, "weekdays"
        return draft, None
    if action.startswith("d:"):
        picked = date.fromisoformat(action.split(":", 1)[1])
        if picked < today:
            return draft, t(lang, "err_past_day")
        if draft.cal_start is None:
            draft.cal_start = picked
            draft.month = f"{picked.year:04d}-{picked.month:02d}"
            return draft, None
        start, end = sorted((draft.cal_start, picked))
        draft.day_from, draft.day_to = start, end
        draft.month = f"{start.year:04d}-{start.month:02d}"
        draft.cal_start, draft.step = None, "weekdays"
    return draft, None
