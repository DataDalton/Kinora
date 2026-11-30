"""
Audio language detection for release names.

Language words are matched only in the tag area of a release name, which starts
after the media title ends. The title ends at the release year, a season or
episode marker, or the first quality marker, whichever comes first. This keeps
titles such as The Italian Job or The French Dispatch from being read as Italian
or French releases.
"""

import re
from typing import List, Optional, Tuple

from app.services.languages import BRACKET_CODES, MULTI_LANGUAGE, releaseTokens
from app.services.release_vocab import TITLE_END_TOKENS

# Language assumed when a release name carries no language tag. Scene and P2P
# naming leaves English and original-language releases untagged.
UNTAGGED_LANGUAGE = "en"

# Tokens that mark a release as carrying more than one audio language.
MULTI_TOKENS = {"MULTI", "DUAL"}

# Token that marks a dual language release when it directly follows a language token.
DUAL_LANGUAGE_TOKEN = "DL"

# Tokens that turn the language before them into a subtitle language, as in ENG SUBS.
SUBTITLE_TOKENS = {"SUB", "SUBS", "SUBBED", "SUBTITLE", "SUBTITLES", "SUBTITLED"}

_tokenPattern = re.compile(r"[A-Z0-9]+")
_resolutionToken = re.compile(r"^\d{3,4}[PI]$")
_yearToken = re.compile(r"^(19|20)\d{2}$")
_episodeToken = re.compile(r"^(S\d{1,2}(E\d{1,4})*|\d{1,2}X\d{2,3})$")
_bracketCode = re.compile(r"\[([A-Z]{2})\]")


def _isQualityToken(token: str) -> bool:
    return token in TITLE_END_TOKENS or bool(_resolutionToken.match(token))


def _titleEnd(title: str) -> Tuple[List[str], List[int], Optional[int]]:
    """
    Tokens of a release name, the character offset of each, and the index of the token
    that ends the media title, which is None when the name has no year, episode or
    quality marker.
    """
    matches = list(_tokenPattern.finditer((title or "").upper()))
    tokens = [m.group(0) for m in matches]
    offsets = [m.start() for m in matches]

    qualityIndex = next((i for i, t in enumerate(tokens) if _isQualityToken(t)), None)
    episodeIndex = next((i for i, t in enumerate(tokens) if _episodeToken.match(t)), None)

    # The release year is the last year before the quality part, so a title that
    # contains a year (Blade Runner 2049 2017) still ends at the release year.
    yearLimit = qualityIndex if qualityIndex is not None else len(tokens)
    yearIndex = None
    for i in range(yearLimit):
        if _yearToken.match(tokens[i]):
            yearIndex = i

    markers = [i for i in (yearIndex, episodeIndex, qualityIndex) if i is not None]
    return tokens, offsets, (min(markers) if markers else None)


def tagAreaTokens(title: str) -> List[str]:
    """
    Return the tokens of a release name that come after the media title.

    Returns an empty list when the name has no year, episode, or quality marker,
    since the title end cannot be located.
    """
    tokens, _offsets, end = _titleEnd(title)
    # The marker that ends the title is itself skipped. The first quality token can
    # never be a language, so starting after it loses nothing.
    return [] if end is None else tokens[end + 1 :]


def tagAreaText(title: str) -> str:
    """
    The upper case release name from the marker that ends the media title onward, with
    its punctuation kept, or the whole name when no marker is found. Quality words are
    read from here, so a title such as Mr Hollands Opus never names an audio codec.
    """
    upper = (title or "").upper()
    _tokens, offsets, end = _titleEnd(title)
    return upper if end is None else upper[offsets[end] :]


def detectLanguages(title: str) -> List[str]:
    """
    Return every audio language named in the tag area of a release name, in the
    order they appear. MULTI or DUAL adds the multi marker. Languages followed by
    a subtitle token are left out.
    """
    tokens = tagAreaTokens(title)
    languageTokens = releaseTokens()
    found: List[str] = []
    for i, token in enumerate(tokens):
        # DL after a language, as in GERMAN.DL, marks a dual language release. DL on its
        # own is part of WEB-DL and is ignored.
        previousToken = tokens[i - 1] if i > 0 else None
        isDualLanguage = token == DUAL_LANGUAGE_TOKEN and previousToken in languageTokens
        if token in MULTI_TOKENS or isDualLanguage:
            if MULTI_LANGUAGE not in found:
                found.append(MULTI_LANGUAGE)
            continue
        code = languageTokens.get(token)
        if code is None:
            continue
        nextToken = tokens[i + 1] if i + 1 < len(tokens) else None
        if nextToken in SUBTITLE_TOKENS:
            continue
        if code not in found:
            found.append(code)
    return found


def detectLanguage(title: str, untagged: str = UNTAGGED_LANGUAGE) -> str:
    """
    Return one language code for a release name.

    Returns the multi marker when the name has MULTI or DUAL or names more than one
    language, the single language code when it names one, a bracketed code such as
    [FR] when the tag area names none, and the untagged language otherwise. Anime sites
    pass Japanese as the untagged language, since untagged anime keeps its original audio.
    """
    found = detectLanguages(title)
    if MULTI_LANGUAGE in found or len(found) > 1:
        return MULTI_LANGUAGE
    if found:
        return found[0]

    bracketMatch = _bracketCode.search((title or "").upper())
    if bracketMatch:
        code = bracketMatch.group(1).lower()
        if code in BRACKET_CODES:
            return code

    return untagged


def languageAllowed(language: Optional[str], allowedLanguages: Optional[List[str]]) -> bool:
    """
    Check a detected release language against a profile's language list.

    An empty list allows every language. A multi release passes when the list
    holds more than one language or names multi itself.
    """
    if not allowedLanguages or not language:
        return True
    if language == MULTI_LANGUAGE:
        return len(allowedLanguages) > 1 or MULTI_LANGUAGE in allowedLanguages
    return language in allowedLanguages
