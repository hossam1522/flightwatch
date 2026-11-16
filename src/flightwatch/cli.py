"""Command line interface: ``flightwatch <command>`` / ``python -m flightwatch``.

Exit codes are part of the contract:

* ``0`` — ran fine, nothing to report
* ``1`` — configuration or runtime failure
* ``2`` — alerts were found (handy for shell conditionals and CI steps)
"""

from __future__ import annotations

import argparse
import json as jsonlib
import logging
import os
import sys
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from . import __version__
from .config import ConfigError, load_config
from .engine import RunResult, commercial_mode, run
from .models import Alert, Fare, Watch, fmt_money
from .notify import build_transports, describe_watch, dispatch, render_alert
from .providers import PROVIDERS
from .store import Store

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_ALERTS = 2

INIT_TEMPLATE = """\
# FlightWatch configuration — see https://github.com/hossam/flightwatch
#
# Secrets never live here: tokens are read from environment variables.

[defaults]
currency = "EUR"
providers = ["ryanair"]
cooldown_hours = 12
drop_percent = 15
max_alerts = 3

# Cheapest round trip from Madrid to Rome, 3-5 nights, all of February.
[[watch]]
name = "Rome in February"
from = "MAD"
to = ["FCO", "CIA"]
date_from = {month:%Y-%m}-01
date_to = {month:%Y-%m}-28
round_trip = true
trip_days = [3, 5]
max_price = 45

# Anywhere from Madrid, one way, next month, under 30 EUR.
[[watch]]
name = "Surprise me from Madrid"
from = "MAD"
date_from = {month:%Y-%m}-01
date_to = {month:%Y-%m}-28
max_price = 30
"""


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if getattr(args, "verbose", False) else logging.WARNING,
        format="%(levelname).1s %(message)s",
        stream=sys.stderr,
    )
    try:
        return int(args.handler(args))
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        return 130


def build_parser() -> argparse.ArgumentParser:
    # `-c` and `-v` are accepted both before and after the subcommand. SUPPRESS
    # defaults keep the subparser from overwriting what the top-level parser saw.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "-c",
        "--config",
        default=argparse.SUPPRESS,
        help="config file (default: config.toml, or $FLIGHTWATCH_CONFIG)",
    )
    common.add_argument(
        "-v", "--verbose", action="store_true", default=argparse.SUPPRESS, help="debug logging"
    )

    parser = argparse.ArgumentParser(
        prog="flightwatch",
        parents=[common],
        description="Watch flight routes and get told when the price is right.",
    )
    parser.add_argument("--version", action="version", version=f"flightwatch {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", parents=[common], help="write a starter config.toml")
    init.add_argument("--force", action="store_true", help="overwrite an existing file")
    init.set_defaults(handler=cmd_init)

    check = sub.add_parser("check", parents=[common], help="search now and notify about matches")
    check.add_argument(
        "-w", "--watch", action="append", metavar="NAME", help="only this watch (repeatable)"
    )
    check.add_argument(
        "-n", "--dry-run", action="store_true", help="search and print, send nothing"
    )
    check.add_argument("--json", action="store_true", help="machine-readable output")
    check.set_defaults(handler=cmd_check)

    history = sub.add_parser("history", parents=[common], help="recent fares and all-time lows")
    history.add_argument("-w", "--watch", metavar="NAME", help="only this watch")
    history.add_argument("-n", "--limit", type=int, default=15, help="rows to show (default: 15)")
    history.add_argument("--lows", action="store_true", help="show all-time lows per route")
    history.set_defaults(handler=cmd_history)

    providers = sub.add_parser(
        "providers", parents=[common], help="list fare sources and their requirements"
    )
    providers.set_defaults(handler=cmd_providers)

    doctor = sub.add_parser(
        "doctor", parents=[common], help="check config, state and notification setup"
    )
    doctor.add_argument("--live", action="store_true", help="also query each provider once")
    doctor.set_defaults(handler=cmd_doctor)

    test = sub.add_parser(
        "test-notify", parents=[common], help="send a sample alert to every configured channel"
    )
    test.set_defaults(handler=cmd_test_notify)

    publish = sub.add_parser(
        "publish", parents=[common], help="post today's deals digest to the Telegram channel"
    )
    publish.add_argument(
        "--chat", default=None, help="channel id or @username (default: $CHANNEL_ID)"
    )
    publish.add_argument("--origins", default=None, help="comma separated IATA codes")
    publish.add_argument("--per-origin", type=int, default=2, help="deals per origin (default: 2)")
    publish.add_argument(
        "--trip",
        choices=("one-way", "round-trip"),
        default="one-way",
        help="one-way deals or return trips (default: one-way)",
    )
    publish.add_argument(
        "--max-price", type=float, default=None, help="only fares below this price"
    )
    publish.add_argument("--data-dir", default=".", help="where the posted log lives")
    publish.add_argument("--dry-run", action="store_true", help="print the digest, send nothing")
    publish.set_defaults(handler=cmd_publish)

    bot = sub.add_parser("bot", parents=[common], help="run the Telegram bot")
    bot.add_argument(
        "--data-dir", default=".", help="where the bot keeps its database (default: current dir)"
    )
    bot.add_argument(
        "--interval", type=int, default=120, help="minutes between checks, 30-1440 (default: 120)"
    )
    bot.add_argument(
        "--api-base", default=None, help="Telegram API base URL (default: https://api.telegram.org)"
    )
    bot.add_argument(
        "--once", action="store_true", help="run one scheduling pass and exit, without polling"
    )
    bot.set_defaults(handler=cmd_bot)

    health = sub.add_parser(
        "healthcheck",
        help="exit 0 when the Telegram token and API answer (for Docker HEALTHCHECK)",
    )
    health.add_argument("--api-base", default=None, help="Telegram API base URL")
    health.set_defaults(handler=cmd_healthcheck)
    return parser


