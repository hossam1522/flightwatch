"""Weekday filters: "lun-jue", "finde", "fri-mon" (wrapping ranges included)."""

from __future__ import annotations

import unicodedata

NAMES = {
    "lun": 0,
    "lunes": 0,
    "mon": 0,
    "monday": 0,
    "mar": 1,
    "martes": 1,
    "tue": 1,
    "tues": 1,
    "tuesday": 1,
    "mie": 2,
    "mié": 2,
    "miercoles": 2,
    "miércoles": 2,
    "wed": 2,
    "wednesday": 2,
    "jue": 3,
    "jueves": 3,
    "thu": 3,
    "thur": 3,
    "thursday": 3,
    "vie": 4,
    "viernes": 4,
    "fri": 4,
    "friday": 4,
    "sab": 5,
    "sáb": 5,
    "sabado": 5,
    "sábado": 5,
    "sat": 5,
    "saturday": 5,
    "dom": 6,
    "domingo": 6,
    "sun": 6,
    "sunday": 6,
}

ALIASES = {
    "finde": (5, 6),
    "fin de semana": (5, 6),
    "weekend": (5, 6),
    "laborables": (0, 1, 2, 3, 4),
    "entre semana": (0, 1, 2, 3, 4),
    "weekdays": (0, 1, 2, 3, 4),
    "cualquier dia": (0, 1, 2, 3, 4, 5, 6),
    "cualquier día": (0, 1, 2, 3, 4, 5, 6),
    "any day": (0, 1, 2, 3, 4, 5, 6),
}


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).strip().lower()


def parse_weekdays(value: object) -> tuple[int, ...] | None:
    """``"lun-jue"``, ``"finde"``, ``["vie", 1]`` → ``(0, 1, 2, 3)``. ``None``/``""`` → ``None``."""
    if value is None:
        return None
    items = value if isinstance(value, (list, tuple)) else [value]
    days: list[int] = []
    for item in items:
        if isinstance(item, int):
            if 0 <= item <= 6:
                days.append(item)
            continue
        whole = _fold(str(item))
        for connector in (" a ", " al ", " hasta ", " to ", " to "):
            whole = whole.replace(connector, "-")
        if whole in ALIASES:
            days.extend(ALIASES[whole])
            continue
        for chunk in whole.replace(",", " ").split():
            chunk = _fold(chunk)
            if not chunk:
                continue
            if chunk in ALIASES:
                days.extend(ALIASES[chunk])
                continue
            if "-" in chunk:
                start_text, _, end_text = chunk.partition("-")
                start = int(start_text) if start_text.isdigit() else NAMES.get(start_text)
                end = int(end_text) if end_text.isdigit() else NAMES.get(end_text)
                if not (isinstance(start, int) and 0 <= start <= 6):
                    start = None
                if not (isinstance(end, int) and 0 <= end <= 6):
                    end = None
                if start is None or end is None:
                    raise ValueError(f"unknown weekday range: {chunk!r}")
                cursor = start
                while True:
                    days.append(cursor)
                    if cursor == end:
                        break
                    cursor = (cursor + 1) % 7
                continue
            day: int | None = int(chunk) if chunk.isdigit() else NAMES.get(chunk)
            if day is None or not 0 <= day <= 6:
                raise ValueError(f"unknown weekday: {chunk!r}")
            days.append(day)
    if not days:
        return None
    ordered = sorted(set(days))
    return tuple(ordered) if len(ordered) < 7 else None


def format_weekdays(days: tuple[int, ...] | None, *, lang: str = "en") -> str:
    """Human weekday summary in ``en`` (default) or ``es``."""
    if not days:
        return ""
    is_es = (lang or "").strip().lower().startswith("es")
    labels = (
        ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
        if is_es
        else ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    )
    if len(days) == 7:
        return "cualquier día" if is_es else "any day"
    if days == (5, 6):
        return "fin de semana" if is_es else "weekend"
    if days == (0, 1, 2, 3, 4):
        return "lun-vie" if is_es else "Mon-Fri"
    contiguous = all((days[i + 1] - days[i]) == 1 for i in range(len(days) - 1))
    if contiguous:
        return f"{labels[days[0]]}-{labels[days[-1]]}"
    return ", ".join(labels[day] for day in days)
