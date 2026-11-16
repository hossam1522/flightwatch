"""Airport lookup so people can type "Málaga" instead of "AGP".

A curated table beats an API call here: it is instant, works offline, never
rate-limits, and covers the airports a Spanish-speaking traveller actually types.
Unknown input still falls back to accepting a raw IATA code.
"""

from __future__ import annotations

import difflib
import unicodedata

# code: (city, airport)
_AIRPORTS: dict[str, tuple[str, str]] = {
    # España
    "MAD": ("Madrid", "Barajas"),
    "BCN": ("Barcelona", "El Prat"),
    "AGP": ("Málaga", "Costa del Sol"),
    "PMI": ("Palma de Mallorca", "Son Sant Joan"),
    "ALC": ("Alicante", "El Altet"),
    "IBZ": ("Ibiza", ""),
    "SVQ": ("Sevilla", "San Pablo"),
    "VLC": ("Valencia", ""),
    "BIO": ("Bilbao", ""),
    "GRO": ("Girona", "Costa Brava"),
    "REU": ("Reus", ""),
    "TFS": ("Tenerife", "Sur"),
    "TFN": ("Tenerife", "Norte"),
    "LPA": ("Gran Canaria", ""),
    "ACE": ("Lanzarote", ""),
    "FUE": ("Fuerteventura", ""),
    "SPC": ("La Palma", ""),
    "VDE": ("El Hierro", ""),
    "GMZ": ("La Gomera", ""),
    "SCQ": ("Santiago de Compostela", ""),
    "OVD": ("Asturias", ""),
    "SDR": ("Santander", ""),
    "VGO": ("Vigo", ""),
    "LCG": ("A Coruña", ""),
    "EAS": ("San Sebastián", ""),
    "PNA": ("Pamplona", ""),
    "VIT": ("Vitoria", ""),
    "ZAZ": ("Zaragoza", ""),
    "RMU": ("Murcia", "Corvera"),
    "LEI": ("Almería", ""),
    "XRY": ("Jerez", ""),
    "GRX": ("Granada", "Federico García Lorca"),
    "MLN": ("Melilla", ""),
    "VLL": ("Valladolid", ""),
    "BJZ": ("Badajoz", ""),
    "RJL": ("Logroño", ""),
    # Portugal
    "LIS": ("Lisboa", ""),
    "OPO": ("Oporto", ""),
    "FAO": ("Faro", ""),
    "FNC": ("Madeira", "Funchal"),
    "PDL": ("Azores", "Ponta Delgada"),
    # Francia
    "CDG": ("París", "Charles de Gaulle"),
    "ORY": ("París", "Orly"),
    "BVA": ("París", "Beauvais"),
    "NCE": ("Niza", ""),
    "LYS": ("Lyon", ""),
    "MRS": ("Marsella", ""),
    "BOD": ("Burdeos", ""),
    "TLS": ("Toulouse", ""),
    "NTE": ("Nantes", ""),
    "LIL": ("Lille", ""),
    "SXB": ("Estrasburgo", ""),
    "MPL": ("Montpellier", ""),
    "BIQ": ("Biarritz", ""),
    "AJA": ("Ajaccio", "Córcega"),
    "BIA": ("Bastia", "Córcega"),
    "FSC": ("Figari", "Córcega"),
    # Italia
    "FCO": ("Roma", "Fiumicino"),
    "CIA": ("Roma", "Ciampino"),
    "MXP": ("Milán", "Malpensa"),
    "LIN": ("Milán", "Linate"),
    "BGY": ("Milán", "Bérgamo"),
    "VCE": ("Venecia", "Marco Polo"),
    "TSF": ("Venecia", "Treviso"),
    "BLQ": ("Bolonia", ""),
    "FLR": ("Florencia", ""),
    "PSA": ("Pisa", ""),
    "NAP": ("Nápoles", ""),
    "BRI": ("Bari", ""),
    "PMO": ("Palermo", ""),
    "CTA": ("Catania", ""),
    "TRN": ("Turín", ""),
    "GOA": ("Génova", ""),
    "VRN": ("Verona", ""),
    "CAG": ("Cagliari", "Cerdeña"),
    "OLB": ("Olbia", "Cerdeña"),
    "AHO": ("Alghero", "Cerdeña"),
    "SUF": ("Lamezia Terme", ""),
    # Reino Unido e Irlanda
    "LHR": ("Londres", "Heathrow"),
    "LGW": ("Londres", "Gatwick"),
    "STN": ("Londres", "Stansted"),
    "LTN": ("Londres", "Luton"),
    "LCY": ("Londres", "City"),
    "SEN": ("Londres", "Southend"),
    "MAN": ("Mánchester", ""),
    "BHX": ("Birmingham", ""),
    "BRS": ("Bristol", ""),
    "EDI": ("Edimburgo", ""),
    "GLA": ("Glasgow", ""),
    "NCL": ("Newcastle", ""),
    "LPL": ("Liverpool", ""),
    "EMA": ("East Midlands", ""),
    "BFS": ("Belfast", ""),
    "DUB": ("Dublín", ""),
    "ORK": ("Cork", ""),
    "SNN": ("Shannon", ""),
    # Alemania, Austria, Suiza
    "FRA": ("Fráncfort", ""),
    "MUC": ("Múnich", ""),
    "BER": ("Berlín", "Brandeburgo"),
    "HAM": ("Hamburgo", ""),
    "DUS": ("Düsseldorf", ""),
    "CGN": ("Colonia", ""),
    "STR": ("Stuttgart", ""),
    "NUE": ("Núremberg", ""),
    "HAJ": ("Hannover", ""),
    "LEJ": ("Leipzig", ""),
    "VIE": ("Viena", ""),
    "SZG": ("Salzburgo", ""),
    "ZRH": ("Zúrich", ""),
    "GVA": ("Ginebra", ""),
    "BSL": ("Basilea", ""),
    # Benelux y nórdicos
    "AMS": ("Ámsterdam", ""),
    "EIN": ("Eindhoven", ""),
    "BRU": ("Bruselas", ""),
    "CRL": ("Charleroi", ""),
    "LUX": ("Luxemburgo", ""),
    "CPH": ("Copenhague", ""),
    "ARN": ("Estocolmo", "Arlanda"),
    "GOT": ("Gotemburgo", ""),
    "OSL": ("Oslo", ""),
    "BGO": ("Bergen", ""),
    "TRD": ("Trondheim", ""),
    "HEL": ("Helsinki", ""),
    "KEF": ("Reikiavik", ""),
    "TLL": ("Tallin", ""),
    "RIX": ("Riga", ""),
    "VNO": ("Vilna", ""),
    # Europa del Este y Balcanes
    "WAW": ("Varsovia", ""),
    "KRK": ("Cracovia", ""),
    "GDN": ("Gdansk", ""),
    "WRO": ("Breslavia", ""),
    "POZ": ("Poznan", ""),
    "PRG": ("Praga", ""),
    "BUD": ("Budapest", ""),
    "BTS": ("Bratislava", ""),
    "OTP": ("Bucarest", ""),
    "CLJ": ("Cluj-Napoca", ""),
    "SOF": ("Sofía", ""),
    "VAR": ("Varna", ""),
    "BEG": ("Belgrado", ""),
    "ZAG": ("Zagreb", ""),
    "SPU": ("Split", ""),
    "DBV": ("Dubrovnik", ""),
    "LJU": ("Liubliana", ""),
    "SJJ": ("Sarajevo", ""),
    "SKP": ("Skopie", ""),
    "TIA": ("Tirana", ""),
    "KIV": ("Chisinau", ""),
    # Grecia, Turquía, Chipre
    "ATH": ("Atenas", ""),
    "SKG": ("Salónica", ""),
    "HER": ("Heraclión", "Creta"),
    "RHO": ("Rodas", ""),
    "KGS": ("Kos", ""),
    "JMK": ("Mykonos", ""),
    "JTR": ("Santorini", ""),
    "IST": ("Estambul", ""),
    "SAW": ("Estambul", "Sabiha"),
    "AYT": ("Antalya", ""),
    "ADB": ("Esmirna", ""),
    "BJV": ("Bodrum", ""),
    "ESB": ("Ankara", ""),
    "LCA": ("Lárnaca", "Chipre"),
    "PFO": ("Pafos", "Chipre"),
    # Norte de África y Oriente Medio
    "CMN": ("Casablanca", ""),
    "RAK": ("Marrakech", ""),
    "AGA": ("Agadir", ""),
    "TNG": ("Tánger", ""),
    "NDR": ("Nador", ""),
    "OUD": ("Oujda", ""),
    "FEZ": ("Fez", ""),
    "RBA": ("Rabat", ""),
    "TUN": ("Túnez", ""),
    "ALG": ("Argel", ""),
    "ORN": ("Orán", ""),
    "CAI": ("El Cairo", ""),
    "HRG": ("Hurgada", ""),
    "SSH": ("Sharm el-Sheij", ""),
    "LXR": ("Luxor", ""),
    "TLV": ("Tel Aviv", ""),
    "AMM": ("Amán", ""),
    "BEY": ("Beirut", ""),
    "DXB": ("Dubái", ""),
    "AUH": ("Abu Dabi", ""),
    "DOH": ("Doha", ""),
    "RUH": ("Riad", ""),
    "JED": ("Yeda", ""),
    "MCT": ("Mascate", ""),
    "MRU": ("Mauricio", ""),
    "SEZ": ("Seychelles", ""),
    "CPT": ("Ciudad del Cabo", ""),
    "JNB": ("Johannesburgo", ""),
    "NBO": ("Nairobi", ""),
    "ADD": ("Adís Abeba", ""),
    "DKR": ("Dakar", ""),
    "ABJ": ("Abiyán", ""),
    "LOS": ("Lagos", ""),
    "ACC": ("Acra", ""),
    # América
    "JFK": ("Nueva York", "JFK"),
    "EWR": ("Nueva York", "Newark"),
    "BOS": ("Boston", ""),
    "MIA": ("Miami", ""),
    "ORD": ("Chicago", ""),
    "LAX": ("Los Ángeles", ""),
    "SFO": ("San Francisco", ""),
    "IAD": ("Washington", "Dulles"),
    "ATL": ("Atlanta", ""),
    "YYZ": ("Toronto", ""),
    "YUL": ("Montreal", ""),
    "MEX": ("Ciudad de México", ""),
    "CUN": ("Cancún", ""),
    "BOG": ("Bogotá", ""),
    "LIM": ("Lima", ""),
    "EZE": ("Buenos Aires", "Ezeiza"),
    "SCL": ("Santiago de Chile", ""),
    "GRU": ("São Paulo", ""),
    "GIG": ("Río de Janeiro", ""),
    "MVD": ("Montevideo", ""),
    "UIO": ("Quito", ""),
    "CCS": ("Caracas", ""),
    "HAV": ("La Habana", ""),
    "SDQ": ("Santo Domingo", ""),
    "PUJ": ("Punta Cana", ""),
    "SJU": ("San Juan", "Puerto Rico"),
    "PTY": ("Panamá", ""),
    # Asia y Oceanía
    "NRT": ("Tokio", "Narita"),
    "HND": ("Tokio", "Haneda"),
    "KIX": ("Osaka", ""),
    "ICN": ("Seúl", ""),
    "PEK": ("Pekín", ""),
    "PVG": ("Shanghái", ""),
    "HKG": ("Hong Kong", ""),
    "TPE": ("Taipéi", ""),
    "BKK": ("Bangkok", ""),
    "HKT": ("Phuket", ""),
    "SIN": ("Singapur", ""),
    "KUL": ("Kuala Lumpur", ""),
    "CGK": ("Yakarta", ""),
    "DPS": ("Bali", "Denpasar"),
    "MNL": ("Manila", ""),
    "HAN": ("Hanói", ""),
    "SGN": ("Ho Chi Minh", ""),
    "DEL": ("Delhi", ""),
    "BOM": ("Bombay", ""),
    "CMB": ("Colombo", ""),
    "MLE": ("Maldivas", "Malé"),
    "SYD": ("Sídney", ""),
    "MEL": ("Melbourne", ""),
    "AKL": ("Auckland", ""),
}

