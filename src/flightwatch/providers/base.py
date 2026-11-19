"""Provider contract: one method in, a list of normalised fares out.

Adding a source means writing one of these subclasses and registering it. The
engine knows nothing about Ryanair, Amadeus or anyone else — it only knows
``search(watch) -> list[Fare]``.
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from collections.abc import Mapping
from datetime import date
from typing import ClassVar
from urllib.parse import quote_plus

from ..models import Fare, Watch


class ProviderError(RuntimeError):
    """A provider cannot answer: missing credentials, unsupported query, bad payload."""


def google_flights_url(
    origin: str, destination: str, departure: date, return_date: date | None = None
) -> str:
    """A deep link a human can open and finish the booking in."""
    query = f"Flights from {origin} to {destination} on {departure.isoformat()}"
    if return_date is not None:
        query += f" through {return_date.isoformat()}"
    return f"https://www.google.com/travel/flights?q={quote_plus(query)}"


class Provider(ABC):
    """Base class for fare sources."""

    name: ClassVar[str] = ""
    summary: ClassVar[str] = ""
    env_vars: ClassVar[tuple[str, ...]] = ()
    requires_destination: ClassVar[bool] = False
    # "official" = licensed API or affiliate programme; "unofficial" = a public
    # endpoint of a company that has not licensed it for redistribution.
    license: ClassVar[str] = "official"
    commercial_ok: ClassVar[bool] = True
    licence_note: ClassVar[str] = ""
    # Providers with a hard quota set their own cache lifetime (seconds).
    cache_ttl: ClassVar[float] = 0.0

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        self.env = env if env is not None else os.environ

    @classmethod
    def available(cls, env: Mapping[str, str] | None = None) -> bool:
        source = env if env is not None else os.environ
        return all(bool(source.get(var)) for var in cls.env_vars)

    @classmethod
    def missing_env(cls, env: Mapping[str, str] | None = None) -> list[str]:
        source = env if env is not None else os.environ
        return [var for var in cls.env_vars if not source.get(var)]

    @abstractmethod
    def search(self, watch: Watch) -> list[Fare]:
        """Return every fare this provider can find for ``watch``.

        Implementations may return fares outside the watch window; the engine
        filters. They must not raise ``SystemExit`` and should wrap transport
        errors in :class:`ProviderError` when the cause is a provider problem.
        """

    def _require_destinations(self, watch: Watch) -> None:
        if self.requires_destination and watch.anywhere:
            raise ProviderError(
                f"{self.name}: `to` must list destinations — this provider cannot search 'anywhere'"
            )
