"""
What one viewer profile has done with the music library, and the track and album cards the
music routes return.

Likes and ratings live in music_ratings. Play counts and last played times come from the
watch progress rows the players already report for tracks. An album's play count is the sum
over its tracks and its last played time their latest.

Every card query applies the profile's content filter, so a kids profile never receives an
explicit track or album.

The ReplayGain gain a player applies follows the profile's replay_gain_mode. Track mode uses
the track gain, album mode the album gain when the album has one and the track gain
otherwise. Either is lowered so the track's true peak stays at or below full scale.
"""

import math
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.services import profiles
from app.services.music_features_worker import KEY_NAMES

GAIN_MODES = ("off", "track", "album")
MEDIA_TYPES = ("track", "album")

# Columns of a track card. The query aliases tracks t, albums al, music_ratings r,
# watch_progress wp, track_analysis ta and album_loudness alo.
TRACK_COLUMNS = """
    t.id, t.title, t.duration, t.track_position, t.disk_number, t.explicit, t.artist_name, t.album_id,
    t.has_file, t.file_path, COALESCE(al.title, t.album_title) AS album_title, al.artist_id,
    al.cover_medium AS album_cover, al.cover_xl AS album_cover_xl,
    EXTRACT(YEAR FROM al.release_date)::int AS year, al.added_at,
    COALESCE(r.liked, FALSE) AS liked, r.rating, COALESCE(wp.play_count, 0) AS play_count,
    wp.last_watched_at AS last_played_at,
    ta.tempo, ta.musical_key, ta.key_mode, ta.energy, ta.danceability, ta.moods,
    ta.loudness, ta.track_gain, ta.track_peak, alo.album_gain, alo.album_peak
"""


def trackJoins(profilePlaceholder: str) -> str:
    """FROM tracks t with the joins TRACK_COLUMNS reads, for the profile bound to profilePlaceholder."""
    return f"""
    FROM tracks t
    LEFT JOIN albums al ON al.id = t.album_id
    LEFT JOIN music_ratings r ON r.profile_id = {profilePlaceholder} AND r.media_type = 'track' AND r.media_id = t.id
    LEFT JOIN watch_progress wp ON wp.profile_id = {profilePlaceholder} AND wp.media_type = 'track'
        AND wp.media_id = t.id
    LEFT JOIN track_analysis ta ON ta.track_id = t.id
    LEFT JOIN album_loudness alo ON alo.album_id = t.album_id
    """


def keyName(key: Optional[int], mode: Optional[str]) -> Optional[str]:
    """A key such as A minor, or None."""
    if key is None or not 0 <= key <= 11:
        return None
    return f"{KEY_NAMES[key]} {mode}" if mode else KEY_NAMES[key]


def _iso(value) -> Optional[str]:
    if value is None:
        return None
    text = value.isoformat()
    return text if value.tzinfo is not None else text + "Z"


def peakLimitedGain(gain: Optional[float], peak: Optional[float]) -> Optional[float]:
    """The gain lowered so the peak after it stays at or below full scale."""
    if gain is None:
        return None
    if peak and peak > 0:
        gain = min(gain, -20.0 * math.log10(peak))
    return round(gain, 2)


def chosenGain(mode: str, row: Dict[str, Any]) -> Optional[float]:
    """Gain in dB for the player in a ReplayGain mode, None when it applies none."""
    if mode == "off":
        return None
    if mode == "album" and row.get("album_gain") is not None:
        return peakLimitedGain(row["album_gain"], row.get("album_peak") or row.get("track_peak"))
    return peakLimitedGain(row.get("track_gain"), row.get("track_peak"))


def gainInfo(mode: str, row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "mode": mode,
        "gainDb": chosenGain(mode, row),
        "trackGain": row.get("track_gain"),
        "trackPeak": row.get("track_peak"),
        "albumGain": row.get("album_gain"),
        "albumPeak": row.get("album_peak"),
        "loudness": row.get("loudness"),
    }


def trackCard(row: Dict[str, Any], gainMode: str = "track") -> Dict[str, Any]:
    """A track as the music routes return it."""
    analyzed = row.get("energy") is not None or row.get("tempo") is not None
    return {
        "id": row["id"],
        "title": row["title"],
        "durationSeconds": row.get("duration"),
        "trackPosition": row.get("track_position"),
        "discNumber": row.get("disk_number"),
        "explicit": bool(row.get("explicit")),
        "artistName": row.get("artist_name"),
        "artistId": row.get("artist_id"),
        "albumId": row.get("album_id"),
        "albumTitle": row.get("album_title"),
        "coverUrl": row.get("album_cover"),
        "coverXlUrl": row.get("album_cover_xl"),
        "year": row.get("year"),
        "hasFile": bool(row.get("has_file")),
        "liked": bool(row.get("liked")),
        "rating": row.get("rating"),
        "playCount": int(row.get("play_count") or 0),
        "lastPlayedAt": _iso(row.get("last_played_at")),
        "analysis": (
            {
                "tempo": row.get("tempo"),
                "key": keyName(row.get("musical_key"), row.get("key_mode")),
                "energy": row.get("energy"),
                "danceability": row.get("danceability"),
                "moods": list(row.get("moods") or []),
            }
            if analyzed
            else None
        ),
        "gain": gainInfo(gainMode, row),
    }