# -- commands --------------------------------------------------------------
def cmd_init(args: argparse.Namespace) -> int:
    target = Path(getattr(args, "config", None) or "config.toml")
    if target.exists() and not args.force:
        print(f"{target} already exists (use --force to overwrite)", file=sys.stderr)
        return EXIT_ERROR
    month = (date.today().replace(day=1) + timedelta(days=32)).replace(day=1)
    target.write_text(INIT_TEMPLATE.format(month=month), encoding="utf-8")
    print(f"wrote {target} — edit the watches, then run: flightwatch check --dry-run")
    return EXIT_OK


def cmd_check(args: argparse.Namespace) -> int:
    config = load_config(getattr(args, "config", None))
    result = run(config, only=args.watch, dry_run=args.dry_run)
    if args.json:
        print(jsonlib.dumps(_as_dict(result), indent=2, ensure_ascii=False))
    else:
        _print_run(result)
    return EXIT_ALERTS if result.alerts else EXIT_OK


def cmd_history(args: argparse.Namespace) -> int:
    config = load_config(getattr(args, "config", None))
    with Store(config.state_path) as store:
        rows = (
            store.lows(args.watch, limit=args.limit)
            if args.lows
            else store.history(args.watch, limit=args.limit)
        )
        summary = (
            store.summary()
            if not args.watch
            else [r for r in store.summary() if r["watch"] == args.watch]
        )
    if not rows:
        print("no fares recorded yet — run `flightwatch check` first")
        return EXIT_OK
    for row in summary:
        print(
            f"{row['watch']}: {row['samples']} samples · "
            f"best {fmt_money(Decimal(str(row['best_price'])))} · "
            f"first {row['first_seen'][:16]} · last {row['last_seen'][:16]}"
        )
    print()
    if args.lows:
        print(f"{'WATCH':<22} {'ROUTE':<12} {'DEPART':<11} {'RETURN':<11} {'BEST':>8} {'N':>4}")
        for row in rows:
            route = f"{row['origin']}-{row['destination']}"
            print(
                f"{row['watch'][:22]:<22} {route:<12} {row['departure']:<11}"
                f" {row['return_date'] or '-':<11} {row['best_price']:>8.2f} {row['samples']:>4}"
            )
    else:
        print(
            f"{'WHEN':<17} {'WATCH':<20} {'ROUTE':<11} {'DEPART':<11} {'RETURN':<11} {'PRICE':>8}"
        )
        for row in rows:
            route = f"{row['origin']}-{row['destination']}"
            when = row["seen_at"][:16].replace("T", " ")
            print(
                f"{when:<17} {row['watch'][:20]:<20} {route:<11} {row['departure']:<11}"
                f" {row['return_date'] or '-':<11} {row['price']:>8}"
            )
    return EXIT_OK


