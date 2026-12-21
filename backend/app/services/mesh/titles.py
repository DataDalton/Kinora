"""
Shared title matches between the members of an invite mesh.

Some release names do not carry the words of the title they hold, such as a release named by
its original title or a fansub group's own name for a series. When a user matches such a
release to a library title by hand, by resolving it in the import queue or by downloading it
from an interactive search for that title, and Kinora's own matcher would not have matched
the name, this instance publishes one title.match record per mesh with the info hash, a digest
of the normalized release name, the item as the mesh names it and the season and episode.
It tells members what this instance downloaded, so the share switch is off by default.

Receivers count distinct other members per torrent, or per name digest for a copy of the same
release under another hash, and item. A match counts once at least MIN_MEMBERS members agree
on one item and more members agree on it than on any other. It is only a hint for names the
local matcher could not match. A release whose name matches the item locally is accepted as
before, and a release whose name the local matcher confidently matches to another library
item is never moved by a hint. The season, episode and year checks still apply.
"""

import dataclasses
import hashlib
import logging
from typing import Any, Dict, Iterable, Optional, Tuple

import asyncpg

from app.services import media_types
from app.services.mesh import insight, records, reports
from app.services.mesh.records import Record

logger = logging.getLogger("kinora.mesh")

KIND = "title.match"
NAME_CONTEXT = "kinora-title|v1|"


def nameDigest(name: Optional[str]) -> Optional[str]:
    """The digest of a normalized release name that a title.match record carries."""
    from app.services.release_matching import normalize

    normalized = normalize(name)
    if not normalized:
        return None
    return hashlib.sha256((NAME_CONTEXT + normalized).encode("utf-8")).hexdigest()


async def _isUnusual(conn: asyncpg.Connection, releaseName: str, mediaType: str, mediaId: int) -> bool:
    """Whether the local matcher would not match the name to the item by its titles."""
    from app.services import release_matching
    from app.services.automation.search_engine import _load_match_target

    target = await _load_match_target(conn, mediaType, mediaId, "")
    if target is None or not target.titles:
        return False
    return not release_matching.anyTitleMatches(releaseName, target.titles)


async def noteMatch(
    conn: asyncpg.Connection,
    infoHash: Optional[str],
    releaseName: Optional[str],
    mediaType: Optional[str],
    mediaId: Optional[int],
    season: Optional[int] = None,
    episode: Optional[int] = None,
    identity: Any = None,
) -> int:
    """Share a match the user made by hand for a name the local matcher would not match. Never raises."""
    try:
        infoHash = (infoHash or "").lower()
        if mediaType not in ("movie", "show", "anime") or not mediaId or not records.isInfoHash(infoHash):
            return 0
        if not releaseName or not await insight.sharingOn(conn, KIND):
            return 0
        from app.services.mesh import convergence

        key = await convergence.mediaKey(conn, mediaType, mediaId)
        digest = nameDigest(releaseName)
        if key is None or digest is None or not await _isUnusual(conn, releaseName, mediaType, mediaId):
            return 0
        series = mediaType in ("show", "anime")
        seasonValue = season if series and isinstance(season, int) and 0 <= season <= records.MAX_SEASON else None
        episodeValue = (
            episode
            if seasonValue is not None and isinstance(episode, int) and 0 <= episode <= records.MAX_EPISODE
            else None
        )
        body = {"info_hash": infoHash, "name": digest, "media": key, "season": seasonValue, "episode": episodeValue}
        identity = identity or await insight.loadIdentity(conn)
        return await insight.publish(conn, identity, KIND, body)
    except Exception as e:
        logger.warning(f"Could not share the title match of torrent {(infoHash or '')[:8]}. {e}")
        return 0


# Receiving


async def applyRecord(conn: asyncpg.Connection, meshId: int, record: Record) -> None:
    body = record.body
    created, seq, expires = insight.recordTimes(record)
    await conn.execute(
        """
        INSERT INTO mesh_title_matches
            (mesh_id, author_key, info_hash, name_digest, media_key, season, episode,
             record_created_at, record_seq, expires_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
        ON CONFLICT (mesh_id, author_key, info_hash) DO UPDATE SET
            name_digest = EXCLUDED.name_digest, media_key = EXCLUDED.media_key, season = EXCLUDED.season,
            episode = EXCLUDED.episode, record_created_at = EXCLUDED.record_created_at,
            record_seq = EXCLUDED.record_seq, expires_at = EXCLUDED.expires_at
        WHERE (mesh_title_matches.record_created_at, mesh_title_matches.record_seq)
              < (EXCLUDED.record_created_at, EXCLUDED.record_seq)
        """,
        meshId,
        record.author,
        body["info_hash"],
        body["name"],
        body["media"],
        body["season"],
        body["episode"],
        created,
        seq,
        expires,
    )


def describe(record: Record, received: bool) -> str:
    body = record.body
    short = body["info_hash"][:8]
    if received:
        return f"A member matched torrent {short} to {body['media']} by hand"
    return f"Shared that torrent {short} was matched to {body['media']} by hand"


# Lookups


def _agreed(counts: Dict[str, int]) -> Optional[Tuple[str, int]]:
    ranked = sorted(counts.items(), key=lambda item: item[1], reverse=True)
    if not ranked:
        return None
    key, n = ranked[0]
    if n >= insight.MIN_MEMBERS and (len(ranked) == 1 or ranked[1][1] < n):
        return key, n
    return None


