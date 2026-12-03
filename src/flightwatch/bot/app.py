"""The bot: update loop, conversation handlers and the check scheduler.

Two threads, one process. The polling loop owns the conversation; a background
thread wakes every minute and runs the chats whose interval has elapsed, using
the same engine the CLI uses. Everything user-facing is Spanish.
"""

from __future__ import annotations

import logging
import os
import secrets
import threading
import time
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from html import escape
from pathlib import Path
from typing import Any

from .. import __version__, engine
from ..config import Config
from ..engine import RunResult, reachable
from ..engine import run as run_engine
from ..models import Fare, Watch
from ..notify import Transport
from ..providers import PROVIDERS
from ..store import Store
from ..weekdays import parse_weekdays
from . import airports, flow
from .api import DEFAULT_BASE, TelegramAPI, TelegramError
from .storage import DEFAULT_INTERVAL_MINUTES, BotStore

log = logging.getLogger(__name__)

COMMANDS: list[tuple[str, str]] = [
    ("new", "Nueva alerta de vuelo"),
    ("list", "Mis alertas"),
    ("check", "Buscar ahora"),
    ("historial", "Precios guardados"),
    ("status", "Estado y proveedores"),
    ("interval", "Cada cuánto avisar"),
    ("cancel", "Cancelar lo que estoy escribiendo"),
    ("borrar", "Borrar mis datos"),
    ("help", "Ayuda"),
]

WELCOME = """👋 <b>FlightWatch</b>

Vigilo vuelos por ti y te escribo aquí cuando aparece una tarifa que encaja con lo que pediste.
Si quieres ver lo que hay ahora, pulsa «🔎 Ahora» o /check: te enseño
todo lo que encaja, sea nuevo o no.

<b>Cómo funciona</b>
1. /new → origen, destino, mes y presupuesto
2. Reviso tus rutas cada {interval} min
3. Te aviso solo si es nuevo o si baja de verdad

Sin registro y sin comisiones: te doy el dato y un enlace para reservar donde quieras."""

HELP = """<b>Crear</b>
/new — alerta nueva, en cuatro preguntas
· Ciudad, código o país: <i>Málaga</i>, <i>AGP</i>, <i>Italia</i>.
· Con media palabra te enseño opciones; si tengo que adivinar, te lo pregunto.
· «Donde sea» vigila todos los destinos del proveedor.
· Fechas: un mes, una semana («última semana de diciembre»), dos días o el calendario 📅.
· Días de salida: lun-jue, finde, vie-lun… la vuelta la calculo con las noches.
· Ida y vuelta en triángulo: llegas a Roma y vuelves desde Milán.

<b>Gestionar</b>
/check — buscar ya y ver todo lo que encaja ahora (nuevo o repetido)
/list — ver, pausar, buscar, editar o borrar
  · ✏️ Editar cambia precio, fechas o días sin crear otra alerta
  · /historial 3 — precios guardados y mínimo de la alerta 3
/check — buscar ahora mismo
/interval 60 — cada cuántos minutos reviso (30-1440)
/cancel — cancelar lo que estás escribiendo
/borrar — borrar tus alertas, historial y registro

<b>Trucos</b>
· Presupuesto: un número, o «sin límite» si solo quieres que te avise de bajadas.
· Los precios son por persona, ida y vuelta cuando la pides.
· Si un día no hay nada, sigo mirando: te escribo con el mejor precio visto.
· Por la noche los avisos llegan igual, pero sin sonido. Si no quieres ninguno,
  silencia este chat en Telegram: sigo vigilando y los precios quedan guardados.

Solo consulto tarifas públicas (Ryanair y Travelpayouts). Nada de scraping de HTML."""


def parse_quiet_hours(value: str) -> tuple[int, int] | None:
    """``"23-8"`` or ``"23:00-08:00"`` → ``(23, 8)``. Windows may wrap midnight."""
    text = (value or "").strip()
    if not text:
        return None
    left, separator, right = text.partition("-")
    if not separator:
        return None

    def hour(part: str) -> int | None:
        head = part.strip().split(":")[0]
        return int(head) if head.isdigit() and 0 <= int(head) <= 23 else None

    start, end = hour(left), hour(right)
    if start is None or end is None or start == end:
        return None
    return start, end


def quiet_now(window: tuple[int, int] | None, *, now: datetime | None = None) -> bool:
    if not window:
        return False
    start, end = window
    current = (now or datetime.now()).hour
    if start < end:
        return start <= current < end
    return current >= start or current < end


