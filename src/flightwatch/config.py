"""Turn ``config.toml`` into validated, immutable :class:`Watch` objects.

Design rule: be strict. A watcher that silently ignores ``maxprice`` (typo) is
worse than one that refuses to start, so unknown keys, impossible date windows
and round trips without a trip length are hard errors with a hint.
"""

from __future__ import annotations

import difflib
import os
import tomllib
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .countries import COUNTRIES, MAX_COUNTRY_ORIGINS, airports_of
from .models import Watch
from .weekdays import parse_weekdays

DEFAULT_CONFIG_NAME = "config.toml"
DEFAULT_STATE_PATH = ".state/flightwatch.sqlite3"
ANYWHERE_ALIASES = frozenset({"", "*", "ANY", "ANYWHERE"})

DEFAULTS: dict[str, Any] = {
    "currency": "EUR",
    "providers": ["ryanair"],
    "cooldown_hours": 12.0,
    "drop_percent": 15.0,
    "max_alerts": 3,
    "market": "en-gb",
    "adults": 1,
    "round_trip": False,
    "max_price": None,
}

WATCH_KEYS = frozenset(
    {
        "name",
        "from",
        "to",
        "date_from",
        "date_to",
        "max_price",
        "trip_days",
        "return_from",
        "depart_weekdays",
        "route",
        "leg_stay_days",
    }
) | frozenset(DEFAULTS)

# Keys that make sense as a global default; routes and trip length stay per-watch.
DEFAULTS_KEYS = (WATCH_KEYS - {"name", "from", "to", "date_from", "date_to", "trip_days"}) | {
    "state"
}


class ConfigError(ValueError):
    """The config file is missing, unparsable or self-contradictory."""


@dataclass(frozen=True, slots=True)
class Config:
    """Everything a run needs: the watches plus where state lives."""

    watches: tuple[Watch, ...]
    path: Path
    state_path: Path

    def by_name(self, name: str) -> Watch:
        for watch in self.watches:
            if watch.name.casefold() == name.casefold():
                return watch
        known = ", ".join(w.name for w in self.watches)
        raise ConfigError(f"unknown watch {name!r}; configured: {known}")


def load_config(path: str | Path | None = None) -> Config:
    """Read and validate the config file (``FLIGHTWATCH_CONFIG`` overrides)."""
    chosen = path or os.environ.get("FLIGHTWATCH_CONFIG") or DEFAULT_CONFIG_NAME
    config_path = Path(chosen).expanduser()
    if not config_path.exists():
        raise ConfigError(
            f"config file not found: {config_path}\n"
            f"Copy config.example.toml to {config_path.name} and edit the watches."
        )
    try:
        data = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{config_path}: invalid TOML: {exc}") from exc
    return parse_config(data, path=config_path)


def parse_config(data: dict[str, Any], *, path: Path = Path(DEFAULT_CONFIG_NAME)) -> Config:
    """Validate an already-parsed TOML document. Kept separate to ease testing."""
    unknown = set(data) - {"defaults", "watch"}
    if unknown:
        raise ConfigError(_unknown("top level", unknown, {"defaults", "watch"}))

    raw_defaults = data.get("defaults") or {}
    if not isinstance(raw_defaults, dict):
        raise ConfigError("[defaults] must be a table")
    unknown = set(raw_defaults) - DEFAULTS_KEYS
    if unknown:
        raise ConfigError(_unknown("[defaults]", unknown, DEFAULTS_KEYS))
    defaults = {**DEFAULTS, **raw_defaults}
    state_path = Path(raw_defaults.get("state", DEFAULT_STATE_PATH))

    raw_watches = data.get("watch") or []
    if isinstance(raw_watches, dict):
        raise ConfigError("[[watch]] must be an array of tables: write [[watch]], not [watch]")
    if not raw_watches:
        raise ConfigError("no [[watch]] entries: nothing to watch")

    watches = tuple(
        _build_watch(entry, defaults, index) for index, entry in enumerate(raw_watches, 1)
    )
    seen: set[str] = set()
    for watch in watches:
        key = watch.name.casefold()
        if key in seen:
            raise ConfigError(f"duplicate watch name: {watch.name!r} (names must be unique)")
        seen.add(key)

    if not state_path.is_absolute():
        state_path = path.expanduser().resolve().parent / state_path
    return Config(watches=watches, path=path, state_path=state_path)


