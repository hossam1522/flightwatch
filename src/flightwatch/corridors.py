"""Classic multi-city corridors, for suggesting where to fly back from.

Flying into Prague and out of Vienna (or Budapest) is a normal trip, not an
exotic open-jaw: these are the natural overland hops that make it cheaper and
nicer than doubling back.
"""

from __future__ import annotations

from .bot.airports import format_airport

CORRIDORS: tuple[tuple[str, ...], ...] = (
    ("PRG", "VIE", "BUD"),  # Praga–Viena–Budapest
    ("BER", "PRG", "VIE"),  # Berlín–Praga–Viena
    ("KRK", "PRG", "VIE"),  # Cracovia–Praga–Viena
    ("BUD", "BTS", "VIE"),  # Budapest–Bratislava–Viena
    ("FCO", "FLR", "VCE"),  # Roma–Florencia–Venecia
    ("MXP", "VCE", "FLR"),  # Milán–Venecia–Florencia
    ("LIS", "OPO"),  # Lisboa–Oporto
    ("AMS", "BRU", "PAR"),  # Ámsterdam–Bruselas–París
    ("PAR", "BRU", "AMS"),
    ("CPH", "BER", "PRG"),  # Copenhague–Berlín–Praga
    ("ZAG", "LJU", "VCE"),  # Zagreb–Liubliana–Venecia
    ("BCN", "MRS", "NCE"),  # Barcelona–Marsella–Niza
    ("MAD", "LIS", "OPO"),  # Madrid–Lisboa–Oporto
    ("BUD", "BEG", "SOF"),  # Budapest–Belgrado–Sofía
    ("WAW", "KRK"),  # Varsovia–Cracovia
    ("ATH", "SKG"),  # Atenas–Salónica
)


def corridor_label(corridor: tuple[str, ...], *, lang: str = "en") -> str:
    return "–".join(format_airport(code, lang=lang).split(" (")[0] for code in corridor)


def suggest_return(destination: str, *, limit: int = 3, lang: str = "en") -> list[tuple[str, str]]:
    """Airports worth returning from after landing at ``destination``.

    Returns ``[(airport, "Viena · Praga–Viena–Budapest"), …]`` with the cities that
    come *after* the destination first, which is the natural direction of travel.
    """
    code = destination.upper()
    suggestions: list[tuple[str, str]] = []
    for corridor in CORRIDORS:
        if code not in corridor:
            continue
        index = corridor.index(code)
        after = corridor[index + 1 :]
        others = after or corridor[:index][::-1]
        for candidate in others:
            if candidate != code and all(candidate != existing for existing, _ in suggestions):
                city = format_airport(candidate, lang=lang).split(" (")[0]
                suggestions.append((candidate, f"{city} · {corridor_label(corridor, lang=lang)}"))
    return suggestions[:limit]
