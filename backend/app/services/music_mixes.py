"""
Playlists Kinora builds for each viewer profile, mood mixes and radio.

Automatic playlists are worked out when they are read, so they follow the profile's
listening without a background job:
- onRepeat: tracks played at least twice and within the last month, most played first.
- recentlyAdded: tracks of the albums that arrived last.
- forgottenFavourites: liked, highly rated or often played tracks not played for months.
- neverPlayed: tracks the profile has not finished once.
- decade-YYYY: a mix per decade the library holds.
- daily-GENRE: a mix per main genre of the profile, the genres of what it plays most, or of
  the library when it has played little.
Mixes shuffle in a stable order for one profile and one day, so a mix reads the same until
the next day.

Mood mixes hold the tracks whose analysis carries the mood.

Radio starts from a track or an artist. Every library track gets a score from how close its
tempo, energy, danceability and key are to the seed, how many genres it shares with the
seed, and whether its artist is the seed artist or one Deezer lists as related. The best
scored tracks are spread so one artist never plays twice in a row.
"""

import asyncio
import hashlib
import logging
import random
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from app.services import music_listening
from app.services.music_analysis import MOODS

logger = logging.getLogger(__name__)

AUTO_LIMIT = 100
ON_REPEAT_DAYS = 30
ON_REPEAT_MIN_PLAYS = 2
FORGOTTEN_DAYS = 90
FORGOTTEN_MIN_PLAYS = 3
FORGOTTEN_MIN_RATING = 4
MAIN_GENRES = 6
MIN_MIX_TRACKS = 5
RADIO_LENGTH = 50
RADIO_CANDIDATES = 3000
RELATED_TIMEOUT_SECONDS = 5.0
STATIC_KEYS = ("onRepeat", "recentlyAdded", "forgottenFavourites", "neverPlayed")
STATIC_NAMES = {
    "onRepeat": "On Repeat",
    "recentlyAdded": "Recently Added",
    "forgottenFavourites": "Forgotten Favourites",
    "neverPlayed": "Never Played",
}
MOOD_NAMES = {"calm": "Calm", "focus": "Focus", "workout": "Workout", "party": "Party"}
_ALBUM_ORDER = "t.album_id, t.disk_number NULLS FIRST, t.track_position NULLS FIRST, t.id"


def daySeed(profileId: int, key: str, today: date) -> str:
    return hashlib.md5(f"{profileId}:{key}:{today.isoformat()}".encode()).hexdigest()


def shuffledOrder(seed: str) -> str:
    return f"md5(t.id::text || '{seed}'), t.id"


def _genreKey(name: str) -> str:
    return name.strip().lower()


# Automatic playlists


async def mainGenres(conn, profileId: int, limit: int = MAIN_GENRES) -> List[str]:
    """The genres of the tracks the profile played most, or the library's largest genres without plays."""
    rows = await conn.fetch(
        """
        SELECT min(g.name) AS name, sum(wp.play_count) AS weight
        FROM watch_progress wp
        JOIN tracks t ON t.id = wp.media_id
        JOIN albums al ON al.id = t.album_id
        CROSS JOIN LATERAL unnest(name_keys(al.genres)) AS g(name)
        WHERE wp.profile_id = $1 AND wp.media_type = 'track' AND wp.play_count > 0
        GROUP BY lower(g.name)
        ORDER BY weight DESC, name
        LIMIT $2
        """,
        profileId,
        limit,
    )
    genres = [row["name"] for row in rows]
    if len(genres) < limit:
        library = await conn.fetch(
            """
            SELECT min(g.name) AS name, count(*) AS tracks
            FROM tracks t JOIN albums al ON al.id = t.album_id
            CROSS JOIN LATERAL unnest(name_keys(al.genres)) AS g(name)
            WHERE t.has_file
            GROUP BY lower(g.name)
            ORDER BY tracks DESC, name
            LIMIT $1
            """,
            limit * 2,
        )
        for row in library:
            if len(genres) >= limit:
                break
            if row["name"] not in genres:
                genres.append(row["name"])
    return genres


async def libraryDecades(conn) -> List[int]:
    rows = await conn.fetch("""
        SELECT DISTINCT (EXTRACT(YEAR FROM al.release_date)::int / 10) * 10 AS decade
        FROM tracks t JOIN albums al ON al.id = t.album_id
        WHERE t.has_file AND al.release_date IS NOT NULL
        ORDER BY decade
        """)
    return [row["decade"] for row in rows]


