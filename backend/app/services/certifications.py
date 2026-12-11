"""
Age ratings by country, mapped to the youngest age each rating is meant for.

Movies, shows and anime store their ratings as an object of ISO 3166-1 country code to rating
string, as TMDB reports them, for example {"US": "PG-13", "GB": "12A"}. An adult AniList entry
is stored under the key "*" with the rating "18+", which applies in every country.
certificationRank turns one rating into an age, and itemAgeRating picks the age that applies
to an item for a viewer's country. Advisory ratings (PG and its equivalents) map to the age the
rating body names or, where it names none, to the age below which parental guidance is advised.
"""

import re
from typing import Dict, Optional

ANY_COUNTRY = "*"
FALLBACK_COUNTRY = "US"
# Highest age a bare number may express before it stops reading as an age.
MAX_RATING_AGE = 21

# Ratings are compared after normalizeRating, so keys are upper case without spaces.
RATING_AGES: Dict[str, Dict[str, int]] = {
    # MPAA film ratings and the TV Parental Guidelines.
    "US": {
        "G": 0,
        "PG": 10,
        "PG-13": 13,
        "R": 17,
        "NC-17": 18,
        "X": 18,
        "TV-Y": 0,
        "TV-Y7": 7,
        "TV-Y7-FV": 7,
        "TV-G": 0,
        "TV-PG": 10,
        "TV-14": 14,
        "TV-MA": 17,
    },
    # BBFC.
    "GB": {"U": 0, "UC": 0, "PG": 8, "12A": 12, "12": 12, "15": 15, "18": 18, "R18": 18},
    # FSK, written with or without the FSK prefix.
    "DE": {"0": 0, "6": 6, "12": 12, "16": 16, "18": 18},
    # CNC film ratings and the CSA television signs.
    "FR": {"U": 0, "TP": 0, "10": 10, "12": 12, "16": 16, "18": 18, "-10": 10, "-12": 12, "-16": 16, "-18": 18},
    # Canadian Home Video ratings, Quebec ratings and Canadian TV classifications.
    "CA": {
        "G": 0,
        "PG": 8,
        "14A": 14,
        "18A": 18,
        "R": 18,
        "A": 18,
        "C": 0,
        "C8": 8,
        "14+": 14,
        "18+": 18,
        "13+": 13,
        "16+": 16,
    },
    # Australian Classification Board, film and television.
    "AU": {
        "G": 0,
        "PG": 8,
        "M": 15,
        "MA15+": 15,
        "AV15+": 15,
        "R18+": 18,
        "X18+": 18,
        "RC": 18,
        "P": 0,
        "C": 0,
    },
    # Kijkwijzer.
    "NL": {"AL": 0, "6": 6, "9": 9, "12": 12, "14": 14, "16": 16, "18": 18},
    # New Zealand film labels and the free to air television ratings.
    "NZ": {
        "G": 0,
        "PG": 8,
        "M": 16,
        "R13": 13,
        "R15": 15,
        "R16": 16,
        "R18": 18,
        "RP13": 13,
        "RP16": 16,
        "RP18": 18,
        "R": 18,
        "PGR": 10,
        "AO": 16,
    },
    # Eirin.
    "JP": {"G": 0, "PG12": 12, "PG-12": 12, "R15+": 15, "R-15": 15, "R18+": 18, "R-18": 18},
    # IFCO film ratings and the RTE television ratings.
    "IE": {
        "G": 0,
        "PG": 8,
        "12A": 12,
        "12": 12,
        "15A": 15,
        "15": 15,
        "16": 16,
        "18": 18,
        "GA": 0,
        "CH": 0,
        "YA": 13,
        "PS": 15,
        "MA": 18,
    },
    # ICAA film ratings and the Spanish television ratings.
    "ES": {
        "APTA": 0,
        "A": 0,
        "AI": 0,
        "TP": 0,
        "7": 7,
        "7I": 7,
        "10": 10,
        "12": 12,
        "13": 13,
        "16": 16,
        "18": 18,
        "X": 18,
    },
    # Italian film ratings before and after the 2021 reform.
    "IT": {"T": 0, "6+": 6, "14+": 14, "18+": 18, "VM14": 14, "VM18": 18},
    # ClassInd.
    "BR": {"L": 0, "AL": 0, "LIVRE": 0, "10": 10, "12": 12, "14": 14, "16": 16, "18": 18},
    # Statens medieråd.
    "SE": {"BTL": 0, "7": 7, "11": 11, "15": 15},
    # Medietilsynet.
    "NO": {"A": 0, "6": 6, "9": 9, "12": 12, "15": 15, "18": 18},
    # Medierådet for Børn og Unge.
    "DK": {"A": 0, "7": 7, "11": 11, "15": 15},
    # KAVI, written with or without the hyphen.
    "FI": {"S": 0, "K-7": 7, "K-12": 12, "K-16": 16, "K-18": 18, "KK": 18},
}

# Prefixes some sources put before the rating itself, removed before the lookup.
RATING_PREFIXES: Dict[str, tuple] = {"DE": ("FSK",), "FI": ("K",)}
NUMERIC_RATING = re.compile(r"^(\d{1,2})\+?$")


def normalizeRating(rating: str) -> str:
    """A rating in upper case without whitespace, as RATING_AGES keys are written."""
    return re.sub(r"\s+", "", rating or "").upper()


def certificationRank(country: str, rating: str) -> Optional[int]:
    """
    The age one country's rating is meant for, or None for an unknown or unrated value. A bare
    age such as "12" or "16+" reads as that age in any country, including "*".
    """
    if not isinstance(rating, str) or not rating.strip():
        return None
    code = (country or "").strip().upper()
    value = normalizeRating(rating)
    table = RATING_AGES.get(code, {})
    if value in table:
        return table[value]
    for prefix in RATING_PREFIXES.get(code, ()):
        if value.startswith(prefix):
            stripped = value[len(prefix) :].lstrip("-")
            if stripped in table:
                return table[stripped]
            if prefix == "K" and f"K-{stripped}" in table:
                return table[f"K-{stripped}"]
    match = NUMERIC_RATING.match(value)
    if match and int(match.group(1)) <= MAX_RATING_AGE:
        return int(match.group(1))
    return None


def itemAgeRating(certifications: Optional[dict], country: str) -> Optional[int]:
    """
    The age an item is rated for a viewer in country. The country's own rating wins, then the
    US rating, then the lowest known age across every country. A rating stored under "*" applies
    everywhere and is a floor, so an adult entry stays adult whatever the countries say. None
    when no rating is known.
    """
    if not isinstance(certifications, dict) or not certifications:
        return None
    ranks: Dict[str, int] = {}
    for code, rating in certifications.items():
        rank = certificationRank(code, rating) if isinstance(code, str) else None
        if rank is not None:
            ranks[code.strip().upper()] = rank
    floor = ranks.pop(ANY_COUNTRY, None)
    code = (country or "").strip().upper()
    if code in ranks:
        age = ranks[code]
    elif FALLBACK_COUNTRY in ranks:
        age = ranks[FALLBACK_COUNTRY]
    elif ranks:
        age = min(ranks.values())
    else:
        age = None
    if floor is None:
        return age
    return floor if age is None else max(age, floor)
