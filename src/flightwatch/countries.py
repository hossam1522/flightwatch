"""Countries as search scopes, and the airports that belong to each.

`to = "IT"` means "anywhere in Italy". Providers still get an airport list (or an
"anywhere" search), so this module only maps codes both ways.
"""

from __future__ import annotations

import unicodedata

# code: (Spanish name, main airports, aliases)
COUNTRIES: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "ES": (
        "España",
        ("MAD", "BCN", "AGP", "PMI", "ALC", "IBZ", "SVQ", "VLC", "BIO", "TFS", "LPA", "ACE"),
        ("espana", "spain"),
    ),
    "PT": ("Portugal", ("LIS", "OPO", "FAO", "FNC"), ()),
    "FR": (
        "Francia",
        ("CDG", "ORY", "NCE", "LYS", "MRS", "BOD", "TLS", "NTE"),
        ("paris", "francia"),
    ),
    "IT": (
        "Italia",
        ("FCO", "CIA", "MXP", "LIN", "BGY", "VCE", "BLQ", "FLR", "PSA", "NAP", "PMO", "CTA"),
        ("italia",),
    ),
    "DE": ("Alemania", ("FRA", "MUC", "BER", "HAM", "DUS", "CGN", "STR"), ("alemania", "germany")),
    "GB": (
        "Reino Unido",
        ("LHR", "LGW", "STN", "LTN", "MAN", "EDI", "BRS", "BHX"),
        ("reino unido", "inglaterra", "uk"),
    ),
    "IE": ("Irlanda", ("DUB", "ORK", "SNN"), ("irlanda",)),
    "NL": ("Países Bajos", ("AMS", "EIN"), ("paises bajos", "holanda")),
    "BE": ("Bélgica", ("BRU", "CRL"), ("belgica",)),
    "CH": ("Suiza", ("ZRH", "GVA", "BSL"), ("suiza",)),
    "AT": ("Austria", ("VIE", "SZG"), ("austria",)),
    "CZ": ("Chequia", ("PRG",), ("chequia", "republica checa")),
    "SK": ("Eslovaquia", ("BTS",), ("eslovaquia",)),
    "HU": ("Hungría", ("BUD",), ("hungria",)),
    "PL": ("Polonia", ("WAW", "KRK", "GDN", "WRO"), ("polonia",)),
    "GR": ("Grecia", ("ATH", "SKG", "HER", "RHO", "JMK", "JTR"), ("grecia",)),
    "TR": ("Turquía", ("IST", "SAW", "AYT", "ADB", "ESB"), ("turquia",)),
    "MA": ("Marruecos", ("CMN", "RAK", "AGA", "TNG", "NDR"), ("marruecos", "morocco")),
    "DK": ("Dinamarca", ("CPH",), ("dinamarca",)),
    "SE": ("Suecia", ("ARN", "GOT"), ("suecia",)),
    "NO": ("Noruega", ("OSL", "BGO", "TRD"), ("noruega",)),
    "FI": ("Finlandia", ("HEL",), ("finlandia",)),
    "HR": ("Croacia", ("ZAG", "SPU", "DBV"), ("croacia",)),
    "SI": ("Eslovenia", ("LJU",), ("eslovenia",)),
    "RO": ("Rumanía", ("OTP", "CLJ"), ("rumania",)),
    "BG": ("Bulgaria", ("SOF", "VAR"), ("bulgaria",)),
    "RS": ("Serbia", ("BEG",), ("serbia",)),
    "US": (
        "Estados Unidos",
        ("JFK", "EWR", "BOS", "MIA", "ORD", "LAX", "SFO"),
        ("estados unidos", "eeuu", "usa"),
    ),
    "MX": ("México", ("MEX", "CUN"), ("mexico",)),
    "AR": ("Argentina", ("EZE",), ("argentina",)),
}

MAX_COUNTRY_ORIGINS = 6


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).strip().lower()


AIRPORT_COUNTRY: dict[str, str] = {
    airport: code for code, (_, airports, _) in COUNTRIES.items() for airport in airports
}

_NAME_INDEX: dict[str, str] = {}
for code, (name, _airports, aliases) in COUNTRIES.items():
    _NAME_INDEX[_fold(name)] = code
    for alias in aliases:
        _NAME_INDEX[_fold(alias)] = code
    _NAME_INDEX[code.lower()] = code


def country_code(text: str) -> str | None:
    """Resolve ``IT``, ``italia``, ``Italia`` → ``IT``."""
    return _NAME_INDEX.get(_fold(text))


def search_countries(text: str, *, limit: int = 2) -> list[tuple[str, str]]:
    query = _fold(text)
    if len(query) < 2:
        return []
    hits = [
        code
        for code, (name, _airports, aliases) in COUNTRIES.items()
        if _fold(name).startswith(query) or any(_fold(alias).startswith(query) for alias in aliases)
    ]
    return [(code, f"{country_name(code)} · país") for code in hits[:limit]]


def country_name(code: str) -> str:
    entry = COUNTRIES.get(code.upper())
    return entry[0] if entry else code.upper()


def airports_of(code: str, *, limit: int | None = None) -> tuple[str, ...]:
    entry = COUNTRIES.get(code.upper())
    if entry is None:
        return ()
    airports = entry[1]
    return airports[:limit] if limit else airports


def country_of(airport: str) -> str | None:
    return AIRPORT_COUNTRY.get(airport.upper())


def known_countries() -> int:
    return len(COUNTRIES)
