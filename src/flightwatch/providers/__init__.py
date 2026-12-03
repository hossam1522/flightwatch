"""Provider registry — the only place that knows every fare source by name."""

from __future__ import annotations

from .amadeus import AmadeusProvider
from .base import Provider, ProviderError, google_flights_url
from .googleflights import GoogleFlightsProvider
from .googleflights_web import GoogleFlightsWebProvider
from .ryanair import RyanairProvider
from .travelpayouts import TravelpayoutsProvider

PROVIDERS: dict[str, type[Provider]] = {
    provider.name: provider
    for provider in (
        RyanairProvider,
        TravelpayoutsProvider,
        AmadeusProvider,
        GoogleFlightsProvider,
        GoogleFlightsWebProvider,
    )
}


def get(name: str) -> type[Provider]:
    """Look up a provider class, failing loudly for a typo in the config."""
    try:
        return PROVIDERS[name.strip().lower()]
    except KeyError:
        raise ProviderError(
            f"unknown provider {name!r}; known: {', '.join(sorted(PROVIDERS))}"
        ) from None


__all__ = [
    "PROVIDERS",
    "AmadeusProvider",
    "GoogleFlightsProvider",
    "GoogleFlightsWebProvider",
    "Provider",
    "ProviderError",
    "RyanairProvider",
    "TravelpayoutsProvider",
    "get",
    "google_flights_url",
]
