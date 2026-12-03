"""Bilingual message catalog (English default, Spanish preserved verbatim).

The public repo and CLI are English-first, while the owner's instance runs with
``FLIGHTWATCH_LANG=es``. Keeping all user-visible strings here lets both UIs
stay in sync: an import-time check fails loudly if either catalog drops a key.
"""

from __future__ import annotations

LANGS = ("en", "es")
DEFAULT_LANG = "en"

STRINGS: dict[str, dict[str, str]] = {
    "en": {
        # -- commands --------------------------------------------------------
        "cmd_new": "New flight alert",
        "cmd_list": "My alerts",
        "cmd_check": "Search now",
        "cmd_historial": "Saved prices",
        "cmd_status": "Status and providers",
        "cmd_interval": "Check interval",
        "cmd_cancel": "Cancel current input",
        "cmd_borrar": "Delete my data",
        "cmd_help": "Help",
        # -- onboarding / help ----------------------------------------------
        "welcome": (
            "👋 <b>FlightWatch</b>\n\n"
            "I watch flights for you and message you here when a fare matches what you asked for.\n"
            "To see what's available right now, tap «🔎 Now» or /check: I'll show\n"
            "everything that matches, new or not.\n\n"
            "<b>How it works</b>\n"
            "1. /new → origin, destination, month and budget\n"
            "2. I check your routes every {interval} min\n"
            "3. I notify you only when it's new or truly drops\n\n"
            "No signup and no fees: I give you the fare and a link to book wherever you want."
        ),
        "help": (
            "<b>Create</b>\n"
            "/new — new alert, in four questions\n"
            "· City, code or country: <i>Malaga</i>, <i>AGP</i>, <i>Italy</i>.\n"
            "· Partial words show options; if I have to guess, I'll ask.\n"
            "· «Anywhere» watches every destination from the provider.\n"
            '· Dates: a month, a week ("last week of december"), two days or the calendar 📅.\n'
            "· Departure days: mon-thu, weekend, fri-mon… I calculate the return from the nights.\n"
            "· Open-jaw round trips: fly into Rome and return from Milan.\n\n"
            "<b>Manage</b>\n"
            "/check — search now and see everything that matches right now (new or seen)\n"
            "/list — view, pause, search, edit or delete\n"
            "  · ✏️ Edit changes price, dates or days without creating another alert\n"
            "  · /historial 3 — saved prices and lowest seen for alert 3\n"
            "/check — search right now\n"
            "/interval 60 — how often in minutes I check (30-1440)\n"
            "/cancel — cancel what you're typing\n"
            "/borrar — delete your alerts, history and record\n\n"
            "<b>Tips</b>\n"
            "· Budget: a number, or «no limit» if you only want price-drop alerts.\n"
            "· Prices are per traveller, round trip when requested.\n"
            "· If a day has nothing, I keep watching: I'll message you with the best price seen.\n"
            "· At night alerts still arrive, just silently. If you want none at all,\n"
            "  mute this chat in Telegram: I keep watching and prices stay saved.\n\n"
            "I only check public fares (Ryanair and Travelpayouts). No HTML scraping."
        ),
        # -- flow prompts ----------------------------------------------------
        "ask_origin": (
            "Which airport are you flying from?\n"
            "Type it however you like: <b>Madrid</b>, <b>MAD</b>, <b>Malaga</b>, or a country "
            "(<b>Spain</b>). Partial words show matching options."
        ),
        "ask_destination": (
            "From: <b>{origin}</b> ✅\n\n"
            "Where to?\nA city or code (<b>Rome</b>, <b>FCO</b>), a country "
            "(<b>Italy</b>), or tap «Anywhere». Partial words show options."
        ),
        "ask_month": (
            "Destination: <b>{where}</b> ✅\n\n"
            "Which month?\n"
            "Any of these work: <b>march</b> · <b>march 2027</b> · "
            "<b>2027-03</b> · <b>03/2027</b> · <b>next month</b>.\n"
            "Or tap a month, or <b>📅 Calendar</b> to pick exact days."
        ),
        "ask_calendar_end": (
            "Start: <b>{start}</b>\nNow tap the last day of the trip (or tap the same day)."
        ),
        "ask_calendar_start": (
            "📅 <b>Which days?</b>\nTap the first day, then the last. The arrows change months."
        ),
        "ask_window": (
            "The whole month or specific days?\n"
            "Tap an option or type a range (<b>23-30</b>, "
            "<b>23/12 to 2/1</b>, <b>last week</b>)."
        ),
        "ask_weekdays": (
            "Any preferred departure days?\n"
            "Works with things like <b>Mon-Thu</b> or <b>Fri-Tue</b>: "
            "I filter your outbound day and compute the return from the nights."
        ),
        "ask_confirm_place": (
            "Did you mean <b>{label}</b> ({code})?\n"
            "You typed «{query}», so I'd rather confirm before continuing."
        ),
        "ask_budget": (
            "Maximum budget per traveller, return included?\n"
            "For example <b>45</b>, or <b>no limit</b> if you only want price-drop alerts."
        ),
        "ask_trip": "Round trip or one way?",
        "ask_return_from": (
            "Does the return leave from the same airport you land at?\n"
            "If you fly back from another city (for example, land in Rome and fly back "
            "from Milan), I'll search both legs separately."
        ),
        "ask_return_city": (
            "Which airport are you flying back from? Type it: <b>Milan</b>, <b>MXP</b>…"
        ),
        "ask_choose": "I don't have «{query}» as an exact match. Here is what I found:",
        # -- flow / summary / places / calendar ------------------------------
        "anywhere_lower": "anywhere",
        "unverified_code": "unverified code",
        "summary_dates_span": "🗓 {month}, {span}",
        "summary_dates_all": "🗓 {month} (all month)",
        "summary_weekdays": "📅 departs {days}",
        "summary_budget": "💸 max {price} per traveller",
        "summary_no_budget": "💸 no price limit: notify on drops",
        "summary_return_from": " · return from {place}",
        "summary_round_trip": "🔁 round trip, {low}-{high} nights{extra}",
        "summary_one_way": "➡️ one way",
        "summary_save_prompt": "\nSave this alert?",
        # -- flow buttons ----------------------------------------------------
        "btn_anywhere": "🌍 Anywhere",
        "btn_calendar": "📅 Calendar",
        "btn_all_month": "🗓 All month",
        "btn_cal_reset": "↩️ Start over",
        "btn_first_week": "⏪ First week",
        "btn_last_week": "⏩ Last week",
        "btn_custom_dates": "📝 Custom dates",
        "btn_any_day": "Any day",
        "btn_mon_thu": "Mon–Thu",
        "btn_fri_mon": "Fri–Mon",
        "btn_weekend": "Weekend",
        "btn_one_way": "One way",
        "btn_nights_3_5": "3-5 nights",
        "btn_nights_6_8": "6-8 nights",
        "btn_confirm_yes": "✅ Yes, that one",
        "btn_confirm_no": "🔍 No, search again",
        "btn_search_again": "✏️ Search again",
        "btn_return_same": "↩️ Same airport",
        "btn_return_corridor": "↩️ From {label}",
        "btn_return_other": "🔄 Another airport",
        "btn_save_alert": "✅ Save alert",
        "btn_cancel": "✖️ Cancel",
        # -- flow & parsing errors ------------------------------------------
        "err_unknown_origin": (
            "I don't recognise that airport. Try a city (Madrid), IATA code (MAD) "
            "or country (Spain)."
        ),
        "err_unknown_destination": (
            "I don't recognise that destination. Try a city (Rome), code (FCO), or tap «Anywhere»."
        ),
        "err_same_origin_dest": (
            "Origin and destination are the same airport. Pick another destination."
        ),
        "err_unknown_month": (
            "I don't understand that month. Try <b>2027-03</b>, <b>march</b> or <b>next month</b>."
        ),
        "err_past_month": "That month has already passed. Pick this month or later.",
        "err_past_day": "That day has already passed. Pick one from today onwards.",
        "err_unknown_window": (
            "I don't understand that range. Try <b>23-30</b> or <b>23/12 to 2/1</b>."
        ),
        "err_unknown_weekdays": (
            "I don't understand those days. Try <b>mon-thu</b>, <b>weekend</b> or <b>any day</b>."
        ),
        "err_price_nan": "I need a number, for example <b>45</b> (or <b>no limit</b>).",
        "err_price_nonpositive": "The budget must be greater than zero.",
        "err_price_too_high": "That budget is way too high; enter a number below 10000.",
        "err_use_trip_buttons": "Choose an option using the buttons below.",
        "err_unknown_return_city": (
            "I don't recognise that airport. Try a city (Milan) or code (MXP)."
        ),
        "err_return_same_as_dest": (
            "That's your destination; the return would leave from the same place."
        ),
        "err_use_return_buttons": "Choose with the buttons: same airport or another.",
        "err_use_save_buttons": "Tap «Save alert» or «Cancel».",
        "err_invalid_option": "Invalid option.",
        "err_pick_same_as_origin": "That's the departure airport. Pick another destination.",
        "err_win_custom": "Type the range: <b>23-30</b>, <b>23/12 to 2/1</b>…",
        "err_stale_button": "That button no longer applies. Use /new to start over.",
        # -- app messages & buttons -----------------------------------------
        "watchdog_stale": (
            "🚨 The bot has had no activity for {minutes} min. Check the container or token."
        ),
        "no_draft_hint": (
            "I don't follow 🙂 Use /new to create an alert or /help to see what I can do."
        ),
        "nothing_deleted": "Nothing deleted.",
        "flow_cancelled": "Cancelled. Whenever you're ready, /new.",
        "step_expired": "That step has expired. Use /new to start.",
        "nothing_to_save": "Nothing to save. /new to start.",
        "incomplete_draft": "Some details are missing. Let's start over: /new.",
        "no_limit": "no limit",
        "saved_watch": (
            "✅ Alert saved\n\n<b>{name}</b>\n"
            "🗓 {date_from} → {date_to}\n"
            "💸 max {budget} · every {interval} min\n\n"
            "I'll message you here as soon as I spot something. You can run a search right now:"
        ),
        "btn_search_now": "🔍 Search now",
        "btn_my_alerts": "📋 My alerts",
        "list_empty": "You don't have any alerts yet.\n/new and you'll have one in four questions.",
        "btn_new_alert": "➕ New alert",
        "list_header": "<b>Your alerts</b>",
        "status_active": "✅ active",
        "status_paused": "⏸ paused",
        "trip_round": "round trip · {low}-{high} nights",
        "trip_return_suffix": " from {return_from}",
        "trip_one_way": "one way",
        "best_seen_line": "\n🏷 Best seen: {price} ({destination}, {day})",
        "btn_pause": "⏸ Pause",
        "btn_resume": "▶️ Resume",
        "btn_check_now": "🔍 Search now",
        "btn_delete": "🗑 Delete",
        "btn_edit": "✏️ Edit",
        "btn_share": "🔗 Share",
        "alert_gone": "That alert no longer exists.",
        "edit_detail_price": "max price {budget}",
        "edit_err_dates": (
            "I don't understand those dates. Try <b>december</b>, "
            "<b>last week of december</b> or <b>23/12 to 2/1</b>."
        ),
        "edit_detail_dates": "from {start} to {end}",
        "edit_err_days": (
            "I don't understand those days. Try <b>mon-thu</b>, <b>weekend</b> or <b>any day</b>."
        ),
        "edit_detail_days": "departs {days}",
        "any_day_lower": "any day",
        "edit_updated": "✅ Updated: <b>{name}</b>\n{detail}",
        "edit_prompt": "<b>{name}</b>\nWhat do you want to change?",
        "btn_edit_price": "💸 Price",
        "btn_edit_dates": "🗓 Dates",
        "btn_edit_days": "📅 Departure days",
        "btn_back": "↩️ Back",
        "edit_ask_price": (
            "Max price per traveller for <b>{name}</b>\nType it (<b>60</b>) or <b>no limit</b>."
        ),
        "edit_ask_dates": (
            "New dates?\n<b>december</b> · <b>last week of december</b> · <b>23/12 to 2/1</b>"
        ),
        "edit_ask_days": (
            "Which departure days? <b>mon-thu</b>, <b>weekend</b>, "
            "<b>fri-mon</b> or <b>any day</b>."
        ),
        "paused_watch": "⏸ Paused: <b>{name}</b>",
        "resumed_watch": "▶️ Resumed: <b>{name}</b>",
        "confirm_delete_watch": "Delete <b>{name}</b>?",
        "btn_yes_delete": "Yes, delete",
        "btn_no": "No",
        "watch_deleted": "🗑 Deleted.",
        "share_missing": "That link no longer exists. You can create your alert with /new.",
        "share_copied": (
            "✅ Copied alert <b>{name}</b>\nI'll check it on your schedule and notify only you."
        ),
        "share_unavailable": "I can't generate the link right now; try again in a bit.",
        "share_link": (
            "🔗 <b>{name}</b>\n<code>{link}</code>\n\n"
            "Anyone who opens it gets a copy of this alert in their chat."
        ),
        "nudge_header": "👀 <b>Still watching</b>",
        "nudge_row": "· {name} — {seen} checks, lowest {price}",
        "nudge_footer": (
            "\nNothing dropped below your cap this week. If the cap is too tight, "
            "update it in /list → ✏️ Edit."
        ),
        "history_no_watches": "No saved prices yet: create an alert with /new.",
        "history_bad_index": "There is no alert #{index}. /list to see yours.",
        "history_no_checks": "I haven't checked any of your alerts yet.",
        "history_empty_watch": "No saved prices yet for <b>{name}</b>.",
        "history_detail_row": "· {trip} · {price} · {provider} · seen {when}",
        "history_detail_min": "\n🥇 Lowest of these {count}: {cheapest}",
        "history_header": "<b>Saved prices</b>",
        "history_row_empty": "{index}. {name} — no data yet",
        "history_last_stamp": ", last {when}",
        "history_row": "{index}. <b>{name}</b>\n   lowest {cheapest} · {seen} prices{stamp}",
        "history_footer": "\n/historial 1 for details on the first one.",
        "stats_admin_only": "That command is for the bot admin only.",
        "stats_header": "<b>Bot stats</b>",
        "stats_users": "· Users: {count}",
        "stats_active_watches": "· Active alerts: {count}",
        "stats_sources_header": "<b>Sources</b>",
        "provider_no_key": "⚠️ no key",
        "status_header": "<b>Status</b>",
        "status_watches": "· Alerts: {active} active of {total}",
        "status_interval": "· Checking every {interval} min",
        "status_mode": "· Mode: {mode}",
        "status_channel": "· Channel: {channel}",
        "channel_off": "off",
        "status_providers": "· Providers: {providers}",
        "status_last_check": "· Last check: {when}",
        "status_last_none": "· Last check: none yet",
        "status_best_seen": "· Best seen: {best}",
        "check_no_watches": "No active alerts to search. /new to create one.",
        "check_searching": "🔍 Searching…",
        "check_new_above": "New fares above. And here is everything matching right now:",
        "snapshot_header": "🔎 <b>Right now</b>",
        "snapshot_empty": "Nothing matches your alerts right now.",
        "snapshot_sent_on": " · sent on {when}",
        "btn_now": "🔎 Now",
        "cancel_nothing": "Nothing in progress.",
        "cancel_ok": "Cancelled.",
        "version_line": "FlightWatch {version}\n{users} users · {watches} active alerts",
        "unknown_command": "I don't know that command. /help for the list.",
        "forget_prompt": "This deletes your alerts, price history and bot record.\nAre you sure?",
        "btn_yes_delete_all": "Yes, delete all",
        "forget_done": "🗑 All deleted. If you come back, /start to begin fresh.",
        "interval_current": (
            "I currently check your routes every {interval} min.\n"
            "Change it with /interval 90 (minimum 30, maximum 1440)."
        ),
        "interval_bad_arg": "I need a number of minutes: /interval 90",
        "interval_out_of_range": (
            "Between 30 and 1440 minutes (24 h). Nothing more aggressive, please."
        ),
        "interval_updated": "✅ I'll check your routes every {minutes} min.",
        "by_index_no_watches": "You have no alerts. /new to create one.",
        "by_index_bad_arg": "Tell me which one: {command} 1 (see /list for numbers).",
        "by_index_missing": "There is no alert #{index}. /list to see yours.",
        "resumed_watch_short": "▶️ Active: <b>{name}</b>",
    },
    "es": {
        # -- commands --------------------------------------------------------
        "cmd_new": "Nueva alerta de vuelo",
        "cmd_list": "Mis alertas",
        "cmd_check": "Buscar ahora",
        "cmd_historial": "Precios guardados",
        "cmd_status": "Estado y proveedores",
        "cmd_interval": "Cada cuánto avisar",
        "cmd_cancel": "Cancelar lo que estoy escribiendo",
        "cmd_borrar": "Borrar mis datos",
        "cmd_help": "Ayuda",
        # -- onboarding / help ----------------------------------------------
        "welcome": (
            "👋 <b>FlightWatch</b>\n\n"
            "Vigilo vuelos por ti y te escribo aquí cuando aparece una tarifa que encaja con "
            "lo que pediste.\n"
            "Si quieres ver lo que hay ahora, pulsa «🔎 Ahora» o /check: te enseño\n"
            "todo lo que encaja, sea nuevo o no.\n\n"
            "<b>Cómo funciona</b>\n"
            "1. /new → origen, destino, mes y presupuesto\n"
            "2. Reviso tus rutas cada {interval} min\n"
            "3. Te aviso solo si es nuevo o si baja de verdad\n\n"
            "Sin registro y sin comisiones: te doy el dato y un enlace para reservar donde quieras."
        ),
        "help": (
            "<b>Crear</b>\n"
            "/new — alerta nueva, en cuatro preguntas\n"
            "· Ciudad, código o país: <i>Málaga</i>, <i>AGP</i>, <i>Italia</i>.\n"
            "· Con media palabra te enseño opciones; si tengo que adivinar, te lo pregunto.\n"
            "· «Donde sea» vigila todos los destinos del proveedor.\n"
            "· Fechas: un mes, una semana («última semana de diciembre»), dos días o "
            "el calendario 📅.\n"
            "· Días de salida: lun-jue, finde, vie-lun… la vuelta la calculo con las noches.\n"
            "· Ida y vuelta en triángulo: llegas a Roma y vuelves desde Milán.\n\n"
            "<b>Gestionar</b>\n"
            "/check — buscar ya y ver todo lo que encaja ahora (nuevo o repetido)\n"
            "/list — ver, pausar, buscar, editar o borrar\n"
            "  · ✏️ Editar cambia precio, fechas o días sin crear otra alerta\n"
            "  · /historial 3 — precios guardados y mínimo de la alerta 3\n"
            "/check — buscar ahora mismo\n"
            "/interval 60 — cada cuántos minutos reviso (30-1440)\n"
            "/cancel — cancelar lo que estás escribiendo\n"
            "/borrar — borrar tus alertas, historial y registro\n\n"
            "<b>Trucos</b>\n"
            "· Presupuesto: un número, o «sin límite» si solo quieres que te avise de bajadas.\n"
            "· Los precios son por persona, ida y vuelta cuando la pides.\n"
            "· Si un día no hay nada, sigo mirando: te escribo con el mejor precio visto.\n"
            "· Por la noche los avisos llegan igual, pero sin sonido. Si no quieres ninguno,\n"
            "  silencia este chat en Telegram: sigo vigilando y los precios quedan guardados.\n\n"
            "Solo consulto tarifas públicas (Ryanair y Travelpayouts). Nada de scraping de HTML."
        ),
        # -- flow prompts ----------------------------------------------------
        "ask_origin": (
            "¿Desde qué aeropuerto sales?\n"
            "Escríbelo como quieras: <b>Madrid</b>, <b>MAD</b>, <b>Málaga</b>, o un país "
            "(<b>España</b>). Si escribes a medias, te enseño lo que hay."
        ),
        "ask_destination": (
            "Salida: <b>{origin}</b> ✅\n\n"
            "¿A dónde vamos?\nUna ciudad o código (<b>Roma</b>, <b>FCO</b>), un país "
            "(<b>Italia</b>) o pulsa «Donde sea». Con media palabra te enseño opciones."
        ),
        "ask_month": (
            "Destino: <b>{where}</b> ✅\n\n"
            "¿Para qué mes?\n"
            "Vale cualquiera de estas formas: <b>marzo</b> · <b>marzo 2027</b> · "
            "<b>2027-03</b> · <b>03/2027</b> · <b>próximo mes</b>.\n"
            "O pulsa un mes, o <b>📅 Calendario</b> para marcar los días exactos."
        ),
        "ask_calendar_end": (
            "Inicio: <b>{start}</b>\nAhora el último día del viaje (o pulsa el mismo día)."
        ),
        "ask_calendar_start": (
            "📅 <b>¿Qué días?</b>\n"
            "Pulsa el primer día y luego el último. Las flechas cambian de mes."
        ),
        "ask_window": (
            "¿Todo el mes o unos días?\n"
            "Puedes pulsar una opción o escribir el rango (<b>23-30</b>, "
            "<b>23/12 a 2/1</b>, <b>última semana</b>)."
        ),
        "ask_weekdays": (
            "¿Algún día de salida preferido?\n"
            "Sirve para cosas tipo <b>lunes a jueves</b> o <b>viernes a martes</b>: "
            "filtro el día en que sales y la vuelta la calculo con las noches."
        ),
        "ask_confirm_place": (
            "¿Es <b>{label}</b> ({code})?\n"
            "Escribiste «{query}», así que prefiero confirmarlo antes de seguir."
        ),
        "ask_budget": (
            "¿Presupuesto máximo por persona, ida incluida?\n"
            "Por ejemplo <b>45</b>, o <b>sin límite</b> si solo quieres saber de bajadas."
        ),
        "ask_trip": "¿Ida y vuelta o solo ida?",
        "ask_return_from": (
            "¿La vuelta sale del mismo aeropuerto al que llegas?\n"
            "Si vuelves desde otra ciudad (por ejemplo, llegas a Roma y vuelves desde Milán), "
            "te busco las dos piernas por separado."
        ),
        "ask_return_city": "¿Desde qué aeropuerto vuelves? Escríbelo: <b>Milán</b>, <b>MXP</b>…",
        "ask_choose": "No tengo «{query}» tal cual. Esto es lo que hay:",
        # -- flow / summary / places / calendar ------------------------------
        "anywhere_lower": "donde sea",
        "unverified_code": "código sin verificar",
        "summary_dates_span": "🗓 {month}, del {span}",
        "summary_dates_all": "🗓 {month} (todo el mes)",
        "summary_weekdays": "📅 sale {days}",
        "summary_budget": "💸 máximo {price} por persona",
        "summary_no_budget": "💸 sin límite de precio: aviso de bajadas",
        "summary_return_from": " · vuelta desde {place}",
        "summary_round_trip": "🔁 ida y vuelta, {low}-{high} noches{extra}",
        "summary_one_way": "➡️ solo ida",
        "summary_save_prompt": "\n¿La guardo?",
        # -- flow buttons ----------------------------------------------------
        "btn_anywhere": "🌍 Donde sea",
        "btn_calendar": "📅 Calendario",
        "btn_all_month": "🗓 Todo el mes",
        "btn_cal_reset": "↩️ Empezar de nuevo",
        "btn_first_week": "⏪ Primera semana",
        "btn_last_week": "⏩ Última semana",
        "btn_custom_dates": "📝 Otras fechas",
        "btn_any_day": "Cualquier día",
        "btn_mon_thu": "Lun–Jue",
        "btn_fri_mon": "Vie–Lun",
        "btn_weekend": "Fin de semana",
        "btn_one_way": "Solo ida",
        "btn_nights_3_5": "3-5 noches",
        "btn_nights_6_8": "6-8 noches",
        "btn_confirm_yes": "✅ Sí, es esa",
        "btn_confirm_no": "🔍 No, busco otra",
        "btn_search_again": "✏️ Otra búsqueda",
        "btn_return_same": "↩️ Vuelvo al mismo",
        "btn_return_corridor": "↩️ Desde {label}",
        "btn_return_other": "🔄 Otro aeropuerto",
        "btn_save_alert": "✅ Guardar alerta",
        "btn_cancel": "✖️ Cancelar",
        # -- flow & parsing errors ------------------------------------------
        "err_unknown_origin": (
            "No conozco ese aeropuerto. Prueba con la ciudad (Madrid), el código IATA (MAD)"
            " o un país (España)."
        ),
        "err_unknown_destination": (
            "No conozco ese destino. Prueba con la ciudad (Roma) o el código (FCO), "
            "o pulsa «Donde sea»."
        ),
        "err_same_origin_dest": "Origen y destino son el mismo aeropuerto. Dime otro destino.",
        "err_unknown_month": (
            "No entiendo ese mes. Escríbelo como <b>2027-03</b>, <b>marzo</b> o <b>próximo mes</b>."
        ),
        "err_past_month": "Ese mes ya pasó. Dime uno de este mes en adelante.",
        "err_past_day": "Ese día ya pasó. Elige uno de hoy en adelante.",
        "err_unknown_window": "No entiendo ese rango. Prueba <b>23-30</b> o <b>23/12 a 2/1</b>.",
        "err_unknown_weekdays": (
            "No entiendo esos días. Prueba <b>lun-jue</b>, <b>finde</b> o <b>cualquier día</b>."
        ),
        "err_price_nan": "Necesito un número, por ejemplo <b>45</b> (o <b>sin límite</b>).",
        "err_price_nonpositive": "El presupuesto tiene que ser mayor que cero.",
        "err_price_too_high": "Ese presupuesto es altísimo; escribe un número por debajo de 10000.",
        "err_use_trip_buttons": "Elige una opción con los botones de abajo.",
        "err_unknown_return_city": (
            "No conozco ese aeropuerto. Prueba con la ciudad (Milán) o el código (MXP)."
        ),
        "err_return_same_as_dest": "Ese es el destino; la vuelta saldría del mismo sitio.",
        "err_use_return_buttons": "Elige con los botones: mismo aeropuerto u otro.",
        "err_use_save_buttons": "Pulsa «Guardar alerta» o «Cancelar».",
        "err_invalid_option": "Opción no válida.",
        "err_pick_same_as_origin": "Ese es el aeropuerto de salida. Elige otro destino.",
        "err_win_custom": "Escribe el rango: <b>23-30</b>, <b>23/12 a 2/1</b>…",
        "err_stale_button": "Ese botón ya no aplica. Usa /new para empezar de cero.",
        # -- app messages & buttons -----------------------------------------
        "watchdog_stale": (
            "🚨 El bot lleva {minutes} min sin actividad. Revisa el contenedor o el token."
        ),
        "no_draft_hint": (
            "No te sigo 🙂 Usa /new para crear una alerta o /help para ver qué sé hacer."
        ),
        "nothing_deleted": "Nada borrado.",
        "flow_cancelled": "Cancelado. Cuando quieras, /new.",
        "step_expired": "Ese paso ya no existe. Usa /new para empezar.",
        "nothing_to_save": "No hay nada que guardar. /new para empezar.",
        "incomplete_draft": "Me falta algún dato. Empecemos otra vez: /new.",
        "no_limit": "sin límite",
        "saved_watch": (
            "✅ Alerta guardada\n\n<b>{name}</b>\n"
            "🗓 {date_from} → {date_to}\n"
            "💸 máximo {budget} · cada {interval} min\n\n"
            "Te escribo aquí en cuanto vea algo. Puedes lanzar una búsqueda ya mismo:"
        ),
        "btn_search_now": "🔍 Buscar ahora",
        "btn_my_alerts": "📋 Mis alertas",
        "list_empty": "Todavía no tienes alertas.\n/new y en cuatro preguntas hay una lista.",
        "btn_new_alert": "➕ Nueva alerta",
        "list_header": "<b>Tus alertas</b>",
        "status_active": "✅ activa",
        "status_paused": "⏸ pausada",
        "trip_round": "ida y vuelta · {low}-{high} noches",
        "trip_return_suffix": " desde {return_from}",
        "trip_one_way": "solo ida",
        "best_seen_line": "\n🏷 Mejor visto: {price} ({destination}, {day})",
        "btn_pause": "⏸ Pausar",
        "btn_resume": "▶️ Reanudar",
        "btn_check_now": "🔍 Buscar ya",
        "btn_delete": "🗑 Borrar",
        "btn_edit": "✏️ Editar",
        "btn_share": "🔗 Compartir",
        "alert_gone": "Esa alerta ya no existe.",
        "edit_detail_price": "precio máximo {budget}",
        "edit_err_dates": (
            "No entiendo esas fechas. Prueba <b>diciembre</b>, "
            "<b>última semana de diciembre</b> o <b>23/12 a 2/1</b>."
        ),
        "edit_detail_dates": "del {start} al {end}",
        "edit_err_days": (
            "No entiendo esos días. Prueba <b>lun-jue</b>, <b>finde</b> o <b>cualquier día</b>."
        ),
        "edit_detail_days": "salidas {days}",
        "any_day_lower": "cualquier día",
        "edit_updated": "✅ Actualizada: <b>{name}</b>\n{detail}",
        "edit_prompt": "<b>{name}</b>\n¿Qué quieres cambiar?",
        "btn_edit_price": "💸 Precio",
        "btn_edit_dates": "🗓 Fechas",
        "btn_edit_days": "📅 Días de salida",
        "btn_back": "↩️ Volver",
        "edit_ask_price": (
            "Precio máximo por persona para <b>{name}</b>\n"
            "Escríbelo (<b>60</b>) o <b>sin límite</b>."
        ),
        "edit_ask_dates": (
            "¿Nuevas fechas?\n"
            "<b>diciembre</b> · <b>última semana de diciembre</b> · <b>23/12 a 2/1</b>"
        ),
        "edit_ask_days": (
            "¿Qué días sales? <b>lun-jue</b>, <b>finde</b>, <b>vie-lun</b> o <b>cualquier día</b>."
        ),
        "paused_watch": "⏸ Pausada: <b>{name}</b>",
        "resumed_watch": "▶️ Activa otra vez: <b>{name}</b>",
        "confirm_delete_watch": "¿Borrar <b>{name}</b>?",
        "btn_yes_delete": "Sí, borrar",
        "btn_no": "No",
        "watch_deleted": "🗑 Borrada.",
        "share_missing": "Ese enlace ya no existe. Puedes crear tu alerta en /new.",
        "share_copied": (
            "✅ Te he copiado la alerta <b>{name}</b>\n"
            "La reviso con tu mismo intervalo y te aviso solo a ti."
        ),
        "share_unavailable": "No puedo generar el enlace ahora mismo; inténtalo en un rato.",
        "share_link": (
            "🔗 <b>{name}</b>\n<code>{link}</code>\n\n"
            "Quien lo abra se lleva una copia de la alerta a su chat."
        ),
        "nudge_header": "👀 <b>Sigo mirando</b>",
        "nudge_row": "· {name} — {seen} búsquedas, mínimo {price}",
        "nudge_footer": (
            "\nNada ha bajado de tu tope esta semana. Si el tope se quedó corto, "
            "cámbialo en /list → ✏️ Editar."
        ),
        "history_no_watches": "Todavía no hay precios guardados: crea una alerta con /new.",
        "history_bad_index": "No hay alerta número {index}. /list para verlas.",
        "history_no_checks": "Aún no he consultado ninguna de tus alertas.",
        "history_empty_watch": "Sin precios guardados todavía para <b>{name}</b>.",
        "history_detail_row": "· {trip} · {price} · {provider} · visto {when}",
        "history_detail_min": "\n🥇 Mínimo de estas {count}: {cheapest}",
        "history_header": "<b>Precios guardados</b>",
        "history_row_empty": "{index}. {name} — sin datos aún",
        "history_last_stamp": ", último {when}",
        "history_row": "{index}. <b>{name}</b>\n   mínimo {cheapest} · {seen} precios{stamp}",
        "history_footer": "\n/historial 1 para el detalle de la primera.",
        "stats_admin_only": "Ese comando es solo para el administrador del bot.",
        "stats_header": "<b>Números del bot</b>",
        "stats_users": "· Usuarios: {count}",
        "stats_active_watches": "· Alertas activas: {count}",
        "stats_sources_header": "<b>De dónde vienen</b>",
        "provider_no_key": "⚠️ sin clave",
        "status_header": "<b>Estado</b>",
        "status_watches": "· Alertas: {active} activas de {total}",
        "status_interval": "· Reviso cada {interval} min",
        "status_mode": "· Modo: {mode}",
        "status_channel": "· Canal: {channel}",
        "channel_off": "apagado",
        "status_providers": "· Proveedores: {providers}",
        "status_last_check": "· Último chequeo: {when}h",
        "status_last_none": "· Último chequeo: todavía ninguno",
        "status_best_seen": "· Mejor visto: {best}",
        "check_no_watches": "No hay alertas activas que buscar. /new para crear una.",
        "check_searching": "🔍 Buscando…",
        "check_new_above": "Lo nuevo, arriba. Y esto es todo lo que encaja ahora mismo:",
        "snapshot_header": "🔎 <b>Ahora mismo</b>",
        "snapshot_empty": "Nada encaja con tus alertas en este momento.",
        "snapshot_sent_on": " · te lo envié el {when}",
        "btn_now": "🔎 Ahora",
        "cancel_nothing": "No había nada a medias.",
        "cancel_ok": "Cancelado.",
        "version_line": "FlightWatch {version}\n{users} usuarios · {watches} alertas activas",
        "unknown_command": "No conozco ese comando. /help para ver la lista.",
        "forget_prompt": (
            "Esto borra tus alertas, tu historial de precios y tu registro en el bot.\n¿Seguro?"
        ),
        "btn_yes_delete_all": "Sí, borrar todo",
        "forget_done": "🗑 Borrado todo. Si vuelves, /start y empezamos de cero.",
        "interval_current": (
            "Ahora mismo reviso tus rutas cada {interval} min.\n"
            "Cámbialo con /interval 90 (mínimo 30, máximo 1440)."
        ),
        "interval_bad_arg": "Necesito un número de minutos: /interval 90",
        "interval_out_of_range": "Entre 30 y 1440 minutos (24 h). Nada más agresivo, por favor.",
        "interval_updated": "✅ Revisaré tus rutas cada {minutes} min.",
        "by_index_no_watches": "No tienes alertas. /new para crear una.",
        "by_index_bad_arg": "Dime cuál: {command} 1 (mira /list para los números).",
        "by_index_missing": "No hay alerta número {index}. /list para ver las que tienes.",
        "resumed_watch_short": "▶️ Activa: <b>{name}</b>",
    },
}


def resolve_lang(raw: str | None) -> str:
    """Resolve ``FLIGHTWATCH_LANG``: anything starting with ``es`` → ``es``, else ``en``."""
    value = (raw or "").strip().lower()
    return "es" if value.startswith("es") else DEFAULT_LANG


def t(lang: str, key: str, **kwargs: object) -> str:
    """Look up ``key`` in ``lang`` → ``en`` → ``key`` and format safely."""
    resolved = resolve_lang(lang)
    catalog = STRINGS.get(resolved, {})
    template = catalog[key] if key in catalog else STRINGS[DEFAULT_LANG].get(key, key)
    if not kwargs:
        return template
    try:
        return template.format(**kwargs)
    except (KeyError, IndexError, ValueError):
        return template


def _validate_catalogs() -> None:
    en_keys = set(STRINGS["en"])
    es_keys = set(STRINGS["es"])
    if en_keys != es_keys:
        only_en = sorted(en_keys - es_keys)
        only_es = sorted(es_keys - en_keys)
        raise RuntimeError(f"i18n catalog mismatch: only_in_en={only_en}, only_in_es={only_es}")


_validate_catalogs()
