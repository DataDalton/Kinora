"""
Albums linked to the movie or show they are the soundtrack of.

An album counts as a soundtrack when its title says so, such as "Inception (Original Motion
Picture Soundtrack)" or "Music from the Netflix Series", or when Deezer files it under a film
or soundtrack genre. linkSoundtracks strips those words from the title and matches the rest
to the title or original title of a library movie or show, the TMDB titles. Among movies
with the same title the one released closest to the album wins, within MAX_YEAR_GAP years.
A show matches when the album came out while it aired.

Links someone removed stay as rejected rows, so matching never adds them back, and links
made by hand are kept as they are.
"""

import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from app.services import music_listening

MAX_YEAR_GAP = 2
SOUNDTRACK_GENRES = ("films/games", "film scores", "soundtrack", "soundtracks", "bandes originales", "musique de film")
_MARKERS = r"soundtrack|score|ost|music from|songs from|motion picture"
# A bracketed group naming the album a soundtrack, such as (Original Motion Picture Soundtrack).
_BRACKETED = re.compile(r"[\(\[][^\)\]]*\b(?:" + _MARKERS + r")\b[^\)\]]*[\)\]]", re.IGNORECASE)
# A suffix after a dash or colon naming the album a soundtrack, such as - Music from the Netflix Series.
_SUFFIX = re.compile(r"\s*[-:\u2013]\s*[^-:\u2013]*\b(?:" + _MARKERS + r")\b.*$", re.IGNORECASE)
# Trailing soundtrack words without brackets, such as Original Soundtrack.
_TRAILING = re.compile(
    r"\s+(?:the\s+)?(?:original\s+)?(?:motion\s+picture\s+)?(?:soundtrack|score|ost)\s*$", re.IGNORECASE
)
# Leading words such as Music from the Motion Picture.
_LEADING = re.compile(
    r"^(?:music|songs)\s+from\s+(?:and\s+inspired\s+by\s+)?(?:the\s+)?(?:original\s+)?"
    r"(?:motion\s+picture|film|movie|(?:tv\s+|television\s+)?series)\s+",
    re.IGNORECASE,
)
_MARKER = re.compile(r"\b(soundtrack|score|ost|music from|songs from)\b", re.IGNORECASE)


def foldTitle(text: Optional[str]) -> str:
    """Lower case letters and digits of a title with accents removed and & read as and."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(character for character in text if not unicodedata.combining(character)).lower()
    text = text.replace("&", " and ")
    text = re.sub(r"[^0-9a-z]+", " ", text)
    return re.sub(r"^(the|a|an) ", "", text.strip())


def looksLikeSoundtrack(title: str, genres: Optional[List[str]] = None) -> bool:
    if _MARKER.search(title or ""):
        return True
    return any((genre or "").lower() in SOUNDTRACK_GENRES for genre in genres or [])


def baseTitle(title: str) -> str:
    """The album title without its soundtrack words, such as Inception for Inception (Original Score)."""
    stripped = _BRACKETED.sub(" ", title or "")
    stripped = _SUFFIX.sub("", stripped)
    stripped = _TRAILING.sub("", stripped)
    stripped = _LEADING.sub("", stripped.strip())
    return stripped.strip(" -:\u2013") or (title or "").strip()


def pickMovie(albumYear: Optional[int], movies: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The movie released closest to the album, within MAX_YEAR_GAP years. The only one when the album has no year."""
    if not movies:
        return None
    if albumYear is None:
        return movies[0] if len(movies) == 1 else None
    dated = [(abs((movie["year"] or 0) - albumYear), movie) for movie in movies if movie.get("year")]
    dated = [entry for entry in dated if entry[0] <= MAX_YEAR_GAP]
    if not dated:
        return None
    dated.sort(key=lambda entry: (entry[0], entry[1]["id"]))
    return dated[0][1]


