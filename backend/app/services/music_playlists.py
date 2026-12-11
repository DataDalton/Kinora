"""
Playlists of viewer profiles.

A playlist belongs to the profile that made it. visibility decides who else sees it:
- private: only the owning profile.
- shared: other users may listen to it.
- collaborative: other users may listen and add, remove and reorder its tracks.
When a shared or collaborative playlist names users in playlist_shares, only those users see
it. Without names every user of the server does. Renaming, sharing and deleting stay with the
owner.

A smart playlist stores rules, a sort and an optional track limit instead of tracks. Its
tracks are the ones the rules match right now for the profile listening, so it keeps itself
current.

M3U and M3U8 import reads paths and #EXTINF titles. Each entry is matched to a library track
by its full path, then by the end of its path, then by artist and title. Export writes
#EXTINF lines with absolute paths or paths relative to the music root folder.
"""

import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services import music_listening, music_rules

KINDS = ("manual", "smart")
VISIBILITIES = ("private", "shared", "collaborative")
NAME_MAX_LENGTH = 200
MAX_TRACKS = 10000
MAX_IMPORT_BYTES = 2 * 1024 * 1024
DEFAULT_SMART_LIMIT = 500


class PlaylistError(ValueError):
    """A playlist request that cannot be done, with the HTTP status that fits it."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass
class Listener:
    """The user and active profile a playlist request comes from."""

    userId: int
    profile: Dict[str, Any]

    @property
    def profileId(self) -> int:
        return self.profile["id"]


# Access


def isOwner(playlist: Dict[str, Any], listener: Listener) -> bool:
    return playlist["profile_id"] == listener.profileId and playlist["user_id"] == listener.userId


def canView(playlist: Dict[str, Any], listener: Listener) -> bool:
    if isOwner(playlist, listener):
        return True
    if playlist["visibility"] == "private":
        return False
    shares = playlist.get("shared_with") or []
    return not shares or listener.userId in shares or listener.userId == playlist["user_id"]


def canEdit(playlist: Dict[str, Any], listener: Listener) -> bool:
    """True when the listener may change the playlist's tracks."""
    if isOwner(playlist, listener):
        return True
    return playlist["kind"] == "manual" and playlist["visibility"] == "collaborative" and canView(playlist, listener)


_PLAYLIST_SELECT = """
    SELECT p.*, vp.name AS profile_name, u.username,
           COALESCE((SELECT array_agg(s.user_id ORDER BY s.user_id) FROM playlist_shares s
                     WHERE s.playlist_id = p.id), '{}') AS shared_with
    FROM playlists p
    JOIN viewer_profiles vp ON vp.id = p.profile_id
    JOIN users u ON u.id = p.user_id
"""


async def loadPlaylist(conn, playlistId: int) -> Optional[Dict[str, Any]]:
    row = await conn.fetchrow(f"{_PLAYLIST_SELECT} WHERE p.id = $1", playlistId)
    if row is None:
        return None
    playlist = dict(row)
    playlist["shared_with"] = list(playlist["shared_with"] or [])
    return playlist


async def viewablePlaylist(conn, playlistId: int, listener: Listener) -> Dict[str, Any]:
    """The playlist when the listener may see it. Raises PlaylistError 404 otherwise."""
    playlist = await loadPlaylist(conn, playlistId)
    if playlist is None or not canView(playlist, listener):
        raise PlaylistError("Playlist not found", 404)
    return playlist


async def editablePlaylist(conn, playlistId: int, listener: Listener) -> Dict[str, Any]:
    playlist = await viewablePlaylist(conn, playlistId, listener)
    if playlist["kind"] != "manual":
        raise PlaylistError("A smart playlist takes its tracks from its rules.", 409)
    if not canEdit(playlist, listener):
        raise PlaylistError("Only the owner can change this playlist.", 403)
    return playlist


async def ownedPlaylist(conn, playlistId: int, listener: Listener) -> Dict[str, Any]:
    playlist = await viewablePlaylist(conn, playlistId, listener)
    if not isOwner(playlist, listener):
        raise PlaylistError("Only the owner can change this playlist.", 403)
    return playlist


# Summaries


