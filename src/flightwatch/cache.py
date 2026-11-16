"""A tiny TTL cache for provider searches, shared by every chat in the process.

Twenty users watching "MAD → anywhere" used to mean twenty identical requests per
tick. Provider answers are the expensive, rate-limited part, and they do not
change in five minutes, so the engine asks the cache first.

Deliberately dumb: a dict, a lock and a monotonic clock. Nothing here needs to
survive a restart, and a stale entry costs one ignored deal, not a wrong alert.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from .models import Watch

DEFAULT_TTL_SECONDS = 900.0

_lock = threading.Lock()
_entries: dict[str, tuple[float, list[Any]]] = {}
_hits = 0
_misses = 0


def watch_key(provider: str, watch: Watch) -> str:
    """Everything that changes a provider answer, nothing that does not."""
    return "|".join(
        [
            provider,
            ",".join(watch.origins),
            ",".join(watch.destinations),
            watch.destination_country or "",
            watch.date_from.isoformat(),
            watch.date_to.isoformat(),
            "rt" if watch.round_trip else "ow",
            f"{watch.trip_days[0]}-{watch.trip_days[1]}" if watch.trip_days else "",
            ",".join(str(day) for day in watch.depart_weekdays or ()),
            watch.return_from or "",
            watch.currency,
            watch.market,
            str(watch.adults),
        ]
    )


def ttl_from_env(env: dict[str, str] | None) -> float:
    raw = (env or {}).get("CACHE_TTL_SECONDS", "").strip()
    if not raw:
        return DEFAULT_TTL_SECONDS
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_TTL_SECONDS
    return max(0.0, value)


def search(
    provider: Any,
    watch: Watch,
    *,
    ttl: float = DEFAULT_TTL_SECONDS,
    loader: Callable[[], list[Any]] | None = None,
) -> list[Any]:
    """Return a provider's fares, reusing a result younger than ``ttl`` seconds."""
    global _hits, _misses
    if ttl <= 0:
        return loader() if loader else provider.search(watch)
    key = watch_key(provider.name, watch)
    now = time.monotonic()
    with _lock:
        entry = _entries.get(key)
        if entry and now - entry[0] < ttl:
            _hits += 1
            return list(entry[1])
    _misses += 1
    fares = loader() if loader else provider.search(watch)
    with _lock:
        _entries[key] = (now, list(fares))
    return fares


def stats() -> dict[str, float]:
    with _lock:
        total = _hits + _misses
        return {
            "entries": float(len(_entries)),
            "hits": float(_hits),
            "misses": float(_misses),
            "hit_rate": (_hits / total) if total else 0.0,
        }


def clear() -> None:
    global _hits, _misses
    with _lock:
        _entries.clear()
        _hits = 0
        _misses = 0