def cmd_providers(_args: argparse.Namespace) -> int:
    mode = os.environ.get("FLIGHTWATCH_MODE", "personal").strip().lower()
    print(f"mode: {mode}  (FLIGHTWATCH_MODE=personal|commercial)\n")
    print(f"{'NAME':<16} {'STATUS':<10} {'LICENCE':<12} REQUIREMENTS")
    for name, provider in sorted(PROVIDERS.items()):
        missing = provider.missing_env()
        status = "ready" if not missing else "needs key"
        if mode == "commercial" and not provider.commercial_ok:
            status = "blocked"
        requires = ", ".join(provider.env_vars) or "nothing"
        if missing:
            requires += f" (missing: {', '.join(missing)})"
        print(f"{name:<16} {status:<10} {provider.license:<12} {requires}")
        print(f"{'':<39}{provider.summary}")
        if provider.licence_note:
            print(f"{'':<39}{provider.licence_note}")
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    config = load_config(getattr(args, "config", None))
    count = len(config.watches)
    print(f"config    {config.path}  ({count} watch{'es' if count != 1 else ''})")
    print(f"state     {config.state_path}")
    for watch in config.watches:
        print(f"  ·       {describe_watch(watch)}")
    transports = build_transports(os.environ)
    names = ", ".join(t.name for t in transports) or "none — alerts would only be printed"
    print(f"channels  {names}")

    problems: list[str] = []
    for watch in config.watches:
        for name in watch.providers:
            provider = PROVIDERS.get(name)
            if provider is None:
                problems.append(f"{watch.name}: unknown provider {name!r}")
            elif not provider.available(os.environ):
                missing = ", ".join(provider.missing_env())
                problems.append(f"{watch.name}: provider {name} needs {missing}")
            elif commercial_mode() and not provider.commercial_ok:
                problems.append(
                    f"{watch.name}: {name} has no commercial licence and will be skipped"
                )
    try:
        with Store(config.state_path) as store:
            store.summary()
        print("state ok  readable and writable")
    except Exception as exc:  # noqa: BLE001 - doctor reports, never raises
        problems.append(f"state file unusable: {exc}")

    if args.live:
        for watch in config.watches:
            for name in watch.providers:
                provider = PROVIDERS.get(name)
                if provider is None or not provider.available(os.environ):
                    continue
                try:
                    found = provider(env=os.environ).search(watch)
                    matching = [f for f in found if watch.allows(f)]
                    print(
                        f"  live    {watch.name}/{name}: {len(found)} fares, {len(matching)} match"
                    )
                except Exception as exc:  # noqa: BLE001
                    problems.append(f"live query {watch.name}/{name} failed: {exc}")

    if problems:
        print("\nproblems:")
        for problem in problems:
            print(f"  ! {problem}")
        return EXIT_ERROR
    print("\nall good")
    return EXIT_OK


def cmd_test_notify(_args: argparse.Namespace) -> int:
    transports = build_transports(os.environ)
    if not transports:
        print(
            "no channel configured — set TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID, NTFY_TOPIC, "
            "DISCORD_WEBHOOK_URL or WEBHOOK_URL",
            file=sys.stderr,
        )
        return EXIT_ERROR
    alert = _sample_alert()
    outcome = dispatch([alert], transports)
    print(render_alert(alert))
    print()
    print(f"delivered: {', '.join(outcome.delivered) or 'none'}")
    for name, reason in outcome.failed:
        print(f"failed: {name}: {reason}")
    return EXIT_OK if outcome.ok else EXIT_ERROR


# -- helpers ---------------------------------------------------------------
def cmd_publish(args: argparse.Namespace) -> int:
    """Post (or print) the daily digest for a public channel."""
    from .bot.api import TelegramAPI
    from .publisher import publish_once

    chat = args.chat or os.environ.get("CHANNEL_ID") or "@dry-run"
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not args.dry_run and not token:
        print("channel: TELEGRAM_BOT_TOKEN is required to publish", file=sys.stderr)
        return EXIT_ERROR

    origins = (
        tuple(code.strip().upper() for code in args.origins.split(",") if code.strip())
        if args.origins
        else None
    )
    digest = publish_once(
        TelegramAPI(token) if token else None,
        chat,
        data_dir=args.data_dir,
        origins=origins,
        per_origin=args.per_origin,
        max_price=Decimal(str(args.max_price)) if args.max_price else None,
        trip=args.trip,
        dry_run=args.dry_run,
    )
    if digest.empty:
        print("sin ofertas nuevas para el canal")
        return EXIT_OK
    print(digest.text)
    if not args.dry_run:
        print(f"\nenviadas {len(digest.fares)} ofertas a {chat}")
    return EXIT_OK