async def lookup(
    conn: asyncpg.Connection, infoHashes: Iterable[Optional[str]], names: Iterable[Optional[str]] = ()
) -> Dict[str, Dict[str, Tuple[str, int]]]:
    """
    The item other members agree a torrent or a release name was matched to, with how many
    agree, as {"hashes": {hash: (media key, members)}, "names": {digest: (media key, members)}}.
    Empty while the use switch is off.
    """
    hashes = sorted({h.lower() for h in infoHashes if isinstance(h, str) and records.isInfoHash(h.lower())})
    digests = sorted({d for d in names if isinstance(d, str) and len(d) == 64})
    result: Dict[str, Dict[str, Tuple[str, int]]] = {"hashes": {}, "names": {}}
    if not hashes and not digests:
        return result
    settings = await reports.featureSettings(conn)
    if not reports.featureOn(settings, KIND, use=True):
        return result
    rows = await conn.fetch(
        f"""
        SELECT r.info_hash, r.name_digest, r.media_key, r.author_key
        FROM mesh_title_matches r {insight.ACTIVE_JOIN}
        WHERE (r.info_hash = ANY($1::text[]) OR r.name_digest = ANY($3::text[])) AND {insight.ACTIVE_WHERE}
        """,
        hashes,
        settings.get("public_key"),
        digests,
    )
    for space, column, wanted in (("hashes", "info_hash", set(hashes)), ("names", "name_digest", set(digests))):
        members: Dict[str, Dict[str, set]] = {}
        for row in rows:
            if row[column] in wanted:
                members.setdefault(row[column], {}).setdefault(row["media_key"], set()).add(row["author_key"])
        for subject, byKey in members.items():
            agreed = _agreed({key: len(authors) for key, authors in byKey.items()})
            if agreed:
                result[space][subject] = agreed
    return result


def matchFor(release: Any, found: Dict[str, Dict[str, Tuple[str, int]]]) -> Optional[Tuple[str, int]]:
    """The agreed item for a release, by its hash first and then by its name."""
    byHash = found.get("hashes", {}).get((getattr(release, "info_hash", None) or "").lower())
    if byHash:
        return byHash
    digest = nameDigest(getattr(release, "title", None))
    return found.get("names", {}).get(digest) if digest else None


def annotate(releases: Iterable[Any], found: Dict[str, Dict[str, Tuple[str, int]]]) -> None:
    """Attach each release's agreed item to its raw data, for hintMatches."""
    for release in releases:
        match = matchFor(release, found)
        raw = release.raw_data if isinstance(getattr(release, "raw_data", None), dict) else {}
        if match:
            release.raw_data = {**raw, "mesh_title_match": {"media": match[0], "members": match[1]}}
        elif "mesh_title_match" in raw:
            release.raw_data = {k: v for k, v in raw.items() if k != "mesh_title_match"}


# Media types whose libraries are searched for a confident local match to another item.
_LIBRARY = (media_types.MOVIE, media_types.SHOW, media_types.ANIME)


def _confidentTitle(releaseTitle: str, itemTitle: str) -> bool:
    """Whether a release name matches a library title well enough that a hint must not move it elsewhere."""
    from app.services import release_matching

    words = release_matching.significantWords(itemTitle)
    if not words or not release_matching.titleMatches(releaseTitle, itemTitle):
        return False
    return len(words) >= 2 or release_matching.normalize(releaseTitle).startswith(
        release_matching.normalize(itemTitle) + " "
    )


async def markLocalMatches(conn: asyncpg.Connection, releases: Iterable[Any]) -> None:
    """
    Mark each release with a hint whose name the local matcher confidently matches to another
    library item, so hintMatches leaves it alone.
    """
    from app.services import release_matching

    for release in releases:
        raw = getattr(release, "raw_data", None)
        hint = raw.get("mesh_title_match") if isinstance(raw, dict) else None
        if not isinstance(hint, dict):
            continue
        words = [w for w in release_matching.significantWords(release.title or "") if len(w) >= 4][:6]
        if not words:
            continue
        patterns = [f"%{w}%" for w in words]
        for kind in _LIBRARY:
            rows = await conn.fetch(
                f"SELECT title, {kind.externalIdColumn} AS external_id FROM {kind.table} WHERE lower(title) LIKE ANY($1::text[]) LIMIT 50",
                patterns,
            )
            for row in rows:
                key = f"{kind.key}:{kind.externalSource}:{row['external_id']}"
                if key != hint.get("media") and _confidentTitle(release.title or "", row["title"] or ""):
                    hint["local_other"] = key
                    break
            if hint.get("local_other"):
                break


def hintMatches(release: Any, target: Any) -> bool:
    """
    Whether members' agreed match lets a release the local matcher did not accept count as
    the target item. Called only after the local match failed, so a release whose name
    matches the target is accepted as before. A name the local matcher confidently matches
    to another library item is never moved by a hint, see markLocalMatches, and the season,
    episode and year checks still apply.
    """
    from app.services import release_matching

    if target is None or getattr(target, "kind", None) not in ("movie", "show", "anime") or not target.mediaKey:
        return False
    raw = getattr(release, "raw_data", None)
    hint = raw.get("mesh_title_match") if isinstance(raw, dict) else None
    if not isinstance(hint, dict) or hint.get("media") != target.mediaKey or hint.get("local_other"):
        return False
    title = getattr(release, "title", None) or ""
    return release_matching.releaseMatches(title, dataclasses.replace(target, titles=[]))