class Bot:
    def __init__(
        self,
        token: str | None = None,
        *,
        data_dir: str | Path = ".",
        interval_minutes: int = DEFAULT_INTERVAL_MINUTES,
        api_base: str | None = None,
        env: dict[str, str] | None = None,
        api: TelegramAPI | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        base = api_base or os.environ.get("TELEGRAM_API_BASE") or DEFAULT_BASE
        if api is None:
            if not token:
                raise ValueError("a bot token is required (TELEGRAM_BOT_TOKEN)")
            api = TelegramAPI(token, base=base)
        self.api = api
        self.store = BotStore(self.data_dir / "bot.sqlite3")
        self.interval = max(30, int(interval_minutes))
        self.env = dict(env if env is not None else os.environ)
        self.drafts: dict[int, flow.Draft] = {}
        # chat_id → (watch_id, "price" | "dates" | "days"), one question per edit
        self.edits: dict[int, tuple[str, str]] = {}
        self._stop = threading.Event()
        self._scheduler_thread: threading.Thread | None = None
        self._last_activity = time.monotonic()
        self._watchdog_thread: threading.Thread | None = None
        self._stale_seconds = int(self.env.get("WATCHDOG_STALE_SECONDS", "900") or 900)
        # Night checks stay on by default: a 4 a.m. fare can be gone by 9.
        self._checks_at_night = self.env.get("CHECK_AT_NIGHT", "1").strip() != "0"
        self.quiet = parse_quiet_hours(self.env.get("QUIET_HOURS", ""))
        self.username: str | None = self.env.get("BOT_USERNAME") or None

    # -- lifecycle ---------------------------------------------------------
    def run(self) -> None:
        """Long-poll forever. Ctrl-C (or :meth:`stop`) ends it."""
        me = self._get_me()
        self.username = me.get("username") or self.username
        log.info(
            "bot @%s up (interval %s min, %s users)",
            me.get("username", "?"),
            self.interval,
            self.store.counts()["users"],
        )
        self.api.set_commands(COMMANDS)
        self._scheduler_thread = threading.Thread(
            target=self._scheduler, name="flightwatch-scheduler", daemon=True
        )
        self._scheduler_thread.start()
        self._start_watchdog()

        offset: int | None = None
        while not self._stop.is_set():
            try:
                updates = self.api.get_updates(offset)
            except TelegramError as exc:
                log.warning("getUpdates failed: %s", exc)
                self._stop.wait(5)
                continue
            except Exception:  # noqa: BLE001 - the loop must survive anything
                log.exception("unexpected polling error")
                self._stop.wait(10)
                continue
            self._last_activity = time.monotonic()
            if not updates:
                # Real Telegram blocks for `long_poll` seconds; a proxy that
                # answers immediately must not turn this into a busy loop.
                self._stop.wait(0.2)
                continue
            for update in updates:
                offset = max(offset or 0, int(update.get("update_id", 0)) + 1)
                try:
                    self.handle(update)
                except Exception:  # noqa: BLE001 - one bad update must not stop the bot
                    log.exception("update %s failed", update.get("update_id"))

    def stop(self) -> None:
        self._stop.set()

    def _watchdog(self) -> None:
        admin = self.env.get("ADMIN_CHAT_ID", "").strip()
        last_alarm = 0.0
        while not self._stop.is_set():
            quiet = time.monotonic() - self._last_activity
            if quiet > self._stale_seconds and time.monotonic() - last_alarm > 3600:
                log.error("watchdog: %.0fs without activity", quiet)
                self._say(
                    admin,
                    f"🚨 El bot lleva {int(quiet // 60)} min sin actividad. "
                    "Revisa el contenedor o el token.",
                    html=False,
                )
                last_alarm = time.monotonic()
            self._stop.wait(60)

    def _start_watchdog(self) -> None:
        """If polling and the scheduler both go quiet, say so instead of rotting."""
        admin = self.env.get("ADMIN_CHAT_ID", "").strip()
        if not admin:
            return
        self._watchdog_thread = threading.Thread(
            target=self._watchdog, name="flightwatch-watchdog", daemon=True
        )
        self._watchdog_thread.start()

    def _scheduler(self) -> None:
        while not self._stop.is_set():
            self._last_activity = time.monotonic()
            try:
                self.run_due_chats()
                self._maybe_nudge()
            except Exception:  # noqa: BLE001
                log.exception("scheduled check failed")
            self._stop.wait(60)

    def _deliver(self, chat_id: int, text: str) -> None:
        """Quiet hours only mute the sound: the alert arrives right away.

        The alternative — holding it until morning — costs the deal, and Telegram
        already lets anyone mute this chat from their side.
        """
        self._say(chat_id, text, silent=quiet_now(self.quiet))

    def _get_me(self) -> dict[str, Any]:
        try:
            return self.api.get_me()
        except TelegramError as exc:
            log.warning("getMe failed: %s", exc)
            return {}

    # -- scheduling --------------------------------------------------------
    def run_due_chats(self, *, now: Any = None, force: bool = False) -> int:
        """Check every chat whose interval elapsed. Returns how many ran."""
        if not force and not self._checks_at_night and quiet_now(self.quiet, now=now):
            # Overnight fares barely move; the morning pass catches anything new.
            log.info("night window: scheduled checks paused")
            return 0
        chats = self.store.chats() if force else self.store.due_chats(now=now)
        ran = 0
        for chat_id in chats:
            watches = [stored.watch for stored in self.store.watches(chat_id, active_only=True)]
            if not watches:
                continue
            watches = [watch for watch in watches if reachable(watch, date.today())]
            if not watches:
                # Nothing to ask anyone: no requests, no database work.
                self.store.mark_run(chat_id)
                log.info("chat %s: every watch is out of range, skipped", chat_id)
                continue
            result = self._run(chat_id, watches)
            self.store.mark_run(chat_id)
            ran += 1
            log.info(
                "chat %s: %d fares, %d alerts, %d errors",
                chat_id,
                result.fares_seen,
                len(result.alerts),
                len(result.errors),
            )
            if self._stop.wait(1.5):
                break
        return ran

    def _run(self, chat_id: int, watches: list[Watch]) -> RunResult:
        """Run the shared engine for one chat, delivering into that chat."""
        database = self.store.chat_db(chat_id)
        store = Store(database)
        config = Config(watches=tuple(watches), path=self.data_dir, state_path=database)
        transport = Transport(
            f"telegram:{chat_id}",
            lambda text: self._deliver(chat_id, text),
        )
        try:
            return run_engine(config, store=store, transports=[transport], env=self.env, lang="es")
        finally:
            store.close()

    # -- updates -----------------------------------------------------------
    def handle(self, update: dict[str, Any]) -> None:
        if "message" in update:
            self._on_message(update["message"])
        elif "callback_query" in update:
            self._on_callback(update["callback_query"])

    def _on_message(self, message: dict[str, Any]) -> None:
        chat_id = int(message["chat"]["id"])
        sender = message.get("from") or {}
        self.store.touch_user(
            chat_id,
            username=sender.get("username"),
            first_name=sender.get("first_name"),
        )
        text = (message.get("text") or "").strip()
        if text.startswith("/"):
            command, _, argument = text.partition(" ")
            argument = argument.strip()
            if command.split("@")[0].lower() == "/start" and argument:
                # Deep link: t.me/AlaBajaBot?start=tiktok → referral source.
                self.store.touch_user(chat_id, source=argument.split()[0])
            self._command(chat_id, command.split("@")[0].lower(), argument)
            return
        if chat_id in self.edits:
            self._apply_edit(chat_id, text)
            return
        draft = self.drafts.get(chat_id)
        if draft is None:
            self._say(
                chat_id,
                "No te sigo 🙂 Usa /new para crear una alerta o /help para ver qué sé hacer.",
            )
            return
        self._advance(chat_id, draft, text=text)

    def _on_callback(self, callback: dict[str, Any]) -> None:
        message = callback.get("message") or {}
        chat_id = int((message.get("chat") or {}).get("id", 0))
        if not chat_id:
            return
        data = callback.get("data") or ""
        self.api.answer_callback(str(callback.get("id", "")), None)

        if data == "nav:new":
            self._start_new(chat_id)
            return
        if data == "nav:now":
            self._snapshot(
                chat_id, [stored.watch for stored in self.store.watches(chat_id, active_only=True)]
            )
            return
        if data == "nav:list":
            self._list(chat_id)
            return
        if data == "nav:help":
            self._say(chat_id, HELP, html=True)
            return
        if data == "forget:yes":
            self._forget(chat_id)
            return
        if data == "forget:no":
            self._say(chat_id, "Nada borrado.")
            return
        if data == "save":
            self._save(chat_id)
            return
        if data == "cancel":
            self.drafts.pop(chat_id, None)
            self._say(chat_id, "Cancelado. Cuando quieras, /new.")
            return
        if data.startswith("w:"):
            self._watch_action(chat_id, data)
            return

        draft = self.drafts.get(chat_id)
        if draft is None:
            self._say(chat_id, "Ese paso ya no existe. Usa /new para empezar.")
            return
        self._advance(chat_id, draft, data=data)

    # -- conversation ------------------------------------------------------
    def _start_new(self, chat_id: int) -> None:
        draft = flow.Draft(chat_id=chat_id)
        self.drafts[chat_id] = draft
        self._send_step(chat_id, draft)

    def _advance(
        self, chat_id: int, draft: flow.Draft, *, text: str | None = None, data: str | None = None
    ) -> None:
        if data is not None:
            draft, error = flow.apply_callback(draft, data)
        else:
            draft, error = flow.apply_text(draft, text or "", today=date.today())

        if error == "cancel":
            self.drafts.pop(chat_id, None)
            self._say(chat_id, "Cancelado. Cuando quieras, /new.")
            return
        if error:
            self._say(chat_id, error, html=True)
            return
        self.drafts[chat_id] = draft
        if draft.step == "confirm":
            self._say(chat_id, flow.summary(draft), keyboard=flow.keyboard(draft), html=True)
        else:
            self._send_step(chat_id, draft)

    def _send_step(self, chat_id: int, draft: flow.Draft) -> None:
        self._say(chat_id, flow.prompt(draft), keyboard=flow.keyboard(draft), html=True)

    def _save(self, chat_id: int) -> None:
        draft = self.drafts.pop(chat_id, None)
        if draft is None:
            self._say(chat_id, "No hay nada que guardar. /new para empezar.")
            return
        try:
            watch = flow.to_watch(draft, providers=self._providers())
        except ValueError:
            self._say(chat_id, "Me falta algún dato. Empecemos otra vez: /new.")
            return
        watch_id = self.store.add_watch(chat_id, watch)
        budget = flow.fmt_price(watch.max_price) if watch.max_price else "sin límite"
        self._say(
            chat_id,
            f"✅ Alerta guardada\n\n<b>{watch.name}</b>\n"
            f"🗓 {watch.date_from:%d/%m/%Y} → {watch.date_to:%d/%m/%Y}\n"
            f"💸 máximo {budget} · cada {self.store.interval(chat_id)} min\n\n"
            "Te escribo aquí en cuanto vea algo. Puedes lanzar una búsqueda ya mismo:",
            keyboard=[
                [
                    ("🔍 Buscar ahora", f"w:check:{watch_id}"),
                    ("📋 Mis alertas", "nav:list"),
                ]
            ],
            html=True,
        )

    def _providers(self) -> tuple[str, ...]:
        """Ryanair and Google Flights web always; Travelpayouts joins when configured."""
        if self.env.get("TRAVELPAYOUTS_TOKEN"):
            return ("ryanair", "travelpayouts", "googleflights_web")
        return ("ryanair", "googleflights_web")

    # -- watch management --------------------------------------------------
    def _list(self, chat_id: int) -> None:
        watches = self.store.watches(chat_id)
        if not watches:
            self._say(
                chat_id,
                "Todavía no tienes alertas.\n/new y en cuatro preguntas hay una lista.",
                keyboard=[[("➕ Nueva alerta", "nav:new")]],
            )
            return
        self._say(chat_id, "<b>Tus alertas</b>", html=True)
        best = self._best_by_watch(chat_id)
        for index, stored in enumerate(watches, start=1):
            watch = stored.watch
            status = "✅ activa" if stored.active else "⏸ pausada"
            budget = flow.fmt_price(watch.max_price) if watch.max_price else "sin límite"
            if watch.round_trip and watch.trip_days:
                trip = f"ida y vuelta · {watch.trip_days[0]}-{watch.trip_days[1]} noches"
                if watch.return_from:
                    trip += f" desde {watch.return_from}"
            else:
                trip = "solo ida"
            text = (
                f"<b>{index}. {watch.name}</b>\n"
                f"🗓 {watch.date_from:%d/%m/%Y} → {watch.date_to:%d/%m/%Y}\n"
                f"✈️ {trip} · 💸 {budget}\n"
                f"{status}"
            )
            seen = best.get(watch.name)
            if seen:
                price, day, destination = seen
                text += f"\n🏷 Mejor visto: {flow.fmt_price(price)} ({destination}, {day:%d/%m})"
            self._say(
                chat_id,
                text,
                keyboard=[
                    [
                        (
                            "⏸ Pausar" if stored.active else "▶️ Reanudar",
                            f"w:{'pause' if stored.active else 'resume'}:{stored.watch_id}",
                        ),
                        ("🔍 Buscar ya", f"w:check:{stored.watch_id}"),
                        ("🗑 Borrar", f"w:del:{stored.watch_id}"),
                    ],
                    [
                        ("✏️ Editar", f"w:edit:{stored.watch_id}"),
                        ("🔗 Compartir", f"w:share:{stored.watch_id}"),
                    ],
                ],
                html=True,
            )

    # -- edits -------------------------------------------------------------
    def _apply_edit(self, chat_id: int, text: str) -> None:
        """One question, one answer: change one field of an existing watch."""
        watch_id, field = self.edits.pop(chat_id)
        stored = self.store.get(chat_id, watch_id)
        if stored is None:
            self._say(chat_id, "Esa alerta ya no existe.")
            return
        watch = stored.watch
        updated: Watch
        if field == "price":
            amount, error = flow.parse_price(text)
            if error:
                self.edits[chat_id] = (watch_id, field)
                self._say(chat_id, error, html=True)
                return
            updated = replace(watch, max_price=amount)
            detail = f"precio máximo {flow.fmt_price(amount) if amount else 'sin límite'}"
        elif field == "dates":
            window = self._parse_dates(text)
            if window is None:
                self.edits[chat_id] = (watch_id, field)
                self._say(
                    chat_id,
                    "No entiendo esas fechas. Prueba <b>diciembre</b>, "
                    "<b>última semana de diciembre</b> o <b>23/12 a 2/1</b>.",
                    html=True,
                )
                return
            start, end = window
            month = flow.month_label(f"{start.year:04d}-{start.month:02d}")
            updated = replace(
                watch,
                date_from=start,
                date_to=end,
                name=f"{watch.route_label} · {month}",
            )
            detail = f"del {start:%d/%m/%Y} al {end:%d/%m/%Y}"
        else:
            try:
                days = parse_weekdays(text)
            except ValueError:
                self.edits[chat_id] = (watch_id, field)
                self._say(
                    chat_id,
                    "No entiendo esos días. Prueba <b>lun-jue</b>, <b>finde</b> "
                    "o <b>cualquier día</b>.",
                    html=True,
                )
                return
            updated = replace(watch, depart_weekdays=days)
            detail = f"salidas {flow.format_weekdays(days)}" if days else "cualquier día"

        self.store.update_watch(chat_id, watch_id, updated)
        self._say(
            chat_id,
            f"✅ Actualizada: <b>{updated.name}</b>\n{detail}",
            keyboard=[[("📋 Mis alertas", "nav:list")]],
            html=True,
        )

    def _parse_dates(self, text: str) -> tuple[date, date] | None:
        today = date.today()
        month = flow.parse_month(text, today) or flow.parse_month(
            flow._strip_window_words(text), today
        )
        if month:
            shortcut = flow._window_shortcut(text, month)
            return shortcut or flow._month_bounds(month)
        return flow.parse_date_range(text, f"{today.year:04d}-{today.month:02d}")

    def _watch_action(self, chat_id: int, data: str) -> None:
        _, action, watch_id = data.split(":", 2)
        stored = self.store.get(chat_id, watch_id)
        if stored is None:
            self._say(chat_id, "Esa alerta ya no existe.")
            return

        if action == "share":
            self._share_link(chat_id, stored)
            return

        if action == "edit":
            self._say(
                chat_id,
                f"<b>{stored.watch.name}</b>\n¿Qué quieres cambiar?",
                keyboard=[
                    [("💸 Precio", f"w:edp:{watch_id}"), ("🗓 Fechas", f"w:edf:{watch_id}")],
                    [("📅 Días de salida", f"w:edd:{watch_id}")],
                    [("↩️ Volver", "nav:list")],
                ],
                html=True,
            )
            return

        if action == "edp":
            self.edits[chat_id] = (watch_id, "price")
            self._say(
                chat_id,
                f"Precio máximo por persona para <b>{stored.watch.name}</b>\n"
                "Escríbelo (<b>60</b>) o <b>sin límite</b>.",
                html=True,
            )
            return

        if action == "edf":
            self.edits[chat_id] = (watch_id, "dates")
            self._say(
                chat_id,
                "¿Nuevas fechas?\n"
                "<b>diciembre</b> · <b>última semana de diciembre</b> · <b>23/12 a 2/1</b>",
                html=True,
            )
            return

        if action == "edd":
            self.edits[chat_id] = (watch_id, "days")
            self._say(
                chat_id,
                "¿Qué días sales? <b>lun-jue</b>, <b>finde</b>, <b>vie-lun</b> "
                "o <b>cualquier día</b>.",
                html=True,
            )
            return

        if action == "pause":
            self.store.set_active(chat_id, watch_id, False)
            self._say(chat_id, f"⏸ Pausada: <b>{stored.watch.name}</b>", html=True)
        elif action == "resume":
            self.store.set_active(chat_id, watch_id, True)
            self._say(chat_id, f"▶️ Activa otra vez: <b>{stored.watch.name}</b>", html=True)
        elif action == "del":
            self._say(
                chat_id,
                f"¿Borrar <b>{stored.watch.name}</b>?",
                keyboard=[[("Sí, borrar", f"w:delok:{watch_id}"), ("No", f"w:deln:{watch_id}")]],
                html=True,
            )
        elif action == "delok":
            self.store.delete(chat_id, watch_id)
            self._say(chat_id, "🗑 Borrada.")
        elif action == "deln":
            self._say(chat_id, "Nada borrado.")
        elif action == "check":
            self._check(chat_id, [stored.watch])

    # -- sharing -----------------------------------------------------------
    def _clone_share(self, chat_id: int, token: str) -> None:
        watch = self.store.share(token.strip())
        if watch is None:
            self._say(
                chat_id,
                "Ese enlace ya no existe. Puedes crear tu alerta en /new.",
                keyboard=[[("➕ Nueva alerta", "nav:new")]],
            )
            return
        self.store.add_watch(chat_id, watch)
        self._say(
            chat_id,
            f"✅ Te he copiado la alerta <b>{watch.name}</b>\n"
            "La reviso con tu mismo intervalo y te aviso solo a ti.",
            keyboard=[[("📋 Mis alertas", "nav:list")]],
            html=True,
        )

    def _share_link(self, chat_id: int, stored: Any) -> None:
        token = secrets.token_urlsafe(6).replace("-", "").replace("_", "")[:10]
        self.store.add_share(token, stored.watch)
        username = self.username or (
            self._get_me().get("username") if self.username is None else None
        )
        if not username:
            self._say(chat_id, "No puedo generar el enlace ahora mismo; inténtalo en un rato.")
            return
        link = f"https://t.me/{username}?start=w_{token}"
        self._say(
            chat_id,
            f"🔗 <b>{stored.watch.name}</b>\n"
            f"<code>{link}</code>\n\n"
            "Quien lo abra se lleva una copia de la alerta a su chat.",
            html=True,
        )

    # -- "still looking" ---------------------------------------------------
    def _maybe_nudge(self, *, now: datetime | None = None) -> int:
        """Once a week, tell chats whose alerts never fire that we are still here.

        Silence reads as broken: someone watching 45 € for Christmas sees nothing
        for weeks and assumes the bot died.
        """
        moment = now or datetime.now()
        if quiet_now(self.quiet, now=moment):
            return 0
        sent = 0
        for chat_id in self.store.chats():
            watches = self.store.watches(chat_id, active_only=True)
            if not watches:
                continue
            marker = self.store.get_meta(f"nudge:{chat_id}")
            if marker and moment - datetime.fromisoformat(marker) < timedelta(days=7):
                continue
            lines = self._nudge_lines(chat_id, watches, moment)
            if lines is None:
                continue
            self._say(
                chat_id,
                "\n".join(lines),
                keyboard=[[("📋 Mis alertas", "nav:list")]],
                html=True,
            )
            self.store.set_meta(f"nudge:{chat_id}", moment.isoformat(timespec="seconds"))
            sent += 1
        return sent

    def _nudge_lines(self, chat_id: int, watches: list[Any], moment: datetime) -> list[str] | None:
        database = self.store.chat_db(chat_id)
        if not database.exists():
            return None
        with Store(database) as store:
            stats = store.stats_by_watch()
            last_alerts = store.last_alert_by_watch()
        recent = [when for when in last_alerts.values() if moment - when < timedelta(days=7)]
        if recent:
            return None
        rows = [(stored, stats.get(stored.watch.name)) for stored in watches]
        rows = [(stored, entry) for stored, entry in rows if entry is not None]
        if not rows:
            return None
        lines = ["👀 <b>Sigo mirando</b>"]
        for stored, entry in rows[:4]:
            cheapest, seen, _last = entry or (None, 0, None)
            if cheapest is None:
                continue
            lines.append(
                f"· {stored.watch.name} — {seen} búsquedas, mínimo {flow.fmt_price(cheapest)}"
            )
        if len(lines) == 1:
            return None
        lines.append(
            "\nNada ha bajado de tu tope esta semana. Si el tope se quedó corto, "
            "cámbialo en /list → ✏️ Editar."
        )
        return lines

    # -- history -----------------------------------------------------------
    def _history(self, chat_id: int, argument: str) -> None:
        watches = self.store.watches(chat_id)
        if not watches:
            self._say(
                chat_id,
                "Todavía no hay precios guardados: crea una alerta con /new.",
                keyboard=[[("➕ Nueva alerta", "nav:new")]],
                html=True,
            )
            return
        if argument.strip().isdigit() and not 1 <= int(argument.strip()) <= len(watches):
            self._say(chat_id, f"No hay alerta número {int(argument.strip())}. /list para verlas.")
            return
        database = self.store.chat_db(chat_id)
        if not database.exists():
            self._say(chat_id, "Aún no he consultado ninguna de tus alertas.")
            return
        detail_rows = None
        with Store(database) as store:
            stats = store.stats_by_watch()
            if argument.strip().isdigit():
                index = int(argument.strip())
                if not 1 <= index <= len(watches):
                    self._say(chat_id, f"No hay alerta número {index}. /list para verlas.")
                    return
                detail_rows = store.history(watches[index - 1].watch.name, limit=12)

        if detail_rows is not None:
            chosen = watches[int(argument.strip()) - 1]
            if not detail_rows:
                self._say(
                    chat_id, f"Sin precios guardados todavía para <b>{chosen.watch.name}</b>."
                )
                return
            lines = [f"<b>{chosen.watch.name}</b>"]
            for row in detail_rows:
                price = Decimal(str(row["price"]))
                when = datetime.fromisoformat(str(row["seen_at"]))
                trip = f"{row['departure'][8:10]}/{row['departure'][5:7]}"
                if row["return_date"]:
                    trip += f" → {row['return_date'][8:10]}/{row['return_date'][5:7]}"
                lines.append(
                    f"· {trip} · {flow.fmt_price(price)} · {row['provider']}"
                    f" · visto {when:%d/%m %H:%M}"
                )
            cheapest = min(Decimal(str(row["price"])) for row in detail_rows)
            lines.append(f"\n🥇 Mínimo de estas {len(detail_rows)}: {flow.fmt_price(cheapest)}")
            self._say(chat_id, "\n".join(lines), html=True)
            return

        lines = ["<b>Precios guardados</b>"]
        for index, stored in enumerate(watches, start=1):
            entry = stats.get(stored.watch.name)
            if entry is None:
                lines.append(f"{index}. {stored.watch.name} — sin datos aún")
                continue
            cheapest, seen, last = entry
            stamp = f", último {last:%d/%m %H:%M}" if last else ""
            lines.append(
                f"{index}. <b>{stored.watch.name}</b>\n"
                f"   mínimo {flow.fmt_price(cheapest)} · {seen} precios{stamp}"
            )
        lines.append("\n/historial 1 para el detalle de la primera.")
        self._say(chat_id, "\n".join(lines), html=True)

    def _best_by_watch(self, chat_id: int) -> dict[str, tuple[Decimal, date, str]]:
        database = self.store.chat_db(chat_id)
        if not database.exists():
            return {}
        with Store(database) as store:
            return store.best_by_watch()

    def _stats(self, chat_id: int) -> None:
        admin = self.env.get("ADMIN_CHAT_ID", "").strip()
        if not admin or str(chat_id) != admin:
            self._say(chat_id, "Ese comando es solo para el administrador del bot.")
            return
        counts = self.store.counts()
        lines = [
            "<b>Números del bot</b>",
            f"· Usuarios: {counts['users']}",
            f"· Alertas activas: {counts['watches']}",
            "",
            "<b>De dónde vienen</b>",
        ]
        for source, amount in self.store.sources():
            lines.append(f"· {source}: {amount}")
        self._say(chat_id, "\n".join(lines), html=True)

    def _status(self, chat_id: int) -> None:
        watches = self.store.watches(chat_id)
        active = [stored for stored in watches if stored.active]
        providers = ", ".join(
            f"{name} {'✅' if provider.available(self.env) else '⚠️ sin clave'}"
            for name, provider in sorted(PROVIDERS.items())
        )
        last = self.store.last_run(chat_id)
        lines = [
            "<b>Estado</b>",
            f"· Alertas: {len(active)} activas de {len(watches)}",
            f"· Reviso cada {self.store.interval(chat_id)} min",
            f"· Modo: {self.env.get('FLIGHTWATCH_MODE', 'personal')}",
            f"· Canal: {self.env.get('CHANNEL_ID', 'apagado')}",
            f"· Proveedores: {providers}",
            (
                f"· Último chequeo: {last:%d/%m %H:%M}h"
                if last
                else "· Último chequeo: todavía ninguno"
            ),
        ]
        best = self._best_by_watch(chat_id)
        if best:
            watch_name, (price, day, destination) = min(best.items(), key=lambda item: item[1][0])
            best_line = f"{flow.fmt_price(price)} · {watch_name} ({destination}, {day:%d/%m})"
            lines.append(f"· Mejor visto: {best_line}")
        self._say(chat_id, "\n".join(lines), html=True)

    # -- searching ---------------------------------------------------------
    def _check(self, chat_id: int, watches: list[Watch]) -> None:
        if not watches:
            self._say(chat_id, "No hay alertas activas que buscar. /new para crear una.")
            return
        self._say(chat_id, "🔍 Buscando…")
        result = self._run(chat_id, watches)
        self.store.mark_run(chat_id)
        if result.alerts:
            self._say(chat_id, "Lo nuevo, arriba. Y esto es todo lo que encaja ahora mismo:")
        self._snapshot(chat_id, watches, errors=result.errors)

    MAX_SNAPSHOT = 4

    @staticmethod
    def _where(fare: Fare) -> str:
        """Destination as a human line: the airport code alone says nothing on «donde sea»."""
        name = airports.format_airport(fare.destination).split(" (")[0].strip()
        if name.upper() == fare.destination.upper():  # unknown code: trust the provider
            name = (fare.destination_name or "").split(" · ")[0].split(" (")[0].strip()
        return f"{name or fare.destination} · {fare.destination}"

    def _snapshot(self, chat_id: int, watches: list[Watch], *, errors: Sequence[str] = ()) -> None:
        """Every fare that fits right now, new or not, marked with what we already said."""
        database = self.store.chat_db(chat_id)
        rows: list[tuple[Watch, Fare, tuple[Decimal, datetime] | None]] = []
        problems = list(errors)
        with Store(database) as store:
            for watch in watches:
                fares, failed = engine.current(watch, env=self.env)
                problems.extend(failed)
                matches = [fare for fare in fares if watch.allows(fare)]
                matches.sort(key=lambda fare: (fare.price, fare.departure))
                seen: set[tuple[object, ...]] = set()
                for fare in matches:
                    key = (fare.departure, fare.return_date, fare.price, fare.provider)
                    if key in seen:
                        continue
                    seen.add(key)
                    rows.append((watch, fare, store.last_alert(watch.name, fare)))
                    if len([row for row in rows if row[0] is watch]) >= self.MAX_SNAPSHOT:
                        break
        if not rows:
            lines = ["🔎 <b>Ahora mismo</b>", "", "Nada encaja con tus alertas en este momento."]
        else:
            lines = ["🔎 <b>Ahora mismo</b>", ""]
            current_watch: Watch | None = None
            for watch, fare, previous in rows:
                if watch is not current_watch:
                    lines.append(f"▸ <b>{escape(watch.name)}</b>")
                    current_watch = watch
                trip = f"{fare.departure:%d/%m}"
                if fare.return_date:
                    trip += f" → {fare.return_date:%d/%m}"
                mark = "🆕" if previous is None else "✅"
                where = self._where(fare)
                if fare.booking_url:
                    where = f'<a href="{escape(fare.booking_url, quote=True)}">{where}</a>'
                line = f"{mark} {trip} · {flow.fmt_price(fare.price)} · {where} · {fare.provider}"
                if previous is not None:
                    line += f" · te lo envié el {previous[1]:%d/%m}"
                lines.append(line)
        if problems:
            lines.append("")
            lines.extend("⚠️ " + problem for problem in problems[:2])
        self._say(
            chat_id,
            "\n".join(lines),
            keyboard=[[("📋 Mis alertas", "nav:list"), ("➕ Nueva alerta", "nav:new")]],
            html=True,
        )

    # -- commands ----------------------------------------------------------
    def _command(self, chat_id: int, command: str, argument: str) -> None:
        if command in {"/start", "/start@", "start"} and argument.startswith("w_"):
            self._clone_share(chat_id, argument[2:])
            return
        if command in {"/start", "/start@", "start"}:
            self._say(
                chat_id,
                WELCOME.format(interval=self.store.interval(chat_id)),
                keyboard=[
                    [("➕ Nueva alerta", "nav:new"), ("📋 Mis alertas", "nav:list")],
                    [("🔎 Ahora", "nav:now")],
                ],
                html=True,
            )
        elif command == "/help":
            self._say(chat_id, HELP, html=True)
        elif command == "/new":
            self._start_new(chat_id)
        elif command == "/list":
            self._list(chat_id)
        elif command in {"/historial", "/hist"}:
            self._history(chat_id, argument)
        elif command == "/check":
            self._check(
                chat_id, [stored.watch for stored in self.store.watches(chat_id, active_only=True)]
            )
        elif command in {"/borrar", "/stop"}:
            self._forget_prompt(chat_id)
        elif command == "/cancel":
            if self.drafts.pop(chat_id, None) is None:
                self._say(chat_id, "No había nada a medias.")
            else:
                self._say(chat_id, "Cancelado.")
        elif command == "/stats":
            self._stats(chat_id)
        elif command == "/status":
            self._status(chat_id)
        elif command == "/interval":
            self._set_interval(chat_id, argument)
        elif command in {"/del", "/pause", "/resume"}:
            self._by_index(chat_id, command, argument)
        elif command == "/version":
            counts = self.store.counts()
            self._say(
                chat_id,
                f"FlightWatch {__version__}\n"
                f"{counts['users']} usuarios · {counts['watches']} alertas activas",
            )
        else:
            self._say(chat_id, "No conozco ese comando. /help para ver la lista.")

    def _forget_prompt(self, chat_id: int) -> None:
        self._say(
            chat_id,
            "Esto borra tus alertas, tu historial de precios y tu registro en el bot.\n¿Seguro?",
            keyboard=[[("Sí, borrar todo", "forget:yes"), ("No", "forget:no")]],
            html=True,
        )

    def _forget(self, chat_id: int) -> None:
        self.drafts.pop(chat_id, None)
        self.store.delete_user(chat_id)
        database = self.store.chat_db(chat_id)
        try:
            database.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("could not remove %s: %s", database, exc)
        self._say(chat_id, "🗑 Borrado todo. Si vuelves, /start y empezamos de cero.")

    def _set_interval(self, chat_id: int, argument: str) -> None:
        if not argument:
            self._say(
                chat_id,
                f"Ahora mismo reviso tus rutas cada {self.store.interval(chat_id)} min.\n"
                "Cámbialo con /interval 90 (mínimo 30, máximo 1440).",
            )
            return
        try:
            minutes = int(argument.split()[0])
        except (ValueError, IndexError):
            self._say(chat_id, "Necesito un número de minutos: /interval 90")
            return
        if not 30 <= minutes <= 1440:
            self._say(chat_id, "Entre 30 y 1440 minutos (24 h). Nada más agresivo, por favor.")
            return
        self.store.set_interval(chat_id, minutes)
        self._say(chat_id, f"✅ Revisaré tus rutas cada {minutes} min.")

    def _by_index(self, chat_id: int, command: str, argument: str) -> None:
        watches = self.store.watches(chat_id)
        if not watches:
            self._say(chat_id, "No tienes alertas. /new para crear una.")
            return
        try:
            index = int(argument.split()[0])
        except (ValueError, IndexError):
            self._say(chat_id, f"Dime cuál: {command} 1 (mira /list para los números).")
            return
        stored = self.store.get_by_index(chat_id, index)
        if stored is None:
            self._say(chat_id, f"No hay alerta número {index}. /list para ver las que tienes.")
            return
        if command == "/pause":
            self.store.set_active(chat_id, stored.watch_id, False)
            self._say(chat_id, f"⏸ Pausada: <b>{stored.watch.name}</b>", html=True)
        elif command == "/resume":
            self.store.set_active(chat_id, stored.watch_id, True)
            self._say(chat_id, f"▶️ Activa: <b>{stored.watch.name}</b>", html=True)
        else:
            self._say(
                chat_id,
                f"¿Borrar <b>{stored.watch.name}</b>?",
                keyboard=[
                    [
                        ("Sí, borrar", f"w:delok:{stored.watch_id}"),
                        ("No", f"w:deln:{stored.watch_id}"),
                    ]
                ],
                html=True,
            )

    # -- output ------------------------------------------------------------
    def _say(
        self,
        chat_id: int | str,
        text: str,
        *,
        keyboard: list[list[tuple[str, str]]] | None = None,
        html: bool = False,
        silent: bool = False,
    ) -> None:
        markup = None
        if keyboard:
            markup = {
                "inline_keyboard": [
                    [{"text": label, "callback_data": payload} for label, payload in row]
                    for row in keyboard
                ]
            }
        try:
            self.api.send_message(chat_id, text, reply_markup=markup, html=html, silent=silent)
        except TelegramError as exc:
            log.warning("cannot message %s: %s", chat_id, exc)


def main(argv: list[str] | None = None) -> int:
    """``python -m flightwatch.bot`` — same flags as ``flightwatch bot``."""
    from ..cli import main as cli_main

    return cli_main(["bot", *(argv if argv is not None else [])])