def pickShow(albumYear: Optional[int], shows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The show on air when the album came out. The only one when the album has no year."""
    if not shows:
        return None
    if albumYear is None:
        return shows[0] if len(shows) == 1 else None
    for show in shows:
        first, last = show.get("year"), show.get("lastYear") or show.get("year")
        if first and first - 1 <= albumYear <= (last or first) + 1:
            return show
    return None


async def _titleIndex(conn) -> Tuple[Dict[str, List[Dict[str, Any]]], Dict[str, List[Dict[str, Any]]]]:
    movies: Dict[str, List[Dict[str, Any]]] = {}
    for row in await conn.fetch(
        "SELECT id, title, original_title, EXTRACT(YEAR FROM release_date)::int AS year FROM movies"
    ):
        for title in {foldTitle(row["title"]), foldTitle(row["original_title"])} - {""}:
            movies.setdefault(title, []).append({"id": row["id"], "year": row["year"]})
    shows: Dict[str, List[Dict[str, Any]]] = {}
    for row in await conn.fetch(
        "SELECT id, title, original_title, EXTRACT(YEAR FROM first_air_date)::int AS year, "
        "EXTRACT(YEAR FROM last_air_date)::int AS last_year FROM shows"
    ):
        for title in {foldTitle(row["title"]), foldTitle(row["original_title"])} - {""}:
            shows.setdefault(title, []).append({"id": row["id"], "year": row["year"], "lastYear": row["last_year"]})
    return movies, shows


async def linkSoundtracks(pool) -> int:
    """Link soundtrack albums without any link to their movie or show. Returns the links added."""
    async with pool.acquire() as conn:
        albums = await conn.fetch("""
            SELECT al.id, al.title, EXTRACT(YEAR FROM al.release_date)::int AS year, name_keys(al.genres) AS genres
            FROM albums al
            WHERE NOT EXISTS (SELECT 1 FROM soundtrack_links sl WHERE sl.album_id = al.id)
            """)
        candidates = [row for row in albums if looksLikeSoundtrack(row["title"], list(row["genres"] or []))]
        if not candidates:
            return 0
        movies, shows = await _titleIndex(conn)
        added = 0
        for album in candidates:
            base = baseTitle(album["title"])
            # A subtitle after a colon, such as Awesome Mix Vol. 2, is tried without when the whole title fails.
            keys = list(dict.fromkeys(key for key in (foldTitle(base), foldTitle(base.split(":", 1)[0])) if key))
            target = None
            for key in keys:
                movie = pickMovie(album["year"], movies.get(key, []))
                show = pickShow(album["year"], shows.get(key, [])) if movie is None else None
                target = ("movie", movie["id"]) if movie else ("show", show["id"]) if show else None
                if target:
                    break
            if target is None:
                continue
            result = await conn.execute(
                "INSERT INTO soundtrack_links (album_id, media_type, media_id, source) VALUES ($1, $2, $3, 'title') "
                "ON CONFLICT DO NOTHING",
                album["id"],
                target[0],
                target[1],
            )
            added += int(result.split()[-1])
    return added


async def soundtracksOf(conn, profile: Dict[str, Any], mediaType: str, mediaId: int) -> List[Dict[str, Any]]:
    """The soundtrack albums of a movie or show."""
    return await music_listening.albumCards(
        conn,
        profile,
        "EXISTS (SELECT 1 FROM soundtrack_links sl WHERE sl.album_id = al.id AND sl.media_type = $1 "
        "AND sl.media_id = $2 AND NOT sl.rejected)",
        [mediaType, mediaId],
        orderBy="al.release_date NULLS LAST, al.id",
    )


async def titlesOf(conn, albumId: int, profile: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """The movies and shows an album is the soundtrack of, leaving out titles the profile may not see."""
    from app.services import profiles

    movieFilter, movieParams = await profiles.profileContentFilter(conn, profile, "movie", "m", paramStart=2)
    showFilter, showParams = await profiles.profileContentFilter(
        conn, profile, "show", "s", paramStart=2 + len(movieParams)
    )
    rows = await conn.fetch(
        f"""
        SELECT sl.media_type, sl.media_id, sl.source, COALESCE(m.title, s.title) AS title,
               COALESCE(EXTRACT(YEAR FROM m.release_date), EXTRACT(YEAR FROM s.first_air_date))::int AS year,
               COALESCE(m.poster_path, s.poster_path) AS poster_path
        FROM soundtrack_links sl
        LEFT JOIN movies m ON sl.media_type = 'movie' AND m.id = sl.media_id
        LEFT JOIN shows s ON sl.media_type = 'show' AND s.id = sl.media_id
        WHERE sl.album_id = $1 AND NOT sl.rejected
          AND CASE WHEN sl.media_type = 'movie' THEN {movieFilter} ELSE {showFilter} END
        ORDER BY sl.created_at
        """,
        albumId,
        *movieParams,
        *showParams,
    )
    return [
        {
            "mediaType": row["media_type"],
            "id": row["media_id"],
            "title": row["title"],
            "year": row["year"],
            "posterPath": row["poster_path"],
            "source": row["source"],
        }
        for row in rows
        if row["title"] is not None
    ]


async def titleExists(conn, mediaType: str, mediaId: int) -> bool:
    table = {"movie": "movies", "show": "shows"}[mediaType]
    return bool(await conn.fetchval(f"SELECT EXISTS(SELECT 1 FROM {table} WHERE id = $1)", mediaId))


async def addLink(conn, albumId: int, mediaType: str, mediaId: int) -> None:
    await conn.execute(
        """
        INSERT INTO soundtrack_links (album_id, media_type, media_id, source) VALUES ($1, $2, $3, 'manual')
        ON CONFLICT (album_id, media_type, media_id) DO UPDATE SET rejected = FALSE, source = 'manual'
        """,
        albumId,
        mediaType,
        mediaId,
    )


async def removeLink(conn, albumId: int, mediaType: str, mediaId: int) -> bool:
    """Mark the link rejected so matching leaves it out. Returns False when the album had no such link."""
    result = await conn.execute(
        "UPDATE soundtrack_links SET rejected = TRUE WHERE album_id = $1 AND media_type = $2 AND media_id = $3",
        albumId,
        mediaType,
        mediaId,
    )
    return result.split()[-1] != "0"