async def gainMode(conn, profile: Dict[str, Any]) -> str:
    mode = profile.get("replay_gain_mode")
    if mode is None:
        mode = await conn.fetchval("SELECT replay_gain_mode FROM viewer_profiles WHERE id = $1", profile["id"])
    return mode if mode in GAIN_MODES else "track"


async def trackCards(
    conn,
    profile: Dict[str, Any],
    condition: str = "TRUE",
    params: Sequence[Any] = (),
    orderBy: str = "t.id",
    limit: Optional[int] = None,
    offset: int = 0,
) -> List[Dict[str, Any]]:
    """
    Track cards for the profile. condition and orderBy may read every alias of TRACK_COLUMNS,
    and condition's placeholders start at $1 with params. The profile id and the content
    filter parameters are appended after them.
    """
    args = list(params)
    args.append(profile["id"])
    profileMark = f"${len(args)}::int"
    contentFilter, filterParams = await profiles.profileContentFilter(
        conn, profile, "track", "t", paramStart=len(args) + 1
    )
    args.extend(filterParams)
    paging = ""
    if limit is not None:
        args.extend([limit, offset])
        paging = f"LIMIT ${len(args) - 1} OFFSET ${len(args)}"
    rows = await conn.fetch(
        f"SELECT {TRACK_COLUMNS} {trackJoins(profileMark)} WHERE ({condition}) AND {contentFilter} "
        f"ORDER BY {orderBy} {paging}",
        *args,
    )
    mode = await gainMode(conn, profile)
    return [trackCard(dict(row), mode) for row in rows]


async def countTracks(conn, profile: Dict[str, Any], condition: str = "TRUE", params: Sequence[Any] = ()) -> int:
    args = list(params)
    args.append(profile["id"])
    profileMark = f"${len(args)}::int"
    contentFilter, filterParams = await profiles.profileContentFilter(
        conn, profile, "track", "t", paramStart=len(args) + 1
    )
    args.extend(filterParams)
    return int(
        await conn.fetchval(
            f"SELECT count(*) {trackJoins(profileMark)} WHERE ({condition}) AND {contentFilter}", *args
        )
    )


async def tracksInOrder(conn, profile: Dict[str, Any], trackIds: Sequence[int]) -> List[Dict[str, Any]]:
    """Cards of the given tracks in the given order, leaving out those missing or hidden from the profile."""
    if not trackIds:
        return []
    cards = await trackCards(conn, profile, "t.id = ANY($1::int[])", [list(trackIds)])
    byId = {card["id"]: card for card in cards}
    return [byId[trackId] for trackId in trackIds if trackId in byId]


# Album cards

ALBUM_COLUMNS = """
    al.id, al.title, al.artist_id, al.artist_name, al.cover_medium, al.cover_xl, al.explicit,
    EXTRACT(YEAR FROM al.release_date)::int AS year, al.has_file, al.genres, al.record_type
"""


def albumCard(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "artistId": row.get("artist_id"),
        "artistName": row.get("artist_name"),
        "coverUrl": row.get("cover_medium"),
        "coverXlUrl": row.get("cover_xl"),
        "year": row.get("year"),
        "explicit": bool(row.get("explicit")),
        "hasFile": bool(row.get("has_file")),
        "recordType": row.get("record_type"),
    }


async def albumCards(
    conn, profile: Dict[str, Any], condition: str, params: Sequence[Any] = (), orderBy: str = "al.id"
) -> List[Dict[str, Any]]:
    args = list(params)
    contentFilter, filterParams = await profiles.profileContentFilter(
        conn, profile, "album", "al", paramStart=len(args) + 1
    )
    args.extend(filterParams)
    rows = await conn.fetch(
        f"SELECT {ALBUM_COLUMNS} FROM albums al WHERE ({condition}) AND {contentFilter} ORDER BY {orderBy}", *args
    )
    return [albumCard(dict(row)) for row in rows]


# Likes and ratings


async def itemExists(conn, mediaType: str, mediaId: int) -> bool:
    table = {"track": "tracks", "album": "albums"}[mediaType]
    return bool(await conn.fetchval(f"SELECT EXISTS(SELECT 1 FROM {table} WHERE id = $1)", mediaId))