def autoDefinition(key: str, profileId: int, now: datetime, today: date) -> Optional[Tuple[str, List[Any], str, str]]:
    """The (condition, params, orderBy, name) of an automatic playlist, or None for an unknown key."""
    if key == "onRepeat":
        return (
            "wp.play_count >= $1 AND wp.last_watched_at >= $2::timestamp",
            [ON_REPEAT_MIN_PLAYS, now - timedelta(days=ON_REPEAT_DAYS)],
            "wp.play_count DESC, wp.last_watched_at DESC, t.id",
            STATIC_NAMES[key],
        )
    if key == "recentlyAdded":
        return ("t.has_file", [], f"al.added_at DESC NULLS LAST, {_ALBUM_ORDER}", STATIC_NAMES[key])
    if key == "forgottenFavourites":
        return (
            "t.has_file AND (COALESCE(r.liked, FALSE) OR r.rating >= $1 OR COALESCE(wp.play_count, 0) >= $2) "
            "AND (wp.last_watched_at IS NULL OR wp.last_watched_at < $3::timestamp)",
            [FORGOTTEN_MIN_RATING, FORGOTTEN_MIN_PLAYS, now - timedelta(days=FORGOTTEN_DAYS)],
            "COALESCE(wp.play_count, 0) DESC, r.rating DESC NULLS LAST, t.id",
            STATIC_NAMES[key],
        )
    if key == "neverPlayed":
        return (
            "t.has_file AND COALESCE(wp.play_count, 0) = 0",
            [],
            shuffledOrder(daySeed(profileId, key, today)),
            STATIC_NAMES[key],
        )
    if key.startswith("decade-") and key[7:].isdigit():
        decade = int(key[7:])
        return (
            "t.has_file AND EXTRACT(YEAR FROM al.release_date)::int BETWEEN $1 AND $2",
            [decade, decade + 9],
            shuffledOrder(daySeed(profileId, key, today)),
            f"{decade}s Mix",
        )
    if key.startswith("daily-") and len(key) > 6:
        genre = key[6:]
        return (
            "t.has_file AND name_keys(al.genres) && ARRAY[$1]::text[]",
            [_genreKey(genre)],
            shuffledOrder(daySeed(profileId, key, today)),
            f"{genre.title()} Daily Mix",
        )
    return None


async def autoKeys(conn, profileId: int) -> List[str]:
    keys = list(STATIC_KEYS)
    keys += [f"decade-{decade}" for decade in await libraryDecades(conn)]
    keys += [f"daily-{_genreKey(genre)}" for genre in await mainGenres(conn, profileId)]
    return keys


async def autoPlaylist(
    conn, profile: Dict[str, Any], key: str, now: datetime, today: date, limit: int = AUTO_LIMIT
) -> Optional[Dict[str, Any]]:
    definition = autoDefinition(key, profile["id"], now, today)
    if definition is None:
        return None
    condition, params, orderBy, name = definition
    tracks = await music_listening.trackCards(conn, profile, condition, params, orderBy=orderBy, limit=limit)
    return {"key": key, "name": name, "kind": "auto", "tracks": tracks}


async def autoPlaylists(conn, profile: Dict[str, Any], now: datetime, today: date) -> List[Dict[str, Any]]:
    """Summaries of the profile's automatic playlists that hold tracks. Mixes need MIN_MIX_TRACKS."""
    summaries = []
    for key in await autoKeys(conn, profile["id"]):
        condition, params, orderBy, name = autoDefinition(key, profile["id"], now, today)
        count = min(await music_listening.countTracks(conn, profile, condition, params), AUTO_LIMIT)
        isMix = key.startswith(("decade-", "daily-"))
        if count == 0 or (isMix and count < MIN_MIX_TRACKS):
            continue
        covers = await music_listening.trackCards(conn, profile, condition, params, orderBy=orderBy, limit=12)
        summaries.append(
            {
                "key": key,
                "name": name,
                "kind": "auto",
                "group": "mix" if isMix else "auto",
                "trackCount": count,
                "coverUrls": list(dict.fromkeys(card["coverUrl"] for card in covers if card["coverUrl"]))[:4],
            }
        )
    return summaries


# Mood mixes


async def moodMix(
    conn, profile: Dict[str, Any], mood: str, today: date, limit: int = AUTO_LIMIT
) -> Optional[Dict[str, Any]]:
    if mood not in MOODS:
        return None
    tracks = await music_listening.trackCards(
        conn,
        profile,
        "t.has_file AND ta.moods @> ARRAY[$1]::text[]",
        [mood],
        orderBy=shuffledOrder(daySeed(profile["id"], f"mood-{mood}", today)),
        limit=limit,
    )
    return {"key": mood, "name": MOOD_NAMES[mood], "kind": "mood", "tracks": tracks}