def _build_watch(entry: Any, defaults: dict[str, Any], index: int) -> Watch:
    if not isinstance(entry, dict):
        raise ConfigError(f"[[watch]] #{index} must be a table")
    unknown = set(entry) - WATCH_KEYS
    label = str(entry.get("name") or f"[[watch]] #{index}")
    if unknown:
        raise ConfigError(_unknown(label, unknown, WATCH_KEYS))

    name = str(entry.get("name") or f"watch-{index}").strip()
    if not name:
        raise ConfigError(f"[[watch]] #{index}: `name` cannot be empty")

    legs = _route(entry.get("route"), name)
    if legs and (entry.get("from") or entry.get("to")):
        raise ConfigError(f"{name}: use `route` or `from`/`to`, not both")

    origins = _origin_list(entry.get("from"), f"{name}: `from`")
    if not origins and legs:
        origins = (legs[0],)
    if not origins:
        raise ConfigError(f"{name}: `from` is required (one or more departure IATA codes)")
    destinations, destination_country = _destination_list(entry.get("to"), f"{name}: `to`")

    date_from = _as_date(entry.get("date_from"), f"{name}: `date_from`")
    date_to = _as_date(entry.get("date_to"), f"{name}: `date_to`")
    if date_from is None or date_to is None:
        raise ConfigError(f"{name}: `date_from` and `date_to` are required (e.g. 2027-02-01)")
    if date_from > date_to:
        raise ConfigError(f"{name}: `date_from` ({date_from}) is after `date_to` ({date_to})")

    round_trip = _as_bool(entry.get("round_trip", defaults["round_trip"]), f"{name}: `round_trip`")
    trip_days = _as_trip_days(entry.get("trip_days"), f"{name}: `trip_days`")
    if round_trip and trip_days is None:
        raise ConfigError(
            f"{name}: `round_trip = true` needs `trip_days = [min, max]`"
            " so the return leg can be searched"
        )

    max_price = _as_decimal(
        entry.get("max_price", defaults.get("max_price")), f"{name}: `max_price`"
    )
    if max_price is not None and max_price <= 0:
        raise ConfigError(f"{name}: `max_price` must be greater than zero")

    return_from = _as_optional_iata(entry.get("return_from"), f"{name}: `return_from`")
    if return_from:
        if not round_trip or trip_days is None:
            raise ConfigError(
                f"{name}: `return_from` (open-jaw) needs `round_trip = true` and `trip_days`"
            )
        if destination_country and country_code_of(return_from) == destination_country:
            raise ConfigError(
                f"{name}: `return_from` is in the destination country;"
                " a country destination needs a return airport elsewhere"
            )
        if return_from in destinations:
            raise ConfigError(f"{name}: `return_from` must differ from the destination")
        if return_from in origins:
            raise ConfigError(
                f"{name}: `return_from` equals the origin; that is a normal round trip"
            )

    return Watch(
        name=name,
        origins=origins,
        destinations=destinations,
        destination_country=destination_country,
        date_from=date_from,
        date_to=date_to,
        max_price=max_price,
        currency=_as_currency(entry.get("currency", defaults["currency"]), f"{name}: `currency`"),
        round_trip=round_trip,
        trip_days=trip_days,
        providers=_as_providers(
            entry.get("providers", defaults["providers"]), f"{name}: `providers`"
        ),
        cooldown_hours=_as_float(
            entry.get("cooldown_hours", defaults["cooldown_hours"]), f"{name}: `cooldown_hours`"
        ),
        drop_percent=_as_float(
            entry.get("drop_percent", defaults["drop_percent"]), f"{name}: `drop_percent`"
        ),
        max_alerts=_as_int(
            entry.get("max_alerts", defaults["max_alerts"]), f"{name}: `max_alerts`"
        ),
        market=str(entry.get("market", defaults["market"])),
        adults=_as_int(entry.get("adults", defaults["adults"]), f"{name}: `adults`"),
        return_from=return_from,
        legs=legs,
        leg_stay_days=_as_int(entry.get("leg_stay_days", 2), f"{name}: `leg_stay_days`"),
        depart_weekdays=_weekdays(entry.get("depart_weekdays"), f"{name}: `depart_weekdays`"),
    )


def _route(value: Any, name: str) -> tuple[str, ...] | None:
    """``route = ["MAD", "FCO", "VCE", "MAD"]`` → an ordered chain of airports."""
    if value is None:
        return None
    items = value if isinstance(value, (list, tuple)) else [value]
    codes: list[str] = []
    for item in items:
        for part in str(item).replace(",", " ").split():
            code = part.strip().upper()
            if not (len(code) == 3 and code.isalpha()):
                raise ConfigError(f"{name}: `route` has {part!r}, which is not an IATA code")
            codes.append(code)
    if len(codes) < 3:
        raise ConfigError(f"{name}: `route` needs at least three airports (two legs)")
    if any(a == b for a, b in zip(codes, codes[1:], strict=False)):
        raise ConfigError(f"{name}: `route` repeats an airport back to back")
    return tuple(codes)


def _weekdays(value: Any, field: str) -> tuple[int, ...] | None:
    try:
        return parse_weekdays(value)
    except ValueError as exc:
        raise ConfigError(f"{field}: {exc}") from exc


