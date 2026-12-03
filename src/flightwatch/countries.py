"""Countries as search scopes, and the airports that belong to each.

`to = "IT"` means "anywhere in Italy". Providers still get an airport list (or an
"anywhere" search), so this module only maps codes both ways.
"""

from __future__ import annotations

import unicodedata

# code: (Spanish name, English name, main airports, aliases)
COUNTRIES: dict[str, tuple[str, str, tuple[str, ...], tuple[str, ...]]] = {
    "ES": (
        "España",
        "Spain",
        ("MAD", "BCN", "AGP", "PMI", "ALC", "IBZ", "SVQ", "VLC", "BIO", "TFS", "LPA", "ACE"),
        ("espana", "spain"),
    ),
    "PT": ("Portugal", "Portugal", ("LIS", "OPO", "FAO", "FNC"), ()),
    "FR": (
        "Francia",
        "France",
        ("CDG", "ORY", "NCE", "LYS", "MRS", "BOD", "TLS", "NTE"),
        ("paris", "francia"),
    ),
    "IT": (
        "Italia",
        "Italy",
        ("FCO", "CIA", "MXP", "LIN", "BGY", "VCE", "BLQ", "FLR", "PSA", "NAP", "PMO", "CTA"),
        ("italia",),
    ),
    "DE": (
        "Alemania",
        "Germany",
        ("FRA", "MUC", "BER", "HAM", "DUS", "CGN", "STR"),
        ("alemania", "germany"),
    ),
    "GB": (
        "Reino Unido",
        "United Kingdom",
        ("LHR", "LGW", "STN", "LTN", "MAN", "EDI", "BRS", "BHX"),
        ("reino unido", "inglaterra", "england", "uk"),
    ),
    "IE": ("Irlanda", "Ireland", ("DUB", "ORK", "SNN"), ("irlanda",)),
    "NL": (
        "Países Bajos",
        "Netherlands",
        ("AMS", "EIN"),
        ("paises bajos", "holanda", "holland"),
    ),
    "BE": ("Bélgica", "Belgium", ("BRU", "CRL"), ("belgica",)),
    "CH": ("Suiza", "Switzerland", ("ZRH", "GVA", "BSL"), ("suiza",)),
    "AT": ("Austria", "Austria", ("VIE", "SZG"), ("austria",)),
    "CZ": (
        "Chequia",
        "Czechia",
        ("PRG",),
        ("chequia", "republica checa", "czech republic"),
    ),
    "SK": ("Eslovaquia", "Slovakia", ("BTS",), ("eslovaquia",)),
    "HU": ("Hungría", "Hungary", ("BUD",), ("hungria",)),
    "PL": ("Polonia", "Poland", ("WAW", "KRK", "GDN", "WRO"), ("polonia",)),
    "GR": ("Grecia", "Greece", ("ATH", "SKG", "HER", "RHO", "JMK", "JTR"), ("grecia",)),
    "TR": ("Turquía", "Turkey", ("IST", "SAW", "AYT", "ADB", "ESB"), ("turquia",)),
    "MA": ("Marruecos", "Morocco", ("CMN", "RAK", "AGA", "TNG", "NDR"), ("marruecos", "morocco")),
    "DK": ("Dinamarca", "Denmark", ("CPH",), ("dinamarca",)),
    "SE": ("Suecia", "Sweden", ("ARN", "GOT"), ("suecia",)),
    "NO": ("Noruega", "Norway", ("OSL", "BGO", "TRD"), ("noruega",)),
    "FI": ("Finlandia", "Finland", ("HEL",), ("finlandia",)),
    "HR": ("Croacia", "Croatia", ("ZAG", "SPU", "DBV"), ("croacia",)),
    "SI": ("Eslovenia", "Slovenia", ("LJU",), ("eslovenia",)),
    "RO": ("Rumanía", "Romania", ("OTP", "CLJ"), ("rumania",)),
    "BG": ("Bulgaria", "Bulgaria", ("SOF", "VAR"), ("bulgaria",)),
    "RS": ("Serbia", "Serbia", ("BEG",), ("serbia",)),
    "US": (
        "Estados Unidos",
        "United States",
        ("JFK", "EWR", "BOS", "MIA", "ORD", "LAX", "SFO"),
        ("estados unidos", "eeuu", "usa"),
    ),
    "MX": ("México", "Mexico", ("MEX", "CUN"), ("mexico",)),
    "AR": ("Argentina", "Argentina", ("EZE",), ("argentina",)),
}

MAX_COUNTRY_ORIGINS = 6


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).strip().lower()


def _is_es(lang: str) -> bool:
    return (lang or "").strip().lower().startswith("es")


AIRPORT_COUNTRY: dict[str, str] = {
    airport: code for code, (_, _, airports, _) in COUNTRIES.items() for airport in airports
}

_NAME_INDEX: dict[str, str] = {}
for code, (es_name, en_name, _airports, aliases) in COUNTRIES.items():
    _NAME_INDEX[_fold(es_name)] = code
    _NAME_INDEX[_fold(en_name)] = code
    for alias in aliases:
        _NAME_INDEX[_fold(alias)] = code
    _NAME_INDEX[code.lower()] = code


def country_code(text: str) -> str | None:
    """Resolve ``IT``, ``italia``, ``Italy`` → ``IT``."""
    return _NAME_INDEX.get(_fold(text))


def search_countries(text: str, *, limit: int = 2, lang: str = "en") -> list[tuple[str, str]]:
    query = _fold(text)
    if len(query) < 2:
        return []
    hits = [
        code
        for code, (es_name, en_name, _airports, aliases) in COUNTRIES.items()
        if _fold(es_name).startswith(query)
        or _fold(en_name).startswith(query)
        or any(_fold(alias).startswith(query) for alias in aliases)
    ]
    noun = "país" if _is_es(lang) else "country"
    return [(code, f"{country_name(code, lang=lang)} · {noun}") for code in hits[:limit]]


def country_name(code: str, *, lang: str = "en") -> str:
    """Localized country name (English by default, Spanish for ``es*``)."""
    entry = COUNTRIES.get(code.upper())
    if entry is None:
        return code.upper()
    return entry[0] if _is_es(lang) else entry[1]


def airports_of(code: str, *, limit: int | None = None) -> tuple[str, ...]:
    entry = COUNTRIES.get(code.upper())
    if entry is None:
        return ()
    airports = entry[2]
    return airports[:limit] if limit else airports


def country_of(airport: str) -> str | None:
    return AIRPORT_COUNTRY.get(airport.upper())


def known_countries() -> int:
    return len(COUNTRIES)
