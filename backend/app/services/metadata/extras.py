"""
Keywords, age ratings, studios, directors, top cast, trailers and title logos of library items.

The parse functions turn a TMDB or AniList detail payload into the extra columns movies,
shows and anime store. They return an empty dict when the payload lacks the appended blocks
they read, so a payload from an older cache entry never clears stored values. storeExtras
writes one item's extras, and refreshItemExtras fetches and stores them for the backfill job.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

# Most cast members stored per item.
TOP_CAST_LIMIT = 20
# AniList tags at or above this rank (percent of voters agreeing) become keywords.
ANIME_TAG_MIN_RANK = 60
# Certification key used for an AniList adult entry, which applies in every country.
ANY_COUNTRY = "*"
ADULT_RATING = "18+"
# TMDB release_dates types in the order their certification is preferred. Theatrical first,
# then limited theatrical, digital, physical, TV and premiere.
RELEASE_TYPE_PREFERENCE = (3, 2, 4, 5, 6, 1)
# Columns written by storeExtras, in the order of its parameters.
EXTRA_COLUMNS = (
    "keywords",
    "certifications",
    "studios",
    "directors",
    "writers",
    "top_cast",
    "trailer_key",
    "logo_path",
)
# TMDB crew jobs of the Writing department a movie lists as its writers, screenplay first.
WRITER_JOBS = ("Screenplay", "Writer", "Story", "Novel", "Author", "Original Story", "Characters")
EXTRA_TABLES = ("movies", "shows", "anime")


# Language of the title logo preferred for each release region, as ISO 639-1 codes the way TMDB
# tags its images. Regions missing here use LOGO_FALLBACK_LANGUAGE.
REGION_LANGUAGES = {
    "AR": "es",
    "AT": "de",
    "AU": "en",
    "BE": "nl",
    "BR": "pt",
    "CA": "en",
    "CH": "de",
    "CL": "es",
    "CN": "zh",
    "CO": "es",
    "CZ": "cs",
    "DE": "de",
    "DK": "da",
    "ES": "es",
    "FI": "fi",
    "FR": "fr",
    "GB": "en",
    "GR": "el",
    "HK": "zh",
    "HU": "hu",
    "ID": "id",
    "IE": "en",
    "IL": "he",
    "IN": "hi",
    "IT": "it",
    "JP": "ja",
    "KR": "ko",
    "MX": "es",
    "NL": "nl",
    "NO": "no",
    "NZ": "en",
    "PL": "pl",
    "PT": "pt",
    "RO": "ro",
    "RU": "ru",
    "SE": "sv",
    "TH": "th",
    "TR": "tr",
    "TW": "zh",
    "UA": "uk",
    "US": "en",
    "ZA": "en",
}
LOGO_FALLBACK_LANGUAGE = "en"
# File types a title logo may have. TMDB serves transparent PNG and SVG logos.
LOGO_EXTENSIONS = (".png", ".svg")


def regionLanguage(region: Optional[str]) -> str:
    """The ISO 639-1 language whose title logo is preferred in a release region."""
    return REGION_LANGUAGES.get((region or "").strip().upper(), LOGO_FALLBACK_LANGUAGE)


def imageLanguages(region: Optional[str]) -> str:
    """The include_image_language value of a detail request. The region's language, English and textless images."""
    languages = [regionLanguage(region), LOGO_FALLBACK_LANGUAGE, "null"]
    return ",".join(dict.fromkeys(languages))


def _currentLanguage() -> str:
    """The logo language of the release region the TMDB client last read."""
    from app.services.metadata.tmdb import tmdb_service

    return regionLanguage(tmdb_service.releaseRegion)


def bestLogoPath(images: Any, language: Optional[str] = None) -> Optional[str]:
    """
    File path of the best title logo in a TMDB images block. Logos in the region's language come
    first, then English ones, then textless ones. Among equals the higher vote average wins, then
    the higher vote count. Logos in other languages and files other than PNG or SVG are skipped.
    """
    logos = (images or {}).get("logos") if isinstance(images, dict) else None
    preferred = (language or LOGO_FALLBACK_LANGUAGE).lower()
    order = list(dict.fromkeys([preferred, LOGO_FALLBACK_LANGUAGE, None]))
    candidates = []
    for logo in logos or []:
        if not isinstance(logo, dict):
            continue
        path = logo.get("file_path")
        if not isinstance(path, str) or not path.lower().endswith(LOGO_EXTENSIONS):
            continue
        logoLanguage = logo.get("iso_639_1")
        logoLanguage = logoLanguage.lower() if isinstance(logoLanguage, str) and logoLanguage else None
        if logoLanguage not in order:
            continue
        rank = (order.index(logoLanguage), -(logo.get("vote_average") or 0), -(logo.get("vote_count") or 0))
        candidates.append((rank, path))
    if not candidates:
        return None
    candidates.sort(key=lambda candidate: candidate[0])
    return candidates[0][1]


