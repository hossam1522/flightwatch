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


def prompt(draft: Draft) -> str:
    """The question for the current step."""
    if draft.step == "origin":
        return (
            "¿Desde qué aeropuerto sales?\n"
            "Escríbelo como quieras: <b>Madrid</b>, <b>MAD</b>, <b>Málaga</b>, o un país "
            "(<b>España</b>). Si escribes a medias, te enseño lo que hay."
        )
    if draft.step == "destination":
        return (
            f"Salida: <b>{draft.origin_label or draft.origin}</b> ✅\n\n"
            "¿A dónde vamos?\nUna ciudad o código (<b>Roma</b>, <b>FCO</b>), un país "
            "(<b>Italia</b>) o pulsa «Donde sea». Con media palabra te enseño opciones."
        )
    if draft.step == "month":
        where = draft.destination_label or "donde sea"
        return (
            f"Destino: <b>{where}</b> ✅\n\n"
            "¿Para qué mes?\n"
            "Vale cualquiera de estas formas: <b>marzo</b> · <b>marzo 2027</b> · "
            "<b>2027-03</b> · <b>03/2027</b> · <b>próximo mes</b>.\n"
            "O pulsa un mes, o <b>📅 Calendario</b> para marcar los días exactos."
        )
    if draft.step == "calendar":
        if draft.cal_start:
            return (
                f"Inicio: <b>{draft.cal_start:%d/%m/%Y}</b>\n"
                "Ahora el último día del viaje (o pulsa el mismo día)."
            )
        return (
            "📅 <b>¿Qué días?</b>\n"
            "Pulsa el primer día y luego el último. Las flechas cambian de mes."
        )
    if draft.step == "window":
        return (
            "¿Todo el mes o unos días?\n"
            "Puedes pulsar una opción o escribir el rango (<b>23-30</b>, "
            "<b>23/12 a 2/1</b>, <b>última semana</b>)."
        )
    if draft.step == "weekdays":
        return (
            "¿Algún día de salida preferido?\n"
            "Sirve para cosas tipo <b>lunes a jueves</b> o <b>viernes a martes</b>: "
            "filtro el día en que sales y la vuelta la calculo con las noches."
        )
    if draft.step == "confirm_place":
        return (
            f"¿Es <b>{draft.pending_label}</b> ({draft.pending_code})?\n"
            f"Escribiste «{draft.query}», así que prefiero confirmarlo antes de seguir."
        )
    if draft.step == "budget":
        return (
            "¿Presupuesto máximo por persona, ida incluida?\n"
            "Por ejemplo <b>45</b>, o <b>sin límite</b> si solo quieres saber de bajadas."
        )
    if draft.step == "trip":
        return "¿Ida y vuelta o solo ida?"
    if draft.step == "return_from":
        return (
            "¿La vuelta sale del mismo aeropuerto al que llegas?\n"
            "Si vuelves desde otra ciudad (por ejemplo, llegas a Roma y vuelves desde Milán), "
            "te busco las dos piernas por separado."
        )
    if draft.step == "return_city":
        return "¿Desde qué aeropuerto vuelves? Escríbelo: <b>Milán</b>, <b>MXP</b>…"
    if draft.step == "choose":
        return f"No tengo «{draft.query}» tal cual. Esto es lo que hay:"
    return summary(draft)