def cmd_healthcheck(args: argparse.Namespace) -> int:
    """Cheap liveness check: one getMe call, exit code as the answer."""
    from .bot.api import DEFAULT_BASE, TelegramAPI, TelegramError

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        print("healthcheck: TELEGRAM_BOT_TOKEN is not set")
        return 2
    api = TelegramAPI(
        token, base=args.api_base or os.environ.get("TELEGRAM_API_BASE") or DEFAULT_BASE
    )
    try:
        me = api.get_me()
    except TelegramError as exc:
        print(f"healthcheck: Telegram said no: {exc}")
        return 1
    except Exception as exc:  # noqa: BLE001 - any failure means "not healthy"
        print(f"healthcheck: {exc}")
        return 1
    print(f"healthcheck: ok @{me.get('username', '?')}")
    return 0


def cmd_bot(args: argparse.Namespace) -> int:
    """Run the Telegram bot (long polling) or a single scheduling pass."""
    from .bot.app import Bot

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    try:
        bot = Bot(
            token or None,
            data_dir=args.data_dir,
            interval_minutes=args.interval,
            api_base=args.api_base,
        )
    except ValueError as exc:
        print(f"bot: {exc}", file=sys.stderr)
        print(
            "Crea un bot con @BotFather (/newbot) y exporta TELEGRAM_BOT_TOKEN=123456:AAH…",
            file=sys.stderr,
        )
        return EXIT_ERROR

    if args.once:
        ran = bot.run_due_chats(force=True)
        counts = bot.store.counts()
        print(
            f"{ran} chat(s) revisados · {counts['users']} usuarios · "
            f"{counts['watches']} alertas activas"
        )
        return EXIT_OK

    print("FlightWatch bot arrancando… Ctrl-C para parar", file=sys.stderr)
    try:
        bot.run()
    except KeyboardInterrupt:
        print("\nHasta luego.", file=sys.stderr)
    return EXIT_OK


def _sample_alert() -> Alert:
    today = date.today()
    departure = today + timedelta(days=30)
    watch = Watch(
        name="FlightWatch self-test",
        origins=("MAD",),
        destinations=("FCO",),
        date_from=departure,
        date_to=departure + timedelta(days=7),
        max_price=Decimal("45.00"),
        round_trip=True,
        trip_days=(3, 3),
        drop_percent=15.0,
    )
    fare = Fare(
        provider="self-test",
        origin="MAD",
        destination="FCO",
        departure=departure,
        return_date=departure + timedelta(days=3),
        price=Decimal("42.99"),
        currency="EUR",
        destination_name="Rome Fiumicino",
        airline="Ryanair",
        flight_number="FR9602",
        departure_time="06:00",
        booking_url="https://www.google.com/travel/flights",
    )
    return Alert(watch=watch, fare=fare, reason="first")


def _print_run(result: RunResult) -> None:
    for alert in result.alerts:
        print(render_alert(alert))
        print()
    if result.alerts and result.dry_run:
        print(f"(dry run: {len(result.alerts)} alert(s) not sent)")
    summary = (
        f"{len(result.alerts)} alert{'s' if len(result.alerts) != 1 else ''} · "
        f"{result.fares_seen} fare{'s' if result.fares_seen != 1 else ''} checked · "
        f"{result.watches} watch{'es' if result.watches != 1 else ''} · {result.duration_s:.1f}s"
    )
    if result.delivered:
        summary += f" · sent via {', '.join(result.delivered)}"
    print(summary)
    for error in result.errors:
        print(f"warning: {error}", file=sys.stderr)


def _as_dict(result: RunResult) -> dict[str, Any]:
    return {
        "started_at": result.started_at.isoformat(),
        "duration_s": round(result.duration_s, 3),
        "watches": result.watches,
        "fares_seen": result.fares_seen,
        "alerts": [_alert_dict(alert) for alert in result.alerts],
        "errors": result.errors,
        "delivered": result.delivered,
        "failed": [{"channel": name, "error": reason} for name, reason in result.failed],
        "dry_run": result.dry_run,
    }


def _alert_dict(alert: Alert) -> dict[str, Any]:
    fare = alert.fare
    return {
        "watch": alert.watch_name,
        "reason": alert.reason,
        "provider": fare.provider,
        "origin": fare.origin,
        "destination": fare.destination,
        "destination_name": fare.destination_name,
        "departure": fare.departure.isoformat(),
        "return": fare.return_date.isoformat() if fare.return_date else None,
        "price": str(fare.price),
        "currency": fare.currency,
        "airline": fare.airline,
        "flight_number": fare.flight_number,
        "booking_url": fare.booking_url,
        "gate": fare.gate,
        "previous_price": str(alert.previous_price) if alert.previous_price else None,
        "human": render_alert(alert),
    }


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