def _withLogo(extras: Dict[str, Any], tmdbData: Dict[str, Any], language: Optional[str]) -> Dict[str, Any]:
    """Add logo_path when the payload carries an images block. Without one the stored logo stays."""
    if "images" in tmdbData:
        extras["logo_path"] = bestLogoPath(tmdbData.get("images"), language or _currentLanguage())
    return extras


def _names(entries: Any) -> List[str]:
    """Distinct non-empty names of a list of {name} objects, in their order."""
    seen = []
    for entry in entries or []:
        name = entry.get("name") if isinstance(entry, dict) else None
        if isinstance(name, str) and name.strip() and name.strip() not in seen:
            seen.append(name.strip())
    return seen


def _person(entry: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": entry.get("id"), "name": entry.get("name")}


def _topCast(credits: Any) -> List[Dict[str, Any]]:
    cast = (credits or {}).get("cast") or [] if isinstance(credits, dict) else []
    ordered = sorted(
        (person for person in cast if isinstance(person, dict) and person.get("name")),
        key=lambda person: person.get("order") if isinstance(person.get("order"), int) else 1_000_000,
    )
    return [
        {
            "id": person.get("id"),
            "name": person.get("name"),
            "character": person.get("character") or None,
            "profilePath": person.get("profile_path"),
        }
        for person in ordered[:TOP_CAST_LIMIT]
    ]


def bestTrailerKey(videos: Any) -> Optional[str]:
    """
    YouTube key of the best trailer in a TMDB videos block. Official trailers come first, then
    any trailer, then teasers. Among equals the larger video wins, then the earlier published one.
    """
    results = (videos or {}).get("results") if isinstance(videos, dict) else None
    candidates = []
    for video in results or []:
        if not isinstance(video, dict) or video.get("site") != "YouTube" or not video.get("key"):
            continue
        kind = video.get("type")
        if kind not in ("Trailer", "Teaser"):
            continue
        published = video.get("published_at") or ""
        rank = (
            0 if kind == "Trailer" else 1,
            0 if video.get("official") else 1,
            -(video.get("size") or 0),
            published,
        )
        candidates.append((rank, video["key"]))
    if not candidates:
        return None
    candidates.sort(key=lambda candidate: candidate[0])
    return candidates[0][1]


def movieCertifications(releaseDates: Any) -> Dict[str, str]:
    """Country code to rating from a TMDB movie release_dates block, preferring the theatrical rating."""
    certifications: Dict[str, str] = {}
    results = (releaseDates or {}).get("results") if isinstance(releaseDates, dict) else None
    for countryEntry in results or []:
        country = (countryEntry.get("iso_3166_1") or "").upper()
        if not country:
            continue
        byType: Dict[int, str] = {}
        for release in countryEntry.get("release_dates") or []:
            rating = (release.get("certification") or "").strip()
            releaseType = release.get("type")
            if rating and releaseType not in byType:
                byType[releaseType] = rating
        for releaseType in RELEASE_TYPE_PREFERENCE:
            if releaseType in byType:
                certifications[country] = byType[releaseType]
                break
        else:
            if byType:
                certifications[country] = next(iter(byType.values()))
    return certifications


def tvCertifications(contentRatings: Any) -> Dict[str, str]:
    """Country code to rating from a TMDB TV content_ratings block."""
    certifications: Dict[str, str] = {}
    results = (contentRatings or {}).get("results") if isinstance(contentRatings, dict) else None
    for entry in results or []:
        country = (entry.get("iso_3166_1") or "").upper()
        rating = (entry.get("rating") or "").strip()
        if country and rating and country not in certifications:
            certifications[country] = rating
    return certifications


def _stamp(extras: Dict[str, Any]) -> Dict[str, Any]:
    extras["metadata_extras_at"] = datetime.now(timezone.utc)
    return extras


def parseMovieExtras(tmdbData: Dict[str, Any], language: Optional[str] = None) -> Dict[str, Any]:
    """
    Extra columns of a movie from a TMDB detail payload with keywords and videos appended. The
    title logo is chosen for language, by default the language of the current release region.
    """
    if not isinstance(tmdbData, dict) or "keywords" not in tmdbData or "videos" not in tmdbData:
        return {}
    crew = (tmdbData.get("credits") or {}).get("crew") or []
    directors = [_person(person) for person in crew if isinstance(person, dict) and person.get("job") == "Director"]
    writing = [
        person
        for person in crew
        if isinstance(person, dict) and person.get("department") == "Writing" and person.get("job") in WRITER_JOBS
    ]
    writing.sort(key=lambda person: WRITER_JOBS.index(person["job"]))
    extras = _stamp(
        {
            "keywords": _names((tmdbData.get("keywords") or {}).get("keywords")),
            "certifications": movieCertifications(tmdbData.get("release_dates")),
            "studios": _names(tmdbData.get("production_companies")),
            "directors": _dedupePeople(directors),
            "writers": _dedupePeople([_person(person) for person in writing]),
            "top_cast": _topCast(tmdbData.get("credits")),
            "trailer_key": bestTrailerKey(tmdbData.get("videos")),
        }
    )
    return _withLogo(extras, tmdbData, language)


def parseTvExtras(tmdbData: Dict[str, Any], language: Optional[str] = None) -> Dict[str, Any]:
    """
    Extra columns of a show from a TMDB detail payload with keywords, content_ratings and videos
    appended. The title logo is chosen the way parseMovieExtras chooses it.
    """
    if not isinstance(tmdbData, dict) or "keywords" not in tmdbData or "content_ratings" not in tmdbData:
        return {}
    creators = [_person(person) for person in tmdbData.get("created_by") or [] if isinstance(person, dict)]
    extras = _stamp(
        {
            "keywords": _names((tmdbData.get("keywords") or {}).get("results")),
            "certifications": tvCertifications(tmdbData.get("content_ratings")),
            "studios": _names(tmdbData.get("production_companies")),
            "directors": _dedupePeople(creators),
            "top_cast": _topCast(tmdbData.get("credits")),
            "trailer_key": bestTrailerKey(tmdbData.get("videos")),
        }
    )
    return _withLogo(extras, tmdbData, language)


def _dedupePeople(people: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    unique = []
    for person in people:
        marker = person.get("id") or person.get("name")
        if not person.get("name") or marker in seen:
            continue
        seen.add(marker)
        unique.append(person)
    return unique


def animeKeywords(tags: Any) -> List[str]:
    """Names of AniList tags at or above ANIME_TAG_MIN_RANK that spoil nothing, highest rank first."""
    kept = [
        tag
        for tag in tags or []
        if isinstance(tag, dict)
        and tag.get("name")
        and (tag.get("rank") or 0) >= ANIME_TAG_MIN_RANK
        and not tag.get("isMediaSpoiler")
        and not tag.get("isGeneralSpoiler")
        and not tag.get("isAdult")
    ]
    kept.sort(key=lambda tag: -(tag.get("rank") or 0))
    return _names(kept)


def _animeTrailerKey(trailer: Any) -> Optional[str]:
    if isinstance(trailer, dict) and (trailer.get("site") or "").lower() == "youtube" and trailer.get("id"):
        return trailer["id"]
    return None


def _animeDirectors(staff: Any) -> List[Dict[str, Any]]:
    edges = (staff or {}).get("edges") if isinstance(staff, dict) else None
    directors = []
    for edge in edges or []:
        role = (edge.get("role") or "").strip().lower() if isinstance(edge, dict) else ""
        node = edge.get("node") or {} if isinstance(edge, dict) else {}
        if role in ("director", "chief director", "series director"):
            directors.append({"id": node.get("id"), "name": (node.get("name") or {}).get("full")})
    return _dedupePeople(directors)


def _animeCast(characters: Any) -> List[Dict[str, Any]]:
    """Main and supporting characters with their Japanese voice actor, the actor named first when known."""
    edges = (characters or {}).get("edges") if isinstance(characters, dict) else None
    cast = []
    for edge in edges or []:
        if not isinstance(edge, dict):
            continue
        character = edge.get("node") or {}
        characterName = (character.get("name") or {}).get("full")
        actors = edge.get("voiceActors") or []
        actor = actors[0] if actors and isinstance(actors[0], dict) else None
        if actor and (actor.get("name") or {}).get("full"):
            cast.append(
                {
                    "id": actor.get("id"),
                    "name": actor["name"]["full"],
                    "character": characterName,
                    "profilePath": (actor.get("image") or {}).get("large")
                    or (character.get("image") or {}).get("large"),
                }
            )
        elif characterName:
            cast.append(
                {
                    "id": None,
                    "name": characterName,
                    "character": None,
                    "profilePath": (character.get("image") or {}).get("large"),
                }
            )
        if len(cast) >= TOP_CAST_LIMIT:
            break
    return cast


def parseAnimeExtras(anilistData: Dict[str, Any], tmdbData: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Extra columns of an anime from an AniList detail payload with tags, and optionally the TMDB
    payload of its matched movie or show. An adult entry is rated 18+ in every country. TMDB
    ratings fill the countries it knows, its trailer applies when AniList has none, and its title
    logo is the only logo source.
    """
    if not isinstance(anilistData, dict) or "tags" not in anilistData:
        return {}
    certifications: Dict[str, str] = {}
    trailerKey = _animeTrailerKey(anilistData.get("trailer"))
    logo: Dict[str, Any] = {}
    if isinstance(tmdbData, dict) and tmdbData:
        tmdbExtras = parseTvExtras(tmdbData) if "content_ratings" in tmdbData else parseMovieExtras(tmdbData)
        certifications.update(tmdbExtras.get("certifications") or {})
        trailerKey = trailerKey or tmdbExtras.get("trailer_key")
        logo = _withLogo({}, tmdbData, None)
    if anilistData.get("isAdult"):
        certifications[ANY_COUNTRY] = ADULT_RATING
    return _stamp(
        {
            "keywords": animeKeywords(anilistData.get("tags")),
            "certifications": certifications,
            "directors": _animeDirectors(anilistData.get("directorStaff")),
            "top_cast": _animeCast(anilistData.get("castCharacters")),
            "trailer_key": trailerKey,
            **logo,
        }
    )


async def storeExtras(conn, table: str, itemId: int, extras: Dict[str, Any]) -> bool:
    """Write the extras of one movie, show or anime. Columns missing from extras keep their value."""
    if table not in EXTRA_TABLES or not extras:
        return False
    columns = [column for column in EXTRA_COLUMNS if column in extras]
    assignments = [f"{column} = ${index + 2}" for index, column in enumerate(columns)]
    assignments.append(f"metadata_extras_at = ${len(columns) + 2}")
    result = await conn.execute(
        f"UPDATE {table} SET {', '.join(assignments)} WHERE id = $1",
        itemId,
        *[extras[column] for column in columns],
        extras.get("metadata_extras_at") or datetime.now(timezone.utc),
    )
    return result.endswith(" 1")


async def markExtrasChecked(conn, table: str, itemId: int) -> None:
    """Record that an item was visited even though no extras were found, so the backfill moves on."""
    if table in EXTRA_TABLES:
        await conn.execute(f"UPDATE {table} SET metadata_extras_at = NOW() WHERE id = $1", itemId)


async def refreshItemExtras(conn, table: str, row: Dict[str, Any]) -> bool:
    """
    Fetch and store the extras of one movie, show or anime through the cached metadata clients.
    Returns whether extras were stored. Items without a provider id are only marked as visited.
    """
    from app.services.metadata.anilist import anilist_service
    from app.services.metadata.tmdb import tmdb_service

    extras: Dict[str, Any] = {}
    if table == "movies" and row.get("tmdb_id"):
        extras = parseMovieExtras(await tmdb_service.get_movie(row["tmdb_id"]))
    elif table == "shows" and row.get("tmdb_id"):
        extras = parseTvExtras(await tmdb_service.get_tv(row["tmdb_id"]))
    elif table == "anime" and row.get("anilist_id"):
        anilistData = await anilist_service.get_anime(row["anilist_id"])
        tmdbData = None
        if row.get("tmdb_id"):
            try:
                if anilistData.get("format") == "MOVIE":
                    tmdbData = await tmdb_service.get_movie(row["tmdb_id"])
                else:
                    tmdbData = await tmdb_service.get_tv(row["tmdb_id"])
            except Exception as e:
                print(f"TMDB details for anime {row.get('id')} failed, using AniList only. {e}")
        extras = parseAnimeExtras(anilistData, tmdbData)
    if not extras:
        await markExtrasChecked(conn, table, row["id"])
        return False
    return await storeExtras(conn, table, row["id"], extras)


def withDetailExtras(item: Any) -> Any:
    """
    A detail response with keywords, certifications, studios, directors, topCast, trailerKey and
    logoPath set, empty when unknown. The stored snake case columns stay in the response as they are.
    """
    if not isinstance(item, dict):
        return item
    return {
        **item,
        "keywords": item.get("keywords") or [],
        "certifications": item.get("certifications") or {},
        "studios": item.get("studios") or [],
        "directors": item.get("directors") or [],
        "topCast": item.get("top_cast") or [],
        "trailerKey": item.get("trailer_key"),
        "logoPath": item.get("logo_path"),
    }