async def moodSummaries(conn, profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    summaries = []
    for mood in MOODS:
        count = await music_listening.countTracks(
            conn, profile, "t.has_file AND ta.moods @> ARRAY[$1]::text[]", [mood]
        )
        summaries.append({"key": mood, "name": MOOD_NAMES[mood], "kind": "mood", "trackCount": count})
    return summaries


# Radio

# Keys a fifth apart sit next to each other on the circle of fifths and mix well.
_FIFTHS = [(index * 7) % 12 for index in range(12)]


def keyDistance(first: Optional[Tuple[int, str]], second: Optional[Tuple[int, str]]) -> Optional[float]:
    """
    Distance of two keys from 0 for the same key to 1, on the circle of fifths with relative
    major and minor keys as neighbours. None when either key is unknown.
    """
    if not first or not second or first[0] is None or second[0] is None:
        return None

    def position(key: Tuple[int, str]) -> int:
        tonic, mode = key
        # A minor key sits with its relative major, three semitones up.
        major = (tonic + 3) % 12 if mode == "minor" else tonic
        return _FIFTHS.index(major)

    steps = abs(position(first) - position(second))
    steps = min(steps, 12 - steps)
    modeStep = 0 if first[1] == second[1] else 0.5
    return min(1.0, (steps + modeStep) / 6.0)


def tempoDistance(first: Optional[float], second: Optional[float]) -> Optional[float]:
    """Relative tempo difference, counting half and double time as the same pulse. None when unknown."""
    if not first or not second:
        return None
    best = min(abs(first - second * factor) / first for factor in (0.5, 1.0, 2.0))
    return min(1.0, best * 4.0)


def featureSimilarity(seed: Dict[str, Any], other: Dict[str, Any]) -> Optional[float]:
    """1 for the same sound, 0 for nothing alike, over the analysis values both have. None without any."""
    parts = []
    tempo = tempoDistance(seed.get("tempo"), other.get("tempo"))
    if tempo is not None:
        parts.append((1 - tempo, 0.3))
    for name, weight in (("energy", 0.35), ("danceability", 0.2)):
        if seed.get(name) is not None and other.get(name) is not None:
            parts.append((1 - min(1.0, abs(seed[name] - other[name]) * 2), weight))
    key = keyDistance(seed.get("key"), other.get("key"))
    if key is not None:
        parts.append((1 - key, 0.15))
    if not parts:
        return None
    return sum(value * weight for value, weight in parts) / sum(weight for _, weight in parts)


def radioScore(seed: Dict[str, Any], other: Dict[str, Any], seedArtists: Set[str], relatedArtists: Set[str]) -> float:
    """Score of a candidate for a radio seeded by seed. Higher plays sooner."""
    similarity = featureSimilarity(seed, other)
    seedGenres, otherGenres = seed.get("genres") or set(), other.get("genres") or set()
    genres = len(seedGenres & otherGenres) / len(seedGenres | otherGenres) if seedGenres and otherGenres else 0.0
    artist = (other.get("artist") or "").lower()
    artistScore = 0.6 if artist in seedArtists else 1.0 if artist in relatedArtists else 0.0
    score = 0.4 * (similarity if similarity is not None else 0.4) + 0.35 * genres + 0.25 * artistScore
    if other.get("liked"):
        score += 0.05
    return score


def spreadArtists(ranked: List[Dict[str, Any]], length: int, perArtist: int) -> List[Dict[str, Any]]:
    """The best ranked tracks with at most perArtist per artist, never one artist twice in a row when avoidable."""
    chosen: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {}
    pool = [entry for entry in ranked]
    while pool and len(chosen) < length:
        previous = (chosen[-1].get("artist") or "").lower() if chosen else None
        pick = None
        for index, entry in enumerate(pool):
            artist = (entry.get("artist") or "").lower()
            if counts.get(artist, 0) >= perArtist:
                continue
            if artist == previous and any(
                (other.get("artist") or "").lower() != previous for other in pool[index + 1 :]
            ):
                continue
            pick = index
            break
        if pick is None:
            break
        entry = pool.pop(pick)
        artist = (entry.get("artist") or "").lower()
        counts[artist] = counts.get(artist, 0) + 1
        chosen.append(entry)
    return chosen


async def relatedArtistNames(deezerArtistIds: Sequence[int]) -> Set[str]:
    """Lower case names of the artists Deezer lists as related, empty when Deezer cannot be reached in time."""
    from app.services.metadata.deezer import deezer_service

    names: Set[str] = set()
    for deezerId in [value for value in deezerArtistIds if value][:3]:
        try:
            related = await asyncio.wait_for(deezer_service.get_related_artists(deezerId), RELATED_TIMEOUT_SECONDS)
        except Exception as error:
            logger.info(f"Related artists of Deezer artist {deezerId} are unavailable. {error}")
            continue
        names.update((artist.get("name") or "").lower() for artist in related if artist.get("name"))
    return names


_CANDIDATE_COLUMNS = """
    t.id, lower(COALESCE(t.artist_name, al.artist_name, '')) AS artist, ta.tempo, ta.energy, ta.danceability,
    ta.musical_key, ta.key_mode, name_keys(al.genres) AS genres, COALESCE(r.liked, FALSE) AS liked
"""


def _features(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "artist": row["artist"],
        "tempo": row["tempo"],
        "energy": row["energy"],
        "danceability": row["danceability"],
        "key": (row["musical_key"], row["key_mode"]) if row["musical_key"] is not None else None,
        "genres": set(row["genres"] or []),
        "liked": row["liked"],
    }


def averageSeed(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """One seed from several tracks, the mean of their values and the union of their genres."""
    seed: Dict[str, Any] = {"genres": set(), "key": None}
    for name in ("tempo", "energy", "danceability"):
        values = [row[name] for row in rows if row.get(name) is not None]
        seed[name] = sum(values) / len(values) if values else None
    for row in rows:
        seed["genres"] |= row.get("genres") or set()
    keys = [row["key"] for row in rows if row.get("key")]
    seed["key"] = max(set(keys), key=keys.count) if keys else None
    return seed


async def radio(
    conn,
    profile: Dict[str, Any],
    trackId: Optional[int] = None,
    artistId: Optional[int] = None,
    length: int = RADIO_LENGTH,
    rng: Optional[random.Random] = None,
) -> Optional[Dict[str, Any]]:
    """A radio from a track or an artist, or None when the seed does not exist or is hidden from the profile."""
    rng = rng or random.Random()
    profileMark = "$1::int"
    joins = music_listening.trackJoins(profileMark)
    artistName = None
    if trackId is not None:
        seedRows = await conn.fetch(
            f"SELECT {_CANDIDATE_COLUMNS}, al.artist_id, ar.deezer_id {joins} "
            "LEFT JOIN artists ar ON ar.id = al.artist_id WHERE t.id = $2",
            profile["id"],
            trackId,
        )
        seedCards = await music_listening.tracksInOrder(conn, profile, [trackId])
        if not seedRows or not seedCards:
            return None
        name = f"{seedCards[0]['title']} Radio"
    else:
        seedRows = await conn.fetch(
            f"SELECT {_CANDIDATE_COLUMNS}, al.artist_id, ar.deezer_id {joins} "
            "JOIN artists ar ON ar.id = al.artist_id WHERE al.artist_id = $2 AND t.has_file",
            profile["id"],
            artistId,
        )
        artistName = await conn.fetchval("SELECT name FROM artists WHERE id = $1", artistId)
        if artistName is None:
            return None
        name = f"{artistName} Radio"
        seedCards = []
    seeds = [_features(dict(row)) for row in seedRows]
    seed = averageSeed(seeds) if seeds else {"genres": set()}
    seedArtists = {row["artist"] for row in seedRows if row["artist"]}
    if artistName:
        seedArtists.add(artistName.lower())
    deezerIds = list(dict.fromkeys(row["deezer_id"] for row in seedRows if row["deezer_id"]))
    related = await relatedArtistNames(deezerIds)

    # Tracks sharing a genre or an artist with the seed come first, the rest of the sample is random.
    candidateRows = await conn.fetch(
        f"SELECT {_CANDIDATE_COLUMNS} {joins} WHERE t.has_file AND t.id <> ALL($2::int[]) "
        "ORDER BY (COALESCE(name_keys(al.genres) && $4::text[], FALSE) "
        "OR lower(COALESCE(t.artist_name, al.artist_name, '')) = ANY($5::text[])) DESC, random() LIMIT $3",
        profile["id"],
        [trackId] if trackId is not None else [],
        RADIO_CANDIDATES,
        sorted(seed.get("genres") or []),
        sorted(seedArtists | related),
    )
    scored = []
    for row in candidateRows:
        candidate = _features(dict(row))
        # A little noise keeps two radios from the same seed from playing in the same order.
        candidate["score"] = radioScore(seed, candidate, seedArtists, related) + rng.random() * 0.05
        scored.append(candidate)
    scored.sort(key=lambda entry: entry["score"], reverse=True)
    perArtist = 3 if trackId is not None else max(3, length // 5)
    picked = spreadArtists(scored, length - len(seedCards), perArtist)
    cards = await music_listening.tracksInOrder(conn, profile, [entry["id"] for entry in picked])
    return {
        "name": name,
        "kind": "radio",
        "seed": {"trackId": trackId, "artistId": artistId},
        "tracks": seedCards + cards,
    }