async def setRating(
    conn,
    profileId: int,
    mediaType: str,
    mediaId: int,
    liked: Optional[bool] = None,
    rating: Optional[int] = None,
    clearRating: bool = False,
) -> Dict[str, Any]:
    """
    Change the like or the rating of one item and return both. liked None keeps the like,
    rating None keeps the rating unless clearRating is set. A row with neither is removed.
    """
    if mediaType not in MEDIA_TYPES:
        raise ValueError(f"unknown music media type {mediaType}")
    if rating is not None and not 1 <= rating <= 5:
        raise ValueError("A rating runs from 1 to 5.")
    row = await conn.fetchrow(
        """
        INSERT INTO music_ratings AS mr (profile_id, media_type, media_id, liked, rating, liked_at, updated_at)
        VALUES ($1, $2, $3, COALESCE($4, FALSE), $5, CASE WHEN $4 THEN now() END, now())
        ON CONFLICT (profile_id, media_type, media_id) DO UPDATE SET
            liked = COALESCE($4, mr.liked),
            rating = CASE WHEN $6 THEN NULL ELSE COALESCE($5, mr.rating) END,
            liked_at = CASE WHEN $4 IS NULL THEN mr.liked_at WHEN $4 AND NOT mr.liked THEN now()
                            WHEN $4 THEN mr.liked_at END,
            updated_at = now()
        RETURNING liked, rating
        """,
        profileId,
        mediaType,
        mediaId,
        liked,
        None if clearRating else rating,
        clearRating,
    )
    if not row["liked"] and row["rating"] is None:
        await conn.execute(
            "DELETE FROM music_ratings WHERE profile_id = $1 AND media_type = $2 AND media_id = $3",
            profileId,
            mediaType,
            mediaId,
        )
    return {"liked": bool(row["liked"]), "rating": row["rating"]}


async def listening(
    conn, profileId: int, trackIds: Iterable[int] = (), albumIds: Iterable[int] = ()
) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """Like, rating, play count and last played time of each named track and album, keyed by id."""
    trackIds, albumIds = list(dict.fromkeys(trackIds)), list(dict.fromkeys(albumIds))
    result: Dict[str, Dict[str, Dict[str, Any]]] = {"tracks": {}, "albums": {}}
    if trackIds:
        rows = await conn.fetch(
            """
            SELECT t.id, COALESCE(r.liked, FALSE) AS liked, r.rating, COALESCE(wp.play_count, 0) AS plays,
                   wp.last_watched_at
            FROM unnest($2::int[]) AS t(id)
            LEFT JOIN music_ratings r ON r.profile_id = $1 AND r.media_type = 'track' AND r.media_id = t.id
            LEFT JOIN watch_progress wp ON wp.profile_id = $1 AND wp.media_type = 'track' AND wp.media_id = t.id
            """,
            profileId,
            trackIds,
        )
        for row in rows:
            result["tracks"][str(row["id"])] = _listeningEntry(row)
    if albumIds:
        rows = await conn.fetch(
            """
            SELECT a.id, COALESCE(r.liked, FALSE) AS liked, r.rating,
                   COALESCE((SELECT sum(wp.play_count) FROM tracks t JOIN watch_progress wp ON wp.profile_id = $1
                             AND wp.media_type = 'track' AND wp.media_id = t.id WHERE t.album_id = a.id), 0) AS plays,
                   (SELECT max(wp.last_watched_at) FROM tracks t JOIN watch_progress wp ON wp.profile_id = $1
                    AND wp.media_type = 'track' AND wp.media_id = t.id WHERE t.album_id = a.id) AS last_watched_at
            FROM unnest($2::int[]) AS a(id)
            LEFT JOIN music_ratings r ON r.profile_id = $1 AND r.media_type = 'album' AND r.media_id = a.id
            """,
            profileId,
            albumIds,
        )
        for row in rows:
            result["albums"][str(row["id"])] = _listeningEntry(row)
    return result


def _listeningEntry(row) -> Dict[str, Any]:
    return {
        "liked": bool(row["liked"]),
        "rating": row["rating"],
        "playCount": int(row["plays"] or 0),
        "lastPlayedAt": _iso(row["last_watched_at"]),
    }


async def likedTracks(conn, profile: Dict[str, Any], limit: int, offset: int) -> Tuple[List[Dict[str, Any]], int]:
    condition = "r.liked"
    cards = await trackCards(
        conn, profile, condition, orderBy="r.liked_at DESC NULLS LAST, t.id", limit=limit, offset=offset
    )
    return cards, await countTracks(conn, profile, condition)


async def likedAlbums(conn, profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    return await albumCards(
        conn,
        profile,
        "EXISTS (SELECT 1 FROM music_ratings r WHERE r.profile_id = $1 AND r.media_type = 'album' "
        "AND r.media_id = al.id AND r.liked)",
        [profile["id"]],
        orderBy="al.title, al.id",
    )


async def recentlyPlayed(conn, profile: Dict[str, Any], limit: int) -> List[Dict[str, Any]]:
    return await trackCards(
        conn, profile, "wp.media_id IS NOT NULL", orderBy="wp.last_watched_at DESC, t.id", limit=limit
    )


async def trackGain(conn, profile: Dict[str, Any], trackId: int) -> Optional[Dict[str, Any]]:
    """The ReplayGain values of a track for the profile's mode, or None when the track is missing or hidden."""
    cards = await trackCards(conn, profile, "t.id = $1", [trackId])
    return cards[0]["gain"] if cards else None


async def setGainMode(conn, profileId: int, mode: str) -> str:
    if mode not in GAIN_MODES:
        raise ValueError(f"ReplayGain mode is one of {', '.join(GAIN_MODES)}.")
    await conn.execute(
        "UPDATE viewer_profiles SET replay_gain_mode = $2, updated_at = now() WHERE id = $1", profileId, mode
    )
    return mode
