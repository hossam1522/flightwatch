"""Conversation state machine: drafts in, a :class:`Watch` out.

Every transition here is a pure function. That keeps the chat flow readable and
lets the tests drive the whole conversation without a token or a network.
"""

from __future__ import annotations

import calendar
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from ..corridors import suggest_return
from ..countries import (
    COUNTRIES,
    airports_of,
    country_code,
    country_name,
    search_countries,
)
from ..models import Watch
from ..weekdays import format_weekdays, parse_weekdays
from .airports import (
    alias_is_guess,
    format_airport,
    rank_airports,
    resolve_airport,
    search_airports,
)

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

MONTH_NAMES = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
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
    "no",
    "-",
    "ninguno",
    "ninguna",
    "any",
}
CANCEL_WORDS = {"cancelar", "cancel", "salir", "exit"}

TRIP_OPTIONS = {
    "one": (False, None),
    "3-5": (True, (3, 5)),
    "6-8": (True, (6, 8)),
}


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

    def route(self) -> str:
        origins = "/".join(self.origin_codes or ((self.origin,) if self.origin else ()))
        if self.destination_country:
            return f"{origins} → {self.destination_label}"
        if self.anywhere:
            return f"{origins} → donde sea"
        return f"{origins} → {self.destination}"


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
        rows = []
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
            _set_origin(draft, code, label)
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
            draft.options = options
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
                draft.options = options
                return draft, None
            else:
                return (
                    draft,
                    "No conozco ese destino. Prueba con la ciudad (Roma) o el código (FCO), "
                    "o pulsa «Donde sea».",
                )
        if code in (draft.origin_codes or (draft.origin,)):
            return draft, "Origen y destino son el mismo aeropuerto. Dime otro destino."
        _set_destination(draft, code, label)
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
            options = search_airports(raw, limit=1)
            if options:
                code, label = options[0]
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
        draft.cal_month = draft.month or date.today().strftime("%Y-%m")
        draft.cal_start = None
        draft.step = "calendar"
        return draft, None

    if data.startswith("cal:") and draft.step == "calendar":
        return _calendar_callback(draft, data.removeprefix("cal:"))

    if data.startswith("win:") and draft.step == "window":
        option = data.split(":", 1)[1]
        if option == "custom":
            return draft, "Escribe el rango: <b>23-30</b>, <b>23/12 a 2/1</b>…"
        window = _window_bounds(draft.month or "", option)
        draft.day_from, draft.day_to = window
        draft.step = "weekdays"
        return draft, None

    if data.startswith("wd:") and draft.step == "weekdays":
        option = data.split(":", 1)[1]
        if option == "any":
            draft.weekdays = None
        elif option == "weekend":
            draft.weekdays = (5, 6)
        else:
            draft.weekdays = parse_weekdays(option)
        draft.step = "budget"
        return draft, None

    if data in {"yes", "no"} and draft.step == "confirm_place":
        target = draft.choose_target or "origin"
        code, label = draft.pending_code, draft.pending_label
        draft.pending_code, draft.pending_label, draft.query = None, None, None
        if data == "no":
            draft.step = target
            return draft, None
        if target == "origin":
            if code in COUNTRIES:
                _set_country_origin(draft, code)
            else:
                _set_origin(draft, code or "", label or "")
        else:
            if code in COUNTRIES:
                _set_country_destination(draft, code)
            else:
                _set_destination(draft, code or "", label or "")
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