def keyboard(draft: Draft, *, today: date | None = None) -> list[list[tuple[str, str]]] | None:
    """Inline keyboard for the current step, as ``[[(label, callback), …], …]``."""
    if draft.step == "destination":
        return [[("🌍 Donde sea", "f:any")]]
    if draft.step == "month":
        today = today or date.today()
        rows: list[list[tuple[str, str]]] = []
        for offset in range(4):
            year, month = _shift_month(today.year, today.month, offset)
            label = f"{MONTHS[month - 1]} {year}"
            if rows and len(rows[-1]) < 2:
                rows[-1].append((label, f"f:month:{year:04d}-{month:02d}"))
            else:
                rows.append([(label, f"f:month:{year:04d}-{month:02d}")])
        rows.append([("📅 Calendario", "f:cal:open")])
        return rows

    if draft.step == "calendar":
        return _calendar_keyboard(draft, today or date.today())
    if draft.step == "window":
        return [
            [("🗓 Todo el mes", "f:win:all")],
            [("⏪ Primera semana", "f:win:first"), ("⏩ Última semana", "f:win:last")],
            [("📝 Otras fechas", "f:win:custom")],
        ]
    if draft.step == "weekdays":
        return [
            [("Cualquier día", "f:wd:any")],
            [("Lun–Jue", "f:wd:0-3"), ("Vie–Lun", "f:wd:4-0")],
            [("Fin de semana", "f:wd:weekend")],
        ]
    if draft.step == "trip":
        return [
            [("Solo ida", "f:trip:one")],
            [("3-5 noches", "f:trip:3-5")],
            [("6-8 noches", "f:trip:6-8")],
        ]
    if draft.step == "confirm_place":
        return [[("✅ Sí, es esa", "f:yes")], [("🔍 No, busco otra", "f:no")]]

    if draft.step == "choose":
        rows = [[(label, f"f:pick:{code}")] for code, label in draft.options]
        rows.append([("✏️ Otra búsqueda", "f:again")])
        return rows

    if draft.step == "return_from":
        rows = [[("↩️ Vuelvo al mismo", "f:return_same")]]
        for code, label in suggest_return(draft.destination or "", limit=3):
            rows.append([(f"↩️ Desde {label}", f"f:return:{code}")])
        rows.append([("🔄 Otro aeropuerto", "f:return_other")])
        return rows
    if draft.step == "confirm":
        return [[("✅ Guardar alerta", "save"), ("✖️ Cancelar", "cancel")]]
    return None


