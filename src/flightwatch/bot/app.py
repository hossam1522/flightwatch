"""The bot: update loop, conversation handlers and the check scheduler.

Two threads, one process. The polling loop owns the conversation; a background
thread wakes every minute and runs the chats whose interval has elapsed, using
the same engine the CLI uses. Everything user-facing is Spanish.
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from .. import __version__, publisher
from ..config import Config
from ..engine import RunResult
from ..engine import run as run_engine
from ..models import Watch
from ..notify import Transport
from ..providers import PROVIDERS
from ..store import Store
from ..weekdays import parse_weekdays
from . import flow
from .api import DEFAULT_BASE, TelegramAPI, TelegramError
from .storage import DEFAULT_INTERVAL_MINUTES, BotStore

log = logging.getLogger(__name__)

COMMANDS: list[tuple[str, str]] = [
    ("new", "Nueva alerta de vuelo"),
    ("list", "Mis alertas"),
    ("check", "Buscar ahora"),
    ("status", "Estado y proveedores"),
    ("interval", "Cada cuánto avisar"),
    ("cancel", "Cancelar lo que estoy escribiendo"),
    ("borrar", "Borrar mis datos"),
    ("help", "Ayuda"),
]

WELCOME = """👋 <b>FlightWatch</b>

Vigilo vuelos por ti y te escribo aquí cuando aparece una tarifa que encaja con lo que pediste.

<b>Cómo funciona</b>
1. /new → origen, destino, mes y presupuesto
2. Reviso tus rutas cada {interval} min
3. Te aviso solo si es nuevo o si baja de verdad

Sin registro y sin comisiones: te doy el dato y un enlace para reservar donde quieras."""

HELP = """<b>Comandos</b>
/new — crear una alerta paso a paso
/list — ver, pausar, buscar o borrar tus alertas
/check — buscar ahora mismo en todas
/interval 60 — cada cuántos minutos reviso (30-1440)
/cancel — cancelar lo que estás escribiendo
/borrar — borrar tus alertas, historial y registro
/help — esto

<b>Trucos</b>
· Puedes escribir la ciudad (<i>Málaga</i>) o el código (<i>AGP</i>).
· En destino, «Donde sea» busca en todos los destinos del proveedor.
· Presupuesto: un número, o «sin límite» para que solo te avise de bajadas.
· Los precios son por persona, ida y vuelta cuando la pides.

Solo consulto tarifas públicas de Ryanair en vivo. Nada de scraping de HTML."""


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

    # -- lifecycle ---------------------------------------------------------
    def run(self) -> None:
        """Long-poll forever. Ctrl-C (or :meth:`stop`) ends it."""
        me = self._get_me()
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
        self._start_channel()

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

    def _start_channel(self) -> None:
        """Daily deals digest, when a public channel is configured."""
        if not publisher.enabled(self.env):
            return
        threading.Thread(
            target=publisher.run_daily,
            args=(self.api, self.env["CHANNEL_ID"]),
            kwargs={
                "data_dir": self.data_dir,
                "env": self.env,
                "hour": int(self.env.get("CHANNEL_HOUR", 9)),
                "stop": self._stop,
            },
            name="flightwatch-channel",
            daemon=True,
        ).start()
        log.info("channel publisher on for %s", self.env["CHANNEL_ID"])

    def _scheduler(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_due_chats()
            except Exception:  # noqa: BLE001
                log.exception("scheduled check failed")
            self._stop.wait(60)

    def _get_me(self) -> dict[str, Any]:
        try:
            return self.api.get_me()
        except TelegramError as exc:
            log.warning("getMe failed: %s", exc)
            return {}

    # -- scheduling --------------------------------------------------------
    def run_due_chats(self, *, now: Any = None, force: bool = False) -> int:
        """Check every chat whose interval elapsed. Returns how many ran."""
        chats = self.store.chats() if force else self.store.due_chats(now=now)
        ran = 0
        for chat_id in chats:
            watches = [stored.watch for stored in self.store.watches(chat_id, active_only=True)]
            if not watches:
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
            lambda text: self.api.send_message(chat_id, text),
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
        """Ryanair always; Travelpayouts joins in as soon as its token exists."""
        if self.env.get("TRAVELPAYOUTS_TOKEN"):
            return ("ryanair", "travelpayouts")
        return ("ryanair",)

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
                    [("✏️ Editar", f"w:edit:{stored.watch_id}")],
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
        if not result.alerts:
            lines = [f"Sin novedades ahora mismo ({result.fares_seen} tarifas revisadas)."]
            if result.errors:
                lines.append("⚠️ " + "\n⚠️ ".join(result.errors[:3]))
            self._say(chat_id, "\n".join(lines))
        elif result.alerts:
            self._say(chat_id, "Búsqueda terminada. Arriba tienes lo que he encontrado.")

    # -- commands ----------------------------------------------------------
    def _command(self, chat_id: int, command: str, argument: str) -> None:
        if command in {"/start", "/start@", "start"}:
            self._say(
                chat_id,
                WELCOME.format(interval=self.store.interval(chat_id)),
                keyboard=[[("➕ Nueva alerta", "nav:new"), ("📋 Mis alertas", "nav:list")]],
                html=True,
            )
        elif command == "/help":
            self._say(chat_id, HELP, html=True)
        elif command == "/new":
            self._start_new(chat_id)
        elif command == "/list":
            self._list(chat_id)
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
        chat_id: int,
        text: str,
        *,
        keyboard: list[list[tuple[str, str]]] | None = None,
        html: bool = False,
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
            self.api.send_message(chat_id, text, reply_markup=markup, html=html)
        except TelegramError as exc:
            log.warning("cannot message %s: %s", chat_id, exc)


def main(argv: list[str] | None = None) -> int:
    """``python -m flightwatch.bot`` — same flags as ``flightwatch bot``."""
    from ..cli import main as cli_main

    return cli_main(["bot", *(argv if argv is not None else [])])