def to_watch(
    draft: Draft, *, today: date | None = None, providers: tuple[str, ...] = ("ryanair",)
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
    return Watch(
        name=f"{draft.route()} · {month_label(draft.month)}",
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
        market="es-es",
        return_from=draft.return_from,
        # Two offers per search is plenty in a chat; more feels like spam.
        max_alerts=2,
    )


def summary(draft: Draft) -> str:
    """What the user is about to save, in their own words."""
    lines = [f"<b>{draft.route()}</b>"]
    if draft.origin_label:
        lines.append(f"🛫 {draft.origin_label}")
    if draft.destination_label:
        lines.append(f"🛬 {draft.destination_label}")
    if draft.month:
        if draft.day_from and draft.day_to:
            span = f"{draft.day_from.day} {MONTHS[draft.day_from.month - 1]}"
            if draft.day_from.month != draft.day_to.month:
                span += f" – {draft.day_to.day} {MONTHS[draft.day_to.month - 1]}"
            elif draft.day_from.day != draft.day_to.day:
                span += f" – {draft.day_to.day}"
            lines.append(f"🗓 {month_label(draft.month)}, del {span}")
        else:
            lines.append(f"🗓 {month_label(draft.month)} (todo el mes)")
    if draft.weekdays:
        lines.append(f"📅 sale {format_weekdays(draft.weekdays)}")
    if draft.max_price is not None:
        lines.append(f"💸 máximo {fmt_price(draft.max_price)} por persona")
    else:
        lines.append("💸 sin límite de precio: aviso de bajadas")
    if draft.round_trip:
        low, high = draft.trip_days or (0, 0)
        extra = (
            f" · vuelta desde {draft.return_label or draft.return_from}"
            if draft.return_from
            else ""
        )
        lines.append(f"🔁 ida y vuelta, {low}-{high} noches{extra}")
    else:
        lines.append("➡️ solo ida")
    lines.append("\n¿La guardo?")
    return "\n".join(lines)


def fmt_price(amount: Decimal) -> str:
    """45.00 → '45 €', 44.98 → '44,98 €'."""
    text = f"{amount:.2f}".rstrip("0").rstrip(".").replace(".", ",")
    return f"{text} €"


def month_label(month: str) -> str:
    year, number = (int(part) for part in month.split("-"))
    return f"{MONTHS[number - 1]} {year}"


def parse_month(text: str, today: date) -> str | None:
    """Parse ``2027-03``, ``03/2027``, ``marzo``, ``marzo 2027``, ``próximo mes``."""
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
            match = re.fullmatch(r"([a-z]+)(?: de)?(?: (\d{4}))?", value)
            if not match:
                return None
            name, year_text = match.group(1), match.group(2)
            month = _month_from_name(name)
            if month is None:
                return None
            year = int(year_text) if year_text else today.year
            if year_text is None and (year, month) < (today.year, today.month):
                year += 1
    if not 1 <= month <= 12 or not 2000 <= year <= 2100:
        return None
    return f"{year:04d}-{month:02d}"


def parse_price(text: str) -> tuple[Decimal | None, str | None]:
    """Parse a budget. ``(None, None)`` means "no limit", which is valid."""
    value = text.strip().lower().replace("€", "").replace("eur", "").strip()
    if _fold(value) in NO_LIMIT_WORDS:
        return None, None
    try:
        amount = Decimal(value.replace(",", "."))
    except InvalidOperation:
        return None, "Necesito un número, por ejemplo <b>45</b> (o <b>sin límite</b>)."
    if amount <= 0:
        return None, "El presupuesto tiene que ser mayor que cero."
    if amount > 10000:
        return None, "Ese presupuesto es altísimo; escribe un número por debajo de 10000."
    return amount.quantize(Decimal("0.01")), None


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


def _ask_to_confirm(draft: Draft, target: str, code: str, raw: str) -> Draft:
    draft.step, draft.choose_target, draft.query = "confirm_place", target, raw
    draft.pending_code = code
    draft.pending_label = format_airport(code) if code not in COUNTRIES else country_name(code)
    draft.options = ()
    return draft


def _place_options(text: str) -> tuple[tuple[str, str], ...]:
    """Buttons for an inexact answer: countries, then real matches, then guesses.

    A bare 3-letter code that is not in the table is offered last and labelled
    unchecked, so "Mal" never becomes the airport MAL behind the user's back.
    """
    countries = search_countries(text, limit=2)
    ranked = rank_airports(text, limit=8)
    strong = [(code, label) for code, label, kind in ranked if kind in {"exact", "prefix"}]
    weak = [(code, label) for code, label, kind in ranked if kind in {"alias", "fuzzy"}]
    options = list(countries) if countries and not strong else list(countries) + (strong or weak)
    upper = text.strip().upper()
    if len(upper) == 3 and upper.isalpha() and all(code != upper for code, _label in options):
        options.append((upper, f"{upper} · código sin verificar"))
    return tuple(options[:8])


def _set_origin(draft: Draft, code: str, label: str) -> None:
    draft.origin, draft.origin_codes = code, (code,)
    draft.origin_label, draft.step = label, "destination"
    draft.options, draft.query = (), None


def _set_country_origin(draft: Draft, country: str) -> None:
    codes = airports_of(country, limit=4)
    draft.origin, draft.origin_codes = codes[0], codes
    draft.origin_label = f"{country_name(country)} ({', '.join(codes)})"
    draft.step = "destination"
    draft.options, draft.query = (), None


def _set_destination(draft: Draft, code: str, label: str) -> None:
    draft.destination, draft.destination_country = code, None
    draft.destination_label, draft.step = label, "month"
    draft.options, draft.query = (), None


def _set_country_destination(draft: Draft, country: str) -> None:
    draft.destination, draft.destination_country = None, country
    draft.destination_label, draft.step = country_name(country), "month"
    draft.options, draft.query = (), None


def _resolve(text: str) -> tuple[str | None, str | None]:
    result = resolve_airport(text, prefix=False, raw=False)
    if result is None:
        return None, None
    return result


BLANK = (" ", "f:cal:noop")


def _calendar_keyboard(draft: Draft, today: date) -> list[list[tuple[str, str]]]:
    """A month grid: header, weekday initials, days, and a footer."""
    month = draft.cal_month or today.strftime("%Y-%m")
    year, number = (int(part) for part in month.split("-"))
    prev_year, prev_month = _shift_month(year, number, -1)
    next_year, next_month = _shift_month(year, number, 1)
    rows: list[list[tuple[str, str]]] = [
        [
            ("◀️", f"f:cal:nav:{prev_year:04d}-{prev_month:02d}"),
            (month_label(month), "f:cal:noop"),
            ("▶️", f"f:cal:nav:{next_year:04d}-{next_month:02d}"),
        ],
        [(initial, "f:cal:noop") for initial in ("L", "M", "X", "J", "V", "S", "D")],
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
    footer: list[tuple[str, str]] = [("🗓 Todo el mes", f"f:cal:month:{month}")]
    if draft.cal_start:
        footer.insert(0, ("↩️ Empezar de nuevo", "f:cal:reset"))
    rows.append(footer)
    return rows


def _calendar_callback(draft: Draft, action: str) -> tuple[Draft, str | None]:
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
            return draft, "Ese día ya pasó. Elige uno de hoy en adelante."
        if draft.cal_start is None:
            draft.cal_start = picked
            draft.month = f"{picked.year:04d}-{picked.month:02d}"
            return draft, None
        start, end = sorted((draft.cal_start, picked))
        draft.day_from, draft.day_to = start, end
        draft.month = f"{start.year:04d}-{start.month:02d}"
        draft.cal_start, draft.step = None, "weekdays"
    return draft, None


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
    ):
        value = value.replace(phrase, "")
    return value.strip()


def _window_shortcut(text: str, month: str) -> tuple[date, date] | None:
    value = _fold(text)
    if "ultima semana" in value or "finales del mes" in value:
        return _window_bounds(month, "last")
    if "primera semana" in value or "principios del mes" in value:
        return _window_bounds(month, "first")
    return None


def parse_date_range(text: str, month: str) -> tuple[date, date] | None:
    """``23-30``, ``del 23 al 30``, ``23/12 a 2/1``, ``23 dic - 2 ene``."""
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
        r"(\d{1,2})\s*[/-]\s*(\d{1,2})\s*(?:a|al|hasta|-|–)\s*(\d{1,2})\s*[/-]\s*(\d{1,2})",
        value,
    )
    if match:
        day_a, month_a, day_b, month_b = (int(part) for part in match.groups())
        start = build(day_a, month_a, year)
        end = build(day_b, month_b, year)
        return ordered(start, end)

    match = re.search(
        r"(\d{1,2})\s*(?:de\s*)?([a-z]+)\s*(?:a|al|hasta|-|–)\s*(\d{1,2})\s*(?:de\s*)?([a-z]+)",
        value,
    )
    if match:
        day_a, name_a, day_b, name_b = match.groups()
        month_a = _month_from_name(name_a)
        month_b = _month_from_name(name_b)
        if month_a and month_b:
            start = build(int(day_a), month_a, year)
            end = build(int(day_b), month_b, year)
            return ordered(start, end)

    match = re.search(r"(\d{1,2})\s*(?:a|al|hasta|-|–)\s*(\d{1,2})", value)
    if match:
        day_a, day_b = int(match.group(1)), int(match.group(2))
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