async def _summaries(conn, listener: Listener, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Playlist summaries with counts and up to four covers of the tracks the profile may see."""
    manualIds = [row["id"] for row in rows if row["kind"] == "manual"]
    stats: Dict[int, Dict[str, Any]] = {}
    if manualIds:
        args: List[Any] = [manualIds]
        from app.services import profiles

        contentFilter, filterParams = await profiles.profileContentFilter(
            conn, listener.profile, "track", "t", paramStart=2
        )
        args.extend(filterParams)
        statRows = await conn.fetch(
            f"""
            SELECT pt.playlist_id, count(*) AS tracks, COALESCE(sum(t.duration), 0) AS seconds,
                   (array_agg(DISTINCT al.cover_medium) FILTER (WHERE al.cover_medium IS NOT NULL))[1:4] AS covers
            FROM playlist_tracks pt JOIN tracks t ON t.id = pt.track_id LEFT JOIN albums al ON al.id = t.album_id
            WHERE pt.playlist_id = ANY($1::int[]) AND {contentFilter}
            GROUP BY pt.playlist_id
            """,
            *args,
        )
        stats = {row["playlist_id"]: dict(row) for row in statRows}
    summaries = []
    for row in rows:
        stat = stats.get(row["id"], {})
        summaries.append(
            summary(
                row,
                listener,
                trackCount=int(stat.get("tracks") or 0) if row["kind"] == "manual" else None,
                durationSeconds=int(stat.get("seconds") or 0) if row["kind"] == "manual" else None,
                covers=list(stat.get("covers") or []),
            )
        )
    return summaries


def summary(
    playlist: Dict[str, Any],
    listener: Listener,
    trackCount: Optional[int] = None,
    durationSeconds: Optional[int] = None,
    covers: Optional[List[str]] = None,
) -> Dict[str, Any]:
    owner = isOwner(playlist, listener)
    return {
        "id": playlist["id"],
        "name": playlist["name"],
        "description": playlist.get("description"),
        "kind": playlist["kind"],
        "visibility": playlist["visibility"],
        "rules": playlist.get("rules") if playlist["kind"] == "smart" else None,
        "sort": playlist.get("sort"),
        "limit": playlist.get("track_limit"),
        "owner": {
            "userId": playlist["user_id"],
            "username": playlist.get("username"),
            "profileName": playlist.get("profile_name"),
        },
        "isOwner": owner,
        "canEdit": canEdit(playlist, listener),
        "sharedWith": list(playlist.get("shared_with") or []) if owner else None,
        "trackCount": trackCount,
        "durationSeconds": durationSeconds,
        "coverUrls": covers or [],
        "createdAt": _iso(playlist.get("created_at")),
        "updatedAt": _iso(playlist.get("updated_at")),
    }


def _iso(value) -> Optional[str]:
    if value is None:
        return None
    return value.isoformat()


async def listPlaylists(conn, listener: Listener) -> Dict[str, List[Dict[str, Any]]]:
    """The profile's own playlists and those other users share with this user."""
    rows = await conn.fetch(
        f"""
        {_PLAYLIST_SELECT}
        WHERE (p.profile_id = $1 AND p.user_id = $2)
           OR (p.visibility <> 'private' AND NOT (p.profile_id = $1)
               AND (p.user_id = $2 OR NOT EXISTS (SELECT 1 FROM playlist_shares s WHERE s.playlist_id = p.id)
                    OR EXISTS (SELECT 1 FROM playlist_shares s WHERE s.playlist_id = p.id AND s.user_id = $2)))
        ORDER BY p.updated_at DESC, p.id DESC
        """,
        listener.profileId,
        listener.userId,
    )
    playlists = []
    for row in rows:
        playlist = dict(row)
        playlist["shared_with"] = list(playlist["shared_with"] or [])
        playlists.append(playlist)
    summaries = await _summaries(conn, listener, playlists)
    return {
        "own": [entry for entry in summaries if entry["isOwner"]],
        "shared": [entry for entry in summaries if not entry["isOwner"]],
    }


# Changing


def _cleanName(name: Optional[str]) -> str:
    text = (name or "").strip()
    if not text:
        raise PlaylistError("A playlist needs a name.")
    return text[:NAME_MAX_LENGTH]


def _smartFields(rules: Any, sort: Optional[str], limit: Optional[int]) -> Tuple[Dict[str, Any], str, Optional[int]]:
    try:
        validated = music_rules.validateRules(rules)
    except music_rules.RuleError as error:
        raise PlaylistError(str(error))
    sort = sort or "random"
    if sort not in music_rules.SORTS:
        raise PlaylistError(f"A smart playlist sorts by one of {', '.join(music_rules.SORTS)}.")
    if limit is not None and not 1 <= limit <= music_rules.MAX_TRACK_LIMIT:
        raise PlaylistError(f"A smart playlist holds from 1 to {music_rules.MAX_TRACK_LIMIT} tracks.")
    return validated, sort, limit


async def _validUsers(conn, userIds: Sequence[int], ownerId: int) -> List[int]:
    wanted = sorted({int(userId) for userId in userIds if int(userId) != ownerId})
    if not wanted:
        return []
    found = await conn.fetch("SELECT id FROM users WHERE id = ANY($1::int[])", wanted)
    if len(found) != len(wanted):
        raise PlaylistError("A user to share with does not exist.")
    return wanted


async def _replaceShares(conn, playlistId: int, userIds: List[int]) -> None:
    await conn.execute("DELETE FROM playlist_shares WHERE playlist_id = $1", playlistId)
    if userIds:
        await conn.execute(
            "INSERT INTO playlist_shares (playlist_id, user_id) SELECT $1, unnest($2::int[])", playlistId, userIds
        )


async def createPlaylist(
    conn,
    listener: Listener,
    name: str,
    description: Optional[str] = None,
    kind: str = "manual",
    visibility: str = "private",
    rules: Any = None,
    sort: Optional[str] = None,
    limit: Optional[int] = None,
    trackIds: Sequence[int] = (),
    sharedWith: Sequence[int] = (),
) -> Dict[str, Any]:
    if kind not in KINDS:
        raise PlaylistError(f"A playlist is one of {', '.join(KINDS)}.")
    if visibility not in VISIBILITIES:
        raise PlaylistError(f"Visibility is one of {', '.join(VISIBILITIES)}.")
    if kind == "smart" and visibility == "collaborative":
        raise PlaylistError("A smart playlist can be shared, its rules stay with the owner.")
    storedRules, storedSort, storedLimit = None, None, None
    if kind == "smart":
        storedRules, storedSort, storedLimit = _smartFields(rules, sort, limit)
    shares = await _validUsers(conn, sharedWith, listener.userId)
    async with conn.transaction():
        playlistId = await conn.fetchval(
            """
            INSERT INTO playlists (user_id, profile_id, name, description, kind, visibility, rules, sort, track_limit)
            VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8, $9) RETURNING id
            """,
            listener.userId,
            listener.profileId,
            _cleanName(name),
            (description or "").strip() or None,
            kind,
            visibility,
            storedRules,
            storedSort,
            storedLimit,
        )
        await _replaceShares(conn, playlistId, shares)
        if kind == "manual" and trackIds:
            await addTracks(conn, playlistId, listener, list(trackIds), skipDuplicates=False)
    return await loadPlaylist(conn, playlistId)


async def updatePlaylist(conn, playlistId: int, listener: Listener, changes: Dict[str, Any]) -> Dict[str, Any]:
    """Apply the fields present in changes. Only the owner may call this."""
    playlist = await ownedPlaylist(conn, playlistId, listener)
    assignments: Dict[str, Any] = {}
    if "name" in changes:
        assignments["name"] = _cleanName(changes["name"])
    if "description" in changes:
        assignments["description"] = (changes["description"] or "").strip() or None
    if "visibility" in changes:
        if changes["visibility"] not in VISIBILITIES:
            raise PlaylistError(f"Visibility is one of {', '.join(VISIBILITIES)}.")
        if playlist["kind"] == "smart" and changes["visibility"] == "collaborative":
            raise PlaylistError("A smart playlist can be shared, its rules stay with the owner.")
        assignments["visibility"] = changes["visibility"]
    if playlist["kind"] == "smart" and any(key in changes for key in ("rules", "sort", "limit")):
        rules, sort, limit = _smartFields(
            changes.get("rules", playlist["rules"]),
            changes.get("sort", playlist["sort"]),
            changes.get("limit", playlist["track_limit"]),
        )
        assignments.update({"rules": rules, "sort": sort, "track_limit": limit})
    elif any(changes.get(key) is not None for key in ("rules", "sort", "limit")):
        raise PlaylistError("Only a smart playlist has rules.")
    async with conn.transaction():
        if assignments:
            columns = list(assignments)
            sets = ", ".join(
                f"{column} = ${index + 2}{'::jsonb' if column == 'rules' else ''}"
                for index, column in enumerate(columns)
            )
            await conn.execute(
                f"UPDATE playlists SET {sets}, updated_at = now() WHERE id = $1",
                playlistId,
                *(assignments[column] for column in columns),
            )
        if "sharedWith" in changes and changes["sharedWith"] is not None:
            await _replaceShares(conn, playlistId, await _validUsers(conn, changes["sharedWith"], listener.userId))
            await conn.execute("UPDATE playlists SET updated_at = now() WHERE id = $1", playlistId)
    return await loadPlaylist(conn, playlistId)


async def deletePlaylist(conn, playlistId: int, listener: Listener) -> None:
    await ownedPlaylist(conn, playlistId, listener)
    await conn.execute("DELETE FROM playlists WHERE id = $1", playlistId)


async def _touch(conn, playlistId: int) -> None:
    await conn.execute("UPDATE playlists SET updated_at = now() WHERE id = $1", playlistId)


async def addTracks(
    conn, playlistId: int, listener: Listener, trackIds: List[int], skipDuplicates: bool = True
) -> Dict[str, int]:
    """
    Append tracks in the given order. Tracks that do not exist or that the profile may not
    see are left out, and with skipDuplicates so are tracks already in the playlist.
    """
    wanted = list(dict.fromkeys(int(trackId) for trackId in trackIds))
    visible = await music_listening.tracksInOrder(conn, listener.profile, wanted)
    ids = [card["id"] for card in visible]
    if skipDuplicates and ids:
        present = {
            row["track_id"]
            for row in await conn.fetch(
                "SELECT track_id FROM playlist_tracks WHERE playlist_id = $1 AND track_id = ANY($2::int[])",
                playlistId,
                ids,
            )
        }
        ids = [trackId for trackId in ids if trackId not in present]
    count = await conn.fetchval("SELECT count(*) FROM playlist_tracks WHERE playlist_id = $1", playlistId)
    if count + len(ids) > MAX_TRACKS:
        raise PlaylistError(f"A playlist holds at most {MAX_TRACKS} tracks.")
    if ids:
        start = await conn.fetchval(
            "SELECT COALESCE(max(position), -1) + 1 FROM playlist_tracks WHERE playlist_id = $1", playlistId
        )
        await conn.execute(
            """
            INSERT INTO playlist_tracks (playlist_id, track_id, position, added_by)
            SELECT $1, ids.id, $2 + ids.ordinality - 1, $3 FROM unnest($4::int[]) WITH ORDINALITY AS ids(id, ordinality)
            """,
            playlistId,
            start,
            listener.userId,
            ids,
        )
        await _touch(conn, playlistId)
    return {"added": len(ids), "skipped": len(wanted) - len(ids)}


async def trackIdsFrom(conn, listener: Listener, source: Dict[str, Any]) -> List[int]:
    """Track ids of an add request naming trackIds, an albumId, an artistId or another playlistId."""
    if source.get("trackIds"):
        return [int(trackId) for trackId in source["trackIds"]]
    order = "t.disk_number NULLS FIRST, t.track_position NULLS FIRST, t.id"
    if source.get("albumId") is not None:
        rows = await conn.fetch(
            f"SELECT t.id FROM tracks t WHERE t.album_id = $1 AND t.has_file ORDER BY {order}", source["albumId"]
        )
        return [row["id"] for row in rows]
    if source.get("artistId") is not None:
        rows = await conn.fetch(
            f"""
            SELECT t.id FROM tracks t JOIN albums al ON al.id = t.album_id
            WHERE al.artist_id = $1 AND t.has_file ORDER BY al.release_date NULLS LAST, al.id, {order}
            """,
            source["artistId"],
        )
        return [row["id"] for row in rows]
    if source.get("playlistId") is not None:
        cards = await playlistTracks(conn, await viewablePlaylist(conn, source["playlistId"], listener), listener)
        return [entry["track"]["id"] if "track" in entry else entry["id"] for entry in cards["tracks"]]
    raise PlaylistError("Name trackIds, an albumId, an artistId or a playlistId to add.")


async def removeEntries(conn, playlistId: int, entryIds: List[int]) -> int:
    async with conn.transaction():
        removed = await conn.fetch(
            "DELETE FROM playlist_tracks WHERE playlist_id = $1 AND id = ANY($2::int[]) RETURNING id",
            playlistId,
            list(entryIds),
        )
        await _renumber(conn, playlistId)
        await _touch(conn, playlistId)
    return len(removed)


async def _renumber(conn, playlistId: int) -> None:
    await conn.execute(
        """
        UPDATE playlist_tracks pt SET position = ordered.newPosition
        FROM (SELECT id, row_number() OVER (ORDER BY position, id) - 1 AS newPosition
              FROM playlist_tracks WHERE playlist_id = $1) ordered
        WHERE pt.id = ordered.id AND pt.position <> ordered.newPosition
        """,
        playlistId,
    )


async def reorder(conn, playlistId: int, entryIds: List[int]) -> None:
    """Put the entries in the given order. The list must name every entry of the playlist once."""
    present = [
        row["id"] for row in await conn.fetch("SELECT id FROM playlist_tracks WHERE playlist_id = $1", playlistId)
    ]
    if len(entryIds) != len(set(entryIds)) or set(entryIds) != set(present):
        raise PlaylistError("The new order must name every entry of the playlist once.", 409)
    async with conn.transaction():
        await conn.execute(
            """
            UPDATE playlist_tracks pt SET position = ids.ordinality - 1
            FROM unnest($2::int[]) WITH ORDINALITY AS ids(id, ordinality)
            WHERE pt.id = ids.id AND pt.playlist_id = $1
            """,
            playlistId,
            list(entryIds),
        )
        await _touch(conn, playlistId)


async def moveEntry(conn, playlistId: int, entryId: int, toIndex: int) -> None:
    """Move one entry to a zero based index, shifting the entries between."""
    order = [
        row["id"]
        for row in await conn.fetch(
            "SELECT id FROM playlist_tracks WHERE playlist_id = $1 ORDER BY position, id", playlistId
        )
    ]
    if entryId not in order:
        raise PlaylistError("That entry is not in the playlist.", 404)
    order.remove(entryId)
    order.insert(max(0, min(toIndex, len(order))), entryId)
    await reorder(conn, playlistId, order)


# Tracks


def smartSeed(playlistId: int, profileId: int, today: date) -> str:
    return f"{playlistId}-{profileId}-{today.isoformat()}"


async def smartTracks(
    conn,
    listener: Listener,
    rules: Dict[str, Any],
    sort: str,
    limit: Optional[int],
    now: datetime,
    seed: str,
) -> Tuple[List[Dict[str, Any]], int]:
    params: List[Any] = []
    condition = music_rules.compileRules(rules, params, now) + " AND t.has_file"
    total = await music_listening.countTracks(conn, listener.profile, condition, params)
    cards = await music_listening.trackCards(
        conn,
        listener.profile,
        condition,
        params,
        orderBy=music_rules.orderFor(sort, seed),
        limit=min(limit or DEFAULT_SMART_LIMIT, music_rules.MAX_TRACK_LIMIT),
    )
    return cards, min(total, limit) if limit else total


async def playlistTracks(
    conn, playlist: Dict[str, Any], listener: Listener, now: Optional[datetime] = None, today: Optional[date] = None
) -> Dict[str, Any]:
    """
    The tracks of a playlist for the listener. A manual playlist returns entries of
    {entryId, position, addedAt, addedBy, track}, a smart one returns track cards. Tracks the
    profile may not see are left out.
    """
    from app.core.clock import utcNowNaive

    if playlist["kind"] == "smart":
        cards, total = await smartTracks(
            conn,
            listener,
            playlist["rules"],
            playlist.get("sort") or "random",
            playlist.get("track_limit"),
            now or utcNowNaive(),
            smartSeed(playlist["id"], listener.profileId, today or date.today()),
        )
        return {"tracks": cards, "total": total}
    entries = await conn.fetch(
        "SELECT id, track_id, position, added_by, added_at FROM playlist_tracks WHERE playlist_id = $1 "
        "ORDER BY position, id",
        playlist["id"],
    )
    cards = await music_listening.tracksInOrder(
        conn, listener.profile, list(dict.fromkeys(entry["track_id"] for entry in entries))
    )
    byId = {card["id"]: card for card in cards}
    result = [
        {
            "entryId": entry["id"],
            "position": entry["position"],
            "addedAt": _iso(entry["added_at"]),
            "addedBy": entry["added_by"],
            "track": byId[entry["track_id"]],
        }
        for entry in entries
        if entry["track_id"] in byId
    ]
    return {"tracks": result, "total": len(result)}


# M3U


@dataclass
class M3uEntry:
    path: str
    title: Optional[str] = None
    artist: Optional[str] = None
    duration: Optional[int] = None
    line: int = 0
    matched: Optional[int] = field(default=None)


_EXTINF = re.compile(r"^#EXTINF:\s*(-?\d+(?:\.\d+)?)?[^,]*,(.*)$", re.IGNORECASE)


def decodePlaylist(raw: bytes) -> str:
    """M3U8 is UTF-8. A plain M3U that is not valid UTF-8 is read as Latin-1."""
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _splitArtistTitle(text: str) -> Tuple[Optional[str], Optional[str]]:
    text = text.strip()
    if " - " in text:
        artist, title = text.split(" - ", 1)
        return artist.strip() or None, title.strip() or None
    return None, text or None


def parseM3u(text: str) -> List[M3uEntry]:
    """The entries of an M3U or M3U8 playlist, with the #EXTINF artist, title and length before each path."""
    entries: List[M3uEntry] = []
    pending: Dict[str, Any] = {}
    for number, rawLine in enumerate(text.splitlines(), start=1):
        line = rawLine.strip()
        if not line:
            continue
        match = _EXTINF.match(line)
        if match:
            artist, title = _splitArtistTitle(match.group(2))
            duration = int(float(match.group(1))) if match.group(1) else None
            pending = {"artist": artist, "title": title, "duration": duration if duration and duration > 0 else None}
            continue
        if line.startswith("#"):
            continue
        entries.append(M3uEntry(path=line, line=number, **pending))
        pending = {}
    return entries


def _normalizedPath(path: str) -> str:
    if path.lower().startswith("file://"):
        from urllib.parse import unquote, urlsplit

        path = unquote(urlsplit(path).path)
        if re.match(r"^/[A-Za-z]:/", path):
            path = path[1:]
    return path.replace("\\", "/")


def _pathTail(path: str, parts: int) -> str:
    segments = [segment for segment in _normalizedPath(path).split("/") if segment]
    return "/".join(segments[-parts:]).lower()


def _fold(text: Optional[str]) -> str:
    return re.sub(r"[^0-9a-z]+", " ", (text or "").lower()).strip()


def _fromFileName(path: str) -> Tuple[Optional[str], Optional[str]]:
    """Artist and title from a file name such as 03 - Artist - Title.flac."""
    stem = os.path.splitext(_normalizedPath(path).rsplit("/", 1)[-1])[0]
    stem = re.sub(r"^\s*\d{1,3}\s*[-.]\s*", "", stem)
    return _splitArtistTitle(stem)


async def matchEntries(conn, entries: List[M3uEntry]) -> None:
    """Set matched on each entry that names a library track with a file."""
    if not entries:
        return
    rows = await conn.fetch(
        "SELECT id, file_path, title, artist_name FROM tracks WHERE has_file AND file_path IS NOT NULL"
    )
    byPath = {row["file_path"].replace("\\", "/"): row["id"] for row in rows}
    tails: Dict[int, Dict[str, int]] = {3: {}, 2: {}, 1: {}}
    byArtistTitle: Dict[Tuple[str, str], int] = {}
    byTitle: Dict[str, List[int]] = {}
    for row in rows:
        for parts in tails:
            tails[parts].setdefault(_pathTail(row["file_path"], parts), row["id"])
        byArtistTitle.setdefault((_fold(row["artist_name"]), _fold(row["title"])), row["id"])
        byTitle.setdefault(_fold(row["title"]), []).append(row["id"])
    for entry in entries:
        path = _normalizedPath(entry.path)
        matched = byPath.get(path)
        for parts in (3, 2, 1):
            if matched is None:
                matched = tails[parts].get(_pathTail(path, parts))
        artist, title = entry.artist, entry.title
        if matched is None and not title:
            artist, title = _fromFileName(path)
        if matched is None and title:
            matched = byArtistTitle.get((_fold(artist), _fold(title)))
            if matched is None and not artist and len(byTitle.get(_fold(title), [])) == 1:
                matched = byTitle[_fold(title)][0]
        entry.matched = matched


async def importM3u(conn, listener: Listener, name: str, raw: bytes, visibility: str = "private") -> Dict[str, Any]:
    """Create a manual playlist from M3U or M3U8 content. Returns the playlist and the unmatched entries."""
    if len(raw) > MAX_IMPORT_BYTES:
        raise PlaylistError("The playlist file is too large.", 413)
    entries = parseM3u(decodePlaylist(raw))
    if not entries:
        raise PlaylistError("The file holds no playlist entries.")
    await matchEntries(conn, entries)
    trackIds = [entry.matched for entry in entries if entry.matched is not None]
    playlist = await createPlaylist(conn, listener, name, visibility=visibility)
    added = (
        await addTracks(conn, playlist["id"], listener, trackIds, skipDuplicates=False) if trackIds else {"added": 0}
    )
    return {
        "playlist": summary(await loadPlaylist(conn, playlist["id"]), listener, trackCount=added["added"]),
        "matched": sum(1 for entry in entries if entry.matched is not None),
        "unmatched": [
            {"line": entry.line, "path": entry.path, "artist": entry.artist, "title": entry.title}
            for entry in entries
            if entry.matched is None
        ],
    }


def _extinfText(text: Optional[str]) -> str:
    return (text or "").replace("\r", " ").replace("\n", " ").replace(",", " ").strip()


async def musicRoots(conn) -> List[str]:
    rows = await conn.fetch(
        "SELECT root_path FROM root_folders WHERE media_type = 'music' ORDER BY length(root_path) DESC"
    )
    return [row["root_path"].rstrip("/") for row in rows if row["root_path"]]


def relativePath(path: str, roots: List[str]) -> str:
    """The path relative to the music root folder holding it, or the path itself outside every root."""
    for root in roots:
        if path.startswith(root + "/"):
            return path[len(root) + 1 :]
    return path


async def exportM3u(conn, playlist: Dict[str, Any], listener: Listener, relative: bool = False) -> str:
    """The playlist as M3U8 text with an #EXTINF line before each track's path. Tracks without a file are left out."""
    content = await playlistTracks(conn, playlist, listener)
    cards = [entry["track"] if "track" in entry else entry for entry in content["tracks"]]
    paths = {
        row["id"]: row["file_path"]
        for row in await conn.fetch(
            "SELECT id, file_path FROM tracks WHERE id = ANY($1::int[]) AND has_file AND file_path IS NOT NULL",
            [card["id"] for card in cards],
        )
    }
    roots = await musicRoots(conn) if relative else []
    lines = ["#EXTM3U", f"#PLAYLIST:{_extinfText(playlist['name'])}"]
    for card in cards:
        path = paths.get(card["id"])
        if not path:
            continue
        seconds = int(card.get("durationSeconds") or -1)
        label = " - ".join(part for part in (_extinfText(card.get("artistName")), _extinfText(card["title"])) if part)
        lines.append(f"#EXTINF:{seconds},{label}")
        lines.append(relativePath(path, roots) if relative else path)
    return "\n".join(lines) + "\n"