# Extra words people use that are not the city name.
_ALIASES = {
    "malaga": "AGP",
    "sevilla": "SVQ",
    "seville": "SVQ",
    "london": "LHR",
    "londres": "LHR",
    "roma": "FCO",
    "rome": "FCO",
    "milan": "MXP",
    "milano": "MXP",
    "lisboa": "LIS",
    "lisbon": "LIS",
    "oporto": "OPO",
    "porto": "OPO",
    "paris": "CDG",
    "nueva york": "JFK",
    "new york": "JFK",
    "tenerife sur": "TFS",
    "tenerife norte": "TFN",
    "gran canaria": "LPA",
    "las palmas": "LPA",
    "palma": "PMI",
    "mallorca": "PMI",
    "canarias": "LPA",
    "copenhague": "CPH",
    "atenas": "ATH",
    "atenas grecia": "ATH",
    "estambul": "IST",
    "jaen": "GRX",
    "granada": "GRX",
}


def _fold(text: str) -> str:
    """Lowercase and strip accents so 'Málaga' == 'malaga'."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).strip().lower()


_INDEX: dict[str, str] = {}


def _build_index() -> None:
    # First entry wins for a bare city name, so the table's order decides which
    # airport "Roma" or "Londres" means (FCO, LHR) instead of the last one added.
    for code, (city, airport) in _AIRPORTS.items():
        _INDEX.setdefault(code.lower(), code)
        _INDEX.setdefault(_fold(city), code)
        if airport:
            _INDEX.setdefault(f"{_fold(city)} {_fold(airport)}", code)
            _INDEX.setdefault(_fold(airport), code)
    for alias, code in _ALIASES.items():
        _INDEX[_fold(alias)] = code


_build_index()


def resolve_airport(text: str, *, prefix: bool = True, raw: bool = True) -> tuple[str, str] | None:
    """Return ``(IATA, "City (Airport)")`` for a code, city or airport name.

    With ``prefix=False`` only an exact city, airport or code matches, which is what
    the chat wants: guessing "lond" → LHR hides Luton and Gatwick.
    """
    query = _fold(text)
    if not query:
        return None
    code = _INDEX.get(query)
    # Prefix match: "malag" → Málaga; "lond" is ambiguous and gets London.
    if code is None and prefix and len(query) >= 3:
        for key, candidate in _INDEX.items():
            if key.startswith(query):
                code = candidate
                break
    if code is None and raw:
        upper = text.strip().upper()
        if len(upper) == 3 and upper.isalpha():
            return upper, upper
    return None if code is None else (code, format_airport(code))
    return code, format_airport(code)


def _alias_hits(query: str) -> list[str]:
    hits: list[str] = []
    for alias, code in _ALIASES.items():
        key = _fold(alias)
        if (key.startswith(query) or query in key) and code not in hits:
            hits.append(code)
    return hits


def _fuzzy_cities(query: str, *, limit: int) -> list[str]:
    """Typo tolerance that survives transpositions ("Magala" → Málaga).

    Plain edit distance ranks "manila" and "malaga" the same for "magala", so the
    score also compares the letters sorted: a swapped pair still matches. Results
    more than 0.08 below the best are noise, and a city name maps to every airport
    that serves it (all six Londons).
    """
    best: dict[str, float] = {}
    for city, _airport in _AIRPORTS.values():
        city_key = _fold(city)
        direct = difflib.SequenceMatcher(None, query, city_key).ratio()
        anagram = difflib.SequenceMatcher(None, sorted(query), sorted(city_key)).ratio()
        score = max(direct, anagram * 0.95)
        if score > best.get(city_key, 0.0):
            best[city_key] = score
    if len(query) < 4:
        return []
    ranked = sorted(best.items(), key=lambda item: item[1], reverse=True)
    if not ranked or ranked[0][1] < 0.78:
        return []
    floor = ranked[0][1] - 0.08
    names = [name for name, score in ranked[:limit] if score >= floor]
    return [
        code
        for name in names
        for code, (city, _airport) in _AIRPORTS.items()
        if _fold(city) == name
    ]


def search_airports(text: str, *, limit: int = 8) -> list[tuple[str, str]]:
    """Ranked matches for a partial query: exact city first, then prefixes, then substrings."""
    return [(code, label) for code, label, _kind in rank_airports(text, limit=limit)]


def alias_is_guess(text: str, code: str) -> bool:
    """Is this match an alias that names a different place? "Jaén" → Granada, yes.

    "Roma" → Roma is just a synonym; "Jaén" → Granada-Jaén is a leap worth a button.
    """
    key = _fold(text)
    codes = {candidate for alias, candidate in _ALIASES.items() if _fold(alias) == key}
    if code.upper() not in codes:
        return False
    city = _fold(_AIRPORTS.get(code.upper(), ("", ""))[0])
    return not (city.startswith(key) or key in city)


def rank_airports(text: str, *, limit: int = 8) -> list[tuple[str, str, str]]:
    """Same as :func:`search_airports` but tags each hit as exact/prefix/alias/fuzzy.

    The chat wants the distinction: a prefix hit ("Mal" → Málaga) deserves to be
    offered alone, while a fuzzy hit ("Magala") is a guess and must not compete
    with real matches.
    """
    query = _fold(text)
    if len(query) < 2:
        return []
    exact: list[str] = []
    prefix: list[str] = []
    substring: list[str] = []
    for code, (city, airport) in _AIRPORTS.items():
        city_key = _fold(city)
        airport_key = _fold(airport) if airport else ""
        code_key = code.lower()
        if query in {city_key, code_key, airport_key}:
            exact.append(code)
        elif city_key.startswith(query) or code_key.startswith(query):
            prefix.append(code)
        elif query in city_key or (airport_key and query in airport_key):
            substring.append(code)
    ranked = [(code, "exact") for code in exact]
    ranked += [(code, "prefix") for code in prefix]
    ranked += [(code, "prefix") for code in substring]
    if not ranked:
        ranked = [(code, "alias") for code in _alias_hits(query)]
        ranked += [(code, "fuzzy") for code in _fuzzy_cities(query, limit=3)]
    seen: list[str] = []
    out: list[tuple[str, str, str]] = []
    for code, kind in ranked:
        if code not in seen:
            seen.append(code)
            out.append((code, f"{format_airport(code)} · {code}", kind))
    return out[:limit]


def format_airport(code: str) -> str:
    entry = _AIRPORTS.get(code.upper())
    if entry is None:
        return code.upper()
    city, airport = entry
    return f"{city} ({airport})" if airport else city


def known_airports() -> int:
    return len(_AIRPORTS)
