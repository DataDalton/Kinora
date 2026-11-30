"""
Language vocabulary shared by release name parsing, subtitle files, measured audio
tracks and the mesh. Codes are ISO 639-1 where the language has one, built from the
ISO 639 tables so every language a profile can pick is also one Kinora can read.
"""

import os
import re
from functools import lru_cache
from typing import Dict, Optional

import iso639

# Marker for a release that carries more than one audio language.
MULTI_LANGUAGE = "multi"

# Tags that name no language.
NO_LANGUAGE = frozenset({"und", "mul", "zxx", "mis", "qaa"})

# Scene and P2P tokens for audio languages, beside the full English names added below.
SCENE_LANGUAGE_TOKENS = {
    "ENG": "en",
    "SPA": "es",
    "ESP": "es",
    "CASTELLANO": "es",
    "LATINO": "es",
    "TRUEFRENCH": "fr",
    "FRE": "fr",
    "FRA": "fr",
    "VFF": "fr",
    "VFQ": "fr",
    "VF": "fr",
    "VF2": "fr",
    "GER": "de",
    "DEU": "de",
    "ITA": "it",
    "JPN": "ja",
    "JAP": "ja",
    "KOR": "ko",
    "CHI": "zh",
    "CHS": "zh",
    "CHT": "zh",
    "MANDARIN": "zh",
    "CANTONESE": "zh",
    "POR": "pt",
    "RUS": "ru",
    "HIN": "hi",
    "ARA": "ar",
    "DUT": "nl",
    "NLD": "nl",
    "FLEMISH": "nl",
    "POL": "pl",
    "TUR": "tr",
    "GREEK": "el",
    "THAI": "th",
    "URDU": "ur",
    "PERSIAN": "fa",
    "FARSI": "fa",
}

# Two-letter codes accepted inside brackets anywhere in a release name, as in [FR]. Kept
# to widely used languages, since codes such as TS or CH also appear as other bracket tags.
BRACKET_CODES = frozenset(
    {"en", "es", "fr", "de", "it", "ja", "ko", "zh", "pt", "ru", "hi", "ar", "nl", "pl", "tr", "sv", "no"}
    | {"da", "fi", "cs", "hu", "el", "he", "uk", "th", "vi", "id", "ta", "te", "ro", "bg", "hr", "sr", "fa"}
)

# Display names where the ISO name carries a qualifier, such as Modern Greek (1453-).
_NAME_OVERRIDES = {"el": "Greek", "fa": "Persian", "ne": "Nepali", "ms": "Malay"}

# Language names that are also ordinary words in release tags, left out of name matching.
_AMBIGUOUS_NAMES = frozenset({"LATIN", "TONGA", "AVAR", "LAO"})

# Subtitle file name flags. HI marks hearing impaired subtitles and also is the code for
# Hindi, so a flag only counts as a language when the name carries no other language.
_SUBTITLE_FLAGS = frozenset({"forced", "sdh", "hi", "cc", "default", "full", "signs", "songs"})

_namePart = re.compile(r"^[A-Za-z]+$")


@lru_cache(maxsize=1)
def _tables() -> tuple:
    names: Dict[str, str] = {}
    alpha3: Dict[str, str] = {}
    for language in iso639.ALL_LANGUAGES:
        if not language.part1:
            continue
        name = _NAME_OVERRIDES.get(language.part1) or re.split(r"[;(,]", language.name)[0].strip()
        names[language.part1] = name
        for code in (language.part2b, language.part2t, language.part3):
            if code:
                alpha3[code] = language.part1
    return names, alpha3


def languageNames() -> Dict[str, str]:
    """Every ISO 639-1 code mapped to its English name."""
    return dict(_tables()[0])


@lru_cache(maxsize=1)
def releaseTokens() -> Dict[str, str]:
    """
    Upper case release name tokens mapped to language codes. Holds the scene tokens and
    every single word English language name, such as ROMANIAN or SWEDISH.
    """
    tokens: Dict[str, str] = {}
    for code, name in _tables()[0].items():
        upper = name.upper()
        if _namePart.match(name) and len(name) >= 5 and upper not in _AMBIGUOUS_NAMES:
            tokens[upper] = code
    tokens.update(SCENE_LANGUAGE_TOKENS)
    return tokens


def languageName(code: Optional[str]) -> str:
    """English name for a code, or the code in upper case when it is unknown."""
    if not code:
        return ""
    return _tables()[0].get(code) or code.upper()


def normalizeLanguage(value) -> Optional[str]:
    """
    A language tag as an ISO 639-1 code where one exists, its three-letter code when the
    language has no two-letter one, or None for tags that name no language.
    """
    code = str(value or "").strip().lower()
    if not code or code in NO_LANGUAGE or not code.isalpha() or len(code) not in (2, 3):
        return None
    names, alpha3 = _tables()
    if len(code) == 2:
        return code if code in names else None
    return alpha3.get(code, code)


@lru_cache(maxsize=1)
def _fileWords() -> Dict[str, str]:
    words = {name.lower(): code for name, code in releaseTokens().items() if len(name) >= 5}
    return words


def languageFromFileName(path: str) -> Optional[str]:
    """
    The language a subtitle file name carries, such as en in Movie.en.srt, English in
    Movie.English.forced.srt or por in Movie.por.sdh.srt. The parts after the video name
    are read from the end, so flags such as forced or sdh are skipped.
    """
    stem = os.path.splitext(os.path.basename(path or ""))[0]
    parts = [p.lower() for p in stem.replace("_", ".").split(".")[1:]]
    plain = [p for p in parts if p not in _SUBTITLE_FLAGS]
    return _languageIn(plain) or _languageIn(parts)


def _languageIn(parts) -> Optional[str]:
    words = _fileWords()
    names, alpha3 = _tables()
    for part in reversed(parts):
        if part in words:
            return words[part]
        if len(part) == 2 and part in names:
            return part
        if len(part) == 3 and part in alpha3:
            return alpha3[part]
    return None