def _origin_list(value: Any, field: str) -> tuple[str, ...]:
    """Airports, or a country that expands to its main airports."""
    if value is None:
        return ()
    items = value if isinstance(value, (list, tuple)) else [value]
    codes: list[str] = []
    for item in items:
        if isinstance(item, str) and len(item.strip()) == 2 and item.strip().upper() in COUNTRIES:
            for airport in airports_of(item.strip().upper(), limit=MAX_COUNTRY_ORIGINS):
                if airport not in codes:
                    codes.append(airport)
            continue
        for code in _iata_list(item, field):
            if code not in codes:
                codes.append(code)
    return tuple(codes)


def _destination_list(value: Any, field: str) -> tuple[tuple[str, ...], str | None]:
    """Airports, "anywhere", or a single country (which filters instead of listing)."""
    if value is None:
        return (), None
    if isinstance(value, str) and len(value.strip()) == 2 and value.strip().upper() in COUNTRIES:
        return (), value.strip().upper()
    return _iata_list(value, field, allow_anywhere=True), None


def country_code_of(airport: str) -> str | None:
    from .countries import country_of

    return country_of(airport)


def _as_optional_iata(value: Any, field: str) -> str | None:
    if value is None:
        return None
    codes = _iata_list(value, field)
    if len(codes) != 1:
        raise ConfigError(f"{field}: one airport code, not {len(codes)}")
    return codes[0]


def _iata_list(value: Any, field: str, *, allow_anywhere: bool = False) -> tuple[str, ...]:
    if value is None:
        return ()
    items = value if isinstance(value, (list, tuple)) else [value]
    codes: list[str] = []
    for item in items:
        if isinstance(item, str):
            parts = [p for p in item.replace(",", " ").split() if p]
        else:
            raise ConfigError(f"{field}: expected an IATA code or a list of them, got {item!r}")
        for part in parts:
            code = part.strip().upper()
            if allow_anywhere and code in ANYWHERE_ALIASES:
                return ()
            if not (len(code) == 3 and code.isalpha()):
                raise ConfigError(f"{field}: {part!r} is not a 3-letter IATA code")
            if code not in codes:
                codes.append(code)
    return tuple(codes)


def _as_date(value: Any, field: str) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError as exc:
            raise ConfigError(f"{field}: {value!r} is not an ISO date (YYYY-MM-DD)") from exc
    raise ConfigError(f"{field}: expected a date, got {value!r}")


def _as_decimal(value: Any, field: str) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as exc:
        raise ConfigError(f"{field}: {value!r} is not a number") from exc


def _as_bool(value: Any, field: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in {"true", "false", "yes", "no", "1", "0"}:
        return value.strip().lower() in {"true", "yes", "1"}
    raise ConfigError(f"{field}: expected true or false, got {value!r}")


def _as_float(value: Any, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{field}: {value!r} is not a number") from exc
    if number < 0:
        raise ConfigError(f"{field}: must not be negative")
    return number


def _as_int(value: Any, field: str, minimum: int = 1) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{field}: {value!r} is not an integer") from exc
    if number < minimum:
        raise ConfigError(f"{field}: must be at least {minimum}")
    return number


def _as_currency(value: Any, field: str) -> str:
    code = str(value).strip().upper()
    if len(code) != 3 or not code.isalpha():
        raise ConfigError(f"{field}: {value!r} is not a 3-letter currency code")
    return code


def _as_providers(value: Any, field: str) -> tuple[str, ...]:
    items = value if isinstance(value, (list, tuple)) else [value]
    providers = [str(item).strip().lower() for item in items if str(item).strip()]
    if not providers:
        raise ConfigError(f"{field}: at least one provider is required")
    return tuple(dict.fromkeys(providers))


def _as_trip_days(value: Any, field: str) -> tuple[int, int] | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ConfigError(f"{field}: expected an integer or [min, max]")
    if isinstance(value, int):
        low = high = value
    elif isinstance(value, str) and "-" in value:
        low_text, high_text = value.split("-", 1)
        low, high = _as_int(low_text, field, 0), _as_int(high_text, field, 0)
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        low, high = _as_int(value[0], field, 0), _as_int(value[1], field, 0)
    else:
        raise ConfigError(f"{field}: expected an integer or [min, max], got {value!r}")
    if low > high:
        raise ConfigError(f"{field}: min ({low}) is greater than max ({high})")
    return (low, high)


def _unknown(scope: str, unknown: set[str], allowed: frozenset[str] | set[str]) -> str:
    hints = []
    for key in sorted(unknown):
        match = difflib.get_close_matches(key, list(allowed), n=1)
        hints.append(f"{key!r}" + (f" (did you mean {match[0]!r}?)" if match else ""))
    return f"{scope}: unknown key(s) {', '.join(hints)}; allowed: {', '.join(sorted(allowed))}"
