"""The pipeline: fetch → filter → decide → notify → record.

Everything here is synchronous and boring on purpose. A run is a handful of
HTTP calls and a few hundred rows in SQLite; there is nothing to gain from
concurrency, and a lot to lose in politeness toward the providers.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta

from . import cache
from .config import Config
from .models import Alert, Fare, Watch
from .notify import DispatchResult, Transport, build_transports, dispatch
from .providers import PROVIDERS, Provider
from .store import Store, utcnow

log = logging.getLogger(__name__)

# Calendars do not go further than a year; asking beyond it is wasted requests.
PROVIDER_HORIZON_DAYS = 330


@dataclass(slots=True)
class RunResult:
    """Everything that happened, so the CLI (and tests) can report honestly."""

    started_at: datetime
    finished_at: datetime
    watches: int
    fares_seen: int
    alerts: list[Alert] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    dry_run: bool = False
    delivered: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)

    @property
    def duration_s(self) -> float:
        return (self.finished_at - self.started_at).total_seconds()


def run(
    config: Config,
    *,
    only: Sequence[str] | None = None,
    dry_run: bool = False,
    store: Store | None = None,
    transports: Sequence[Transport] | None = None,
    env: Mapping[str, str] | None = None,
    lang: str = "en",
) -> RunResult:
    """Run every configured (or selected) watch once and notify about the hits."""
    watches = _select(config, only)
    started = utcnow()
    own_store = store is None
    store = store or Store(config.state_path)
    run_id = store.start_run(now=started)
    result = RunResult(
        started_at=started, finished_at=started, watches=len(watches), fares_seen=0, dry_run=dry_run
    )

    try:
        for watch in watches:
            if watch.legs:
                if not reachable(watch, started.date()):
                    log.info("skipping %s: window outside the providers' horizon", watch.name)
                    continue
                log.info("multi-city %s (%s)", watch.name, watch.route_label())
                combined, leg_errors = _collect_multi_city(watch, env=env)
                result.fares_seen += len(combined)
                result.errors.extend(leg_errors)
                matching = [fare for fare in combined if watch.allows(fare)]
                if matching:
                    store.record_fares(watch.name, matching, now=started)
                    log.info("  combined itinerary: %s", matching[0].note)
                for fare in _rank(matching)[: watch.max_alerts]:
                    alert = _decide(store, watch, fare, now=started, run_started=started)
                    if alert is not None:
                        result.alerts.append(alert)
                continue
            if not reachable(watch, started.date()):
                log.info("skipping %s: window outside the providers' horizon", watch.name)
                continue
            log.info("watching %s (%s)", watch.name, watch.route_label())
            fares, errors = _collect(watch, env=env)
            result.fares_seen += len(fares)
            result.errors.extend(errors)

            matching = [fare for fare in fares if watch.allows(fare)]
            if matching:
                store.record_fares(watch.name, matching, now=started)
            log.info("  %d fares fetched, %d match the watch", len(fares), len(matching))

            for fare in _rank(matching)[: watch.max_alerts]:
                alert = _decide(store, watch, fare, now=started, run_started=started)
                if alert is not None:
                    result.alerts.append(alert)

        result.finished_at = utcnow()
        if result.alerts and not dry_run:
            channels = list(
                transports if transports is not None else build_transports(env or os.environ)
            )
            if channels:
                outcome: DispatchResult = dispatch(result.alerts, channels, lang=lang)
                result.delivered, result.failed = outcome.delivered, outcome.failed
                if outcome.delivered:
                    _remember(store, result)
                else:
                    # Nothing got through: leave the alerts unannounced so the next
                    # run retries them instead of swallowing them.
                    result.errors.append(
                        "no channel delivered the alerts; they will be retried next run"
                    )
            else:
                # Printing to stdout is the fallback channel, and it counts as told.
                result.errors.append(
                    "alerts found but no notification channel configured: set TELEGRAM_BOT_TOKEN + "
                    "TELEGRAM_CHAT_ID, NTFY_TOPIC, DISCORD_WEBHOOK_URL or WEBHOOK_URL"
                )
                _remember(store, result)
        store.finish_run(
            run_id,
            fares_seen=result.fares_seen,
            alerts_sent=len(result.alerts) if not dry_run else 0,
            errors=result.errors,
            now=result.finished_at,
        )
    finally:
        if own_store:
            store.close()
    return result


def _remember(store: Store, result: RunResult) -> None:
    for alert in result.alerts:
        store.record_alert(alert.watch_name, alert.fare, now=result.finished_at)


def _select(config: Config, only: Sequence[str] | None) -> list[Watch]:
    if not only:
        return list(config.watches)
    return [config.by_name(name) for name in only]


def commercial_mode(env: Mapping[str, str] | None = None) -> bool:
    """``FLIGHTWATCH_MODE=commercial`` restricts runs to licensed sources."""
    source = env if env is not None else os.environ
    return source.get("FLIGHTWATCH_MODE", "personal").strip().lower() == "commercial"


def _collect_multi_city(
    watch: Watch, *, env: Mapping[str, str] | None
) -> tuple[list[Fare], list[str]]:
    """Cheapest chain of one-way legs, each leaving ``leg_stay_days`` after the previous.

    Greedy on purpose: the cheapest first leg is not always part of the cheapest
    full chain, but the alternative is a cartesian product of every fare, and for
    a personal watcher the difference does not pay for the requests.
    """
    assert watch.legs
    errors: list[str] = []
    picked: list[Fare] = []
    cursor = watch.date_from
    for origin, destination in zip(watch.legs, watch.legs[1:], strict=False):
        if cursor > watch.date_to:
            return [], [f"{watch.name}: no caben más tramos en la ventana"]
        leg_watch = replace(
            watch,
            origins=(origin,),
            destinations=(destination,),
            destination_country=watch.destination_country,
            round_trip=False,
            trip_days=None,
            legs=None,
            return_from=None,
            date_from=cursor,
        )
        fares, leg_errors = _collect(leg_watch, env=env)
        errors.extend(leg_errors)
        options = [fare for fare in fares if leg_watch.allows(fare)]
        if not options:
            return [], [*errors, f"{watch.name}: sin {origin}→{destination} en la ventana"]
        best = min(options, key=lambda fare: fare.price)
        picked.append(best)
        cursor = best.departure + timedelta(days=max(1, watch.leg_stay_days))
    total = sum((fare.price for fare in picked), start=picked[0].price * 0)
    note = " · ".join(f"{fare.origin}→{fare.destination} {fare.departure:%d/%m}" for fare in picked)
    combined = replace(
        picked[0],
        price=total,
        destination=picked[-1].destination,
        return_date=picked[-1].departure,
        note=note,
        booking_url=picked[0].booking_url,
    )
    return [combined], errors


def reachable(watch: Watch, today: date) -> bool:
    """False when no provider can possibly answer: past window or too far ahead."""
    if watch.date_to < today:
        return False
    return watch.date_from <= today + timedelta(days=PROVIDER_HORIZON_DAYS)


def current(watch: Watch, *, env: Mapping[str, str] | None = None) -> tuple[list[Fare], list[str]]:
    """Every fare on offer right now for ``watch``, with no alert decisions at all.

    The bot uses it to answer "what is there today?" after a run: the engine only
    speaks about new fares, which leaves a silent chat when nothing changed.
    """
    if watch.legs:
        return _collect_multi_city(watch, env=env)
    return _collect(watch, env=env)


def _collect(watch: Watch, *, env: Mapping[str, str] | None) -> tuple[list[Fare], list[str]]:
    """Ask every provider in the watch; a failing provider is data, not a crash."""
    fares: list[Fare] = []
    errors: list[str] = []
    # Process env plus whatever the caller passed: the caller wins, but a plain
    # `run()` still honours CACHE_TTL_SECONDS from the environment.
    resolved_env = dict(os.environ)
    if env:
        resolved_env.update(env)
    ttl = cache.ttl_from_env(resolved_env)
    commercial = commercial_mode(env)
    for name in watch.providers:
        provider_cls = PROVIDERS.get(name)
        if provider_cls is None:
            errors.append(
                f"{watch.name}: unknown provider {name!r} (known: {', '.join(sorted(PROVIDERS))})"
            )
            continue
        if commercial and not provider_cls.commercial_ok:
            errors.append(
                f"{watch.name}/{name}: skipped, no licence for commercial use "
                "(FLIGHTWATCH_MODE=commercial)"
            )
            log.warning("%s/%s skipped: not licensed for commercial use", watch.name, name)
            continue
        # The provider gets the merged env, not the caller's partial dict:
        # `env=` is a set of overrides, and dropping the process environment
        # silently hides every token configured there.
        provider: Provider = provider_cls(env=resolved_env)
        try:
            effective_ttl = provider_cls.cache_ttl or ttl
            found = cache.search(provider, watch, ttl=effective_ttl)
        except Exception as exc:  # noqa: BLE001 - one provider must not kill the run
            errors.append(f"{watch.name}/{name}: {exc}")
            log.warning("%s/%s failed: %s", watch.name, name, exc)
            continue
        log.info("  %s returned %d fares", name, len(found))
        fares.extend(found)
    return fares, errors


def _rank(fares: list[Fare]) -> list[Fare]:
    """Cheapest first; identical itineraries collapse, different providers do not."""
    best: dict[tuple[str, ...], Fare] = {}
    for fare in fares:
        key = fare.identity()
        current = best.get(key)
        if current is None or fare.price < current.price:
            best[key] = fare
    return sorted(best.values(), key=lambda fare: (fare.price, fare.departure))


def _decide(
    store: Store,
    watch: Watch,
    fare: Fare,
    *,
    now: datetime,
    run_started: datetime,
) -> Alert | None:
    """Alert on the first hit under budget, then only on a real drop.

    Repeat policy, in plain words:

    * Nothing announced yet for this itinerary → announce it.
    * Announced before → announce again only if the price fell by at least
      ``drop_percent``, and either ``cooldown_hours`` have passed or the drop is
      at least twice the threshold (a genuine crash breaks the cooldown).
    """
    best = store.best_price(watch.name, fare, before=run_started)

    last = store.last_alert(watch.name, fare)
    if last is None:
        return Alert(
            watch=watch,
            fare=fare,
            reason="first",
            best_price=best[0] if best else None,
            best_at=best[1] if best else None,
        )

    last_price, last_at = last
    if last_price <= 0:
        return None
    drop_pct = (last_price - fare.price) / last_price * 100
    if drop_pct < watch.drop_percent:
        return None
    if now - last_at < timedelta(hours=watch.cooldown_hours) and drop_pct < 2 * watch.drop_percent:
        log.debug("  holding %s: %.1f%% drop inside the cooldown window", fare.route, drop_pct)
        return None
    return Alert(
        watch=watch,
        fare=fare,
        reason="drop",
        previous_price=last_price,
        previous_at=last_at,
        best_price=best[0] if best and best[0] < last_price else None,
        best_at=best[1] if best and best[0] < last_price else None,
    )