def apply_text(draft: Draft, text: str, *, today: date | None = None) -> tuple[Draft, str | None]:
    """Advance the draft with a typed answer. Returns ``(draft, error)``."""
    today = today or date.today()
    raw = text.strip()
    if _fold(raw) in CANCEL_WORDS:
        return draft, "cancel"

    if draft.step == "choose":
        target = draft.choose_target or "origin"
        draft.step, draft.options, draft.choose_target = target, (), None
        return apply_text(draft, text, today=today)

    if draft.step == "origin":
        code, label = _resolve(raw)
        if code is not None:
            if alias_is_guess(raw, code):
                return _ask_to_confirm(draft, "origin", code, raw), None
            _set_origin(draft, code, label or format_airport(code))
            return draft, None
        country = country_code(raw)
        if country:
            _set_country_origin(draft, country)
            return draft, None
        options = _place_options(raw)
        if len(options) == 1:
            code, label = options[0]
            if _is_guess(_ranked_kind(raw, code)):
                return _ask_to_confirm(draft, "origin", code, raw), None
            if code in COUNTRIES:
                _set_country_origin(draft, code)
            else:
                _set_origin(draft, code, format_airport(code))
            return draft, None
        if options:
            draft.step, draft.choose_target, draft.query = "choose", "origin", raw
            draft.options = tuple(options)
            return draft, None
        return (
            draft,
            "No conozco ese aeropuerto. Prueba con la ciudad (Madrid), el código IATA (MAD)"
            " o un país (España).",
        )

    if draft.step == "destination":
        if _fold(raw) in ANYWHERE_WORDS:
            draft.destination, draft.destination_country = None, None
            draft.destination_label, draft.step = None, "month"
            return draft, None
        country = country_code(raw)
        if country:
            _set_country_destination(draft, country)
            return draft, None
        code, label = _resolve(raw)
        if code is not None and alias_is_guess(raw, code):
            return _ask_to_confirm(draft, "destination", code, raw), None
        if code is None:
            options = _place_options(raw)
            if len(options) == 1:
                picked, _ = options[0]
                if _is_guess(_ranked_kind(raw, picked)):
                    return _ask_to_confirm(draft, "destination", picked, raw), None
                if picked in COUNTRIES:
                    _set_country_destination(draft, picked)
                    return draft, None
                code, label = picked, format_airport(picked)
            elif options:
                draft.step, draft.choose_target, draft.query = "choose", "destination", raw
                draft.options = tuple(options)
                return draft, None
            else:
                return (
                    draft,
                    "No conozco ese destino. Prueba con la ciudad (Roma) o el código (FCO), "
                    "o pulsa «Donde sea».",
                )
        if code in (draft.origin_codes or (draft.origin,)):
            return draft, "Origen y destino son el mismo aeropuerto. Dime otro destino."
        _set_destination(draft, code, label or format_airport(code))
        return draft, None

    if draft.step == "month":
        month = parse_month(raw, today)
        if month is None:
            month = parse_month(_strip_window_words(raw), today)
        if month is None:
            return (
                draft,
                "No entiendo ese mes. Escríbelo como <b>2027-03</b>, <b>marzo</b> "
                "o <b>próximo mes</b>.",
            )
        if _month_passed(month, today):
            return draft, "Ese mes ya pasó. Dime uno de este mes en adelante."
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
        amount, price_error = parse_price(raw)
        if amount is not None and price_error is None:
            draft.day_from, draft.day_to = _month_bounds(draft.month or "")
            draft.max_price, draft.step = amount, "trip"
            return draft, None
        if _fold(raw) in ANYWHERE_WORDS or _fold(raw) in {"todo el mes", "todo", "mes completo"}:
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
            return draft, "No entiendo ese rango. Prueba <b>23-30</b> o <b>23/12 a 2/1</b>."
        draft.day_from, draft.day_to = window
        draft.step = "weekdays"
        return draft, None

    if draft.step == "weekdays":
        try:
            days = parse_weekdays(raw)
        except ValueError:
            days = None
            if _fold(raw) not in {"cualquiera", "cualquier dia", "todos", "ninguno", "no"}:
                return (
                    draft,
                    "No entiendo esos días. Prueba <b>lun-jue</b>, <b>finde</b>"
                    " o <b>cualquier día</b>.",
                )
        draft.weekdays = days
        draft.step = "budget"
        return draft, None

    if draft.step == "budget":
        value, error = parse_price(raw)
        if error:
            return draft, error
        draft.max_price, draft.step = value, "trip"
        return draft, None

    if draft.step == "trip":
        return draft, "Elige una opción con los botones de abajo."

    if draft.step == "return_city":
        code, label = _resolve(raw)
        if code is None:
            matches = search_airports(raw, limit=1)
            if matches:
                code, label = matches[0]
        if code is None:
            return (
                draft,
                "No conozco ese aeropuerto. Prueba con la ciudad (Milán) o el código (MXP).",
            )
        if code == draft.destination:
            return draft, "Ese es el destino; la vuelta saldría del mismo sitio."
        draft.return_from, draft.return_label, draft.step = code, label, "confirm"
        return draft, None

    if draft.step == "return_from":
        return draft, "Elige con los botones: mismo aeropuerto u otro."

    return draft, "Pulsa «Guardar alerta» o «Cancelar»."


def apply_callback(draft: Draft, data: str) -> tuple[Draft, str | None]:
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
            return draft, "Opción no válida."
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
                _set_country_origin(draft, code)
            else:
                _set_origin(draft, code, format_airport(code))
        else:
            if code in COUNTRIES:
                _set_country_destination(draft, code)
            elif code in (draft.origin_codes or (draft.origin,)):
                draft.step = "choose"
                return draft, "Ese es el aeropuerto de salida. Elige otro destino."
            else:
                _set_destination(draft, code, format_airport(code))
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
        return _calendar_callback(draft, data.removeprefix("cal:"))

    if data.startswith("win:") and draft.step == "window":
        window_option = data.split(":", 1)[1]
        if window_option == "custom":
            return draft, "Escribe el rango: <b>23-30</b>, <b>23/12 a 2/1</b>…"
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
                _set_country_origin(draft, pending_code or "")
            else:
                _set_origin(draft, pending_code or "", pending_label or "")
        else:
            if pending_code in COUNTRIES:
                _set_country_destination(draft, pending_code or "")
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
        draft.return_label = format_airport(code).split(" (")[0]
        draft.step = "confirm"
        return draft, None

    if data == "return_same" and draft.step == "return_from":
        draft.return_from, draft.return_label, draft.step = None, None, "confirm"
        return draft, None

    if data == "return_other" and draft.step == "return_from":
        draft.step = "return_city"
        return draft, None
    return draft, "Ese botón ya no aplica. Usa /new para empezar de cero."
