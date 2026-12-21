"""
Subtitle match facts shared between the members of an invite mesh.

Kinora gets subtitles two ways, and each one is recorded as a fact:
- subtitle files that come inside a torrent are imported beside the video. Each is named by
  the SHA-256 digest of its file, with the language from its name, and counts as bundled.
- after an import, the subtitle search task asks Subliminal's providers for missing
  languages. Each subtitle it saves is named by its provider and the provider's id for it,
  with its language and how Subliminal matched it to the video: by the video file hash, by
  release group, or by title only.

When the share switch is on, this instance publishes one subtitle.fact record per subtitle
and mesh. A record never carries subtitle text or a file, only the provider, the id or digest,
the language and the match. It tells members what this instance downloaded, so the share
switch is off by default.

Receivers count distinct other members per torrent and subtitle, and manual search shows the
subtitles members matched to a release. Kinora does not fetch a subtitle by a member's id.
"""

import asyncio
import hashlib
import logging
import os
from typing import Any, Dict, Iterable, List, Optional

import asyncpg

from app.services.languages import languageFromFileName, languageName, normalizeLanguage
from app.services.mesh import insight, records, reports
from app.services.mesh.records import Record

logger = logging.getLogger("kinora.mesh")

KIND = "subtitle.fact"

# A bundled subtitle larger than this is not read for its digest. Subtitle files are text.
MAX_SUBTITLE_BYTES = 8 * 1024 * 1024

SYNC_LABELS = {
    "hash": "matched by file hash",
    "release": "matched by release group",
    "title": "matched by title only",
    "bundled": "came with the torrent",
}
# How far a sync label ranks when several facts are shown, best first.
SYNC_RANK = {"hash": 0, "bundled": 1, "release": 2, "title": 3}


def fileDigest(path: str) -> Optional[str]:
    try:
        if os.path.getsize(path) > MAX_SUBTITLE_BYTES:
            return None
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _seriesValues(season: Any, episode: Any) -> tuple:
    seasonValue = season if isinstance(season, int) and 0 <= season <= records.MAX_SEASON else None
    episodeValue = (
        episode
        if seasonValue is not None and isinstance(episode, int) and 0 <= episode <= records.MAX_EPISODE
        else None
    )
    return seasonValue, episodeValue


def bundledBody(infoHash: str, path: str, season: Any = None, episode: Any = None) -> Optional[Dict[str, Any]]:
    """A subtitle.fact body for a subtitle file that came inside the torrent, or None when it cannot be named."""
    language = languageFromFileName(path)
    digest = fileDigest(path) if language else None
    if not records.isInfoHash((infoHash or "").lower()) or not language or not digest:
        return None
    seasonValue, episodeValue = _seriesValues(season, episode)
    return {
        "info_hash": infoHash.lower(),
        "provider": "bundled",
        "sub": None,
        "digest": digest,
        "lang": language,
        "sync": "bundled",
        "season": seasonValue,
        "episode": episodeValue,
    }


def providerBody(
    infoHash: str,
    provider: Any,
    subtitleId: Any,
    language: Any,
    matches: Iterable[str] = (),
    content: Optional[bytes] = None,
    season: Any = None,
    episode: Any = None,
) -> Optional[Dict[str, Any]]:
    """A subtitle.fact body for a subtitle a provider served, or None when a part is not one a record allows."""
    provider = str(provider or "").lower()
    subtitleId = str(subtitleId or "")
    code = normalizeLanguage(language)
    if not records.isInfoHash((infoHash or "").lower()) or provider not in records.SUBTITLE_PROVIDERS:
        return None
    if provider == "bundled" or not code or not records._SUBTITLE_ID.match(subtitleId):
        return None
    matched = set(matches or ())
    sync = "hash" if "hash" in matched else "release" if "release_group" in matched else "title"
    seasonValue, episodeValue = _seriesValues(season, episode)
    return {
        "info_hash": infoHash.lower(),
        "provider": provider,
        "sub": subtitleId,
        "digest": hashlib.sha256(content).hexdigest() if content else None,
        "lang": code,
        "sync": sync,
        "season": seasonValue,
        "episode": episodeValue,
    }


async def publishBodies(conn: asyncpg.Connection, bodies: Iterable[Optional[Dict[str, Any]]], identity: Any = None):
    """Share each subtitle fact. Returns the records written across meshes."""
    written = 0
    for body in bodies:
        if body is None:
            continue
        identity = identity or await insight.loadIdentity(conn)
        written += await insight.publish(conn, identity, KIND, body)
    return written


async def noteBundled(
    conn: asyncpg.Connection, infoHash: Optional[str], subtitles: Iterable[tuple], identity: Any = None
) -> int:
    """Share the subtitle files imported from a torrent, given as (path, season, episode). Never raises."""
    try:
        items = list(subtitles)
        if not infoHash or not items or not await insight.sharingOn(conn, KIND):
            return 0
        # Reading and hashing the files runs in a worker thread, so the event loop never waits on the disk.
        bodies = await asyncio.to_thread(lambda: [bundledBody(infoHash, *item) for item in items])
        return await publishBodies(conn, bodies, identity)
    except Exception as e:
        logger.warning(f"Could not share the subtitles of torrent {(infoHash or '')[:8]}. {e}")
        return 0


async def noteDownloaded(infoHash: Optional[str], bodies: List[Optional[Dict[str, Any]]]) -> int:
    """Share subtitles the subtitle search saved, from the worker. Opens its own connection and never raises."""
    if not infoHash or not any(bodies):
        return 0

    async def work(conn):
        if not await insight.sharingOn(conn, KIND):
            return 0
        return await publishBodies(conn, bodies)

    return await insight.withConnection(work, f"the subtitles of torrent {infoHash[:8]}")


# Receiving


async def applyRecord(conn: asyncpg.Connection, meshId: int, record: Record) -> None:
    body = record.body
    created, seq, expires = insight.recordTimes(record)
    await conn.execute(
        """
        INSERT INTO mesh_subtitle_facts
            (mesh_id, author_key, info_hash, provider, subject, subtitle_id, digest, language, sync,
             season, episode, record_created_at, record_seq, expires_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)
        ON CONFLICT (mesh_id, author_key, info_hash, provider, subject) DO UPDATE SET
            subtitle_id = EXCLUDED.subtitle_id, digest = EXCLUDED.digest, language = EXCLUDED.language,
            sync = EXCLUDED.sync, season = EXCLUDED.season, episode = EXCLUDED.episode,
            record_created_at = EXCLUDED.record_created_at, record_seq = EXCLUDED.record_seq,
            expires_at = EXCLUDED.expires_at
        WHERE (mesh_subtitle_facts.record_created_at, mesh_subtitle_facts.record_seq)
              < (EXCLUDED.record_created_at, EXCLUDED.record_seq)
        """,
        meshId,
        record.author,
        body["info_hash"],
        body["provider"],
        body["sub"] or body["digest"],
        body["sub"],
        body["digest"],
        body["lang"],
        body["sync"],
        body["season"],
        body["episode"],
        created,
        seq,
        expires,
    )


def describe(record: Record, received: bool) -> str:
    body = record.body
    short = body["info_hash"][:8]
    what = f"a {languageName(body['lang'])} subtitle from {body['provider']}, {SYNC_LABELS[body['sync']]}"
    if received:
        return f"A member matched {what} to torrent {short}"
    return f"Shared that {what} went with torrent {short}"


# Lookups

# Subtitle facts shown per release in manual search.
MAX_SHOWN = 6


async def facts(conn: asyncpg.Connection, infoHashes: Iterable[Optional[str]]) -> Dict[str, List[Dict[str, Any]]]:
    """
    Per hash, the subtitles other members matched to it, each with its language, provider,
    id or digest prefix, match and the distinct members that reported it, best matched first.
    Empty while the use switch is off.
    """
    hashes = sorted({h.lower() for h in infoHashes if isinstance(h, str) and records.isInfoHash(h.lower())})
    if not hashes:
        return {}
    settings = await reports.featureSettings(conn)
    if not reports.featureOn(settings, KIND, use=True):
        return {}
    rows = await conn.fetch(
        f"""
        SELECT r.info_hash, r.provider, r.subject, MIN(r.language) AS language, MIN(r.sync) AS sync,
               COUNT(DISTINCT r.author_key) AS members
        FROM mesh_subtitle_facts r {insight.ACTIVE_JOIN}
        WHERE r.info_hash = ANY($1::text[]) AND {insight.ACTIVE_WHERE}
        GROUP BY r.info_hash, r.provider, r.subject
        """,
        hashes,
        settings.get("public_key"),
    )
    result: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        result.setdefault(row["info_hash"], []).append(
            {
                "language": row["language"],
                "language_name": languageName(row["language"]),
                "provider": row["provider"],
                "subject": row["subject"][:12],
                "sync": row["sync"],
                "sync_label": SYNC_LABELS.get(row["sync"], row["sync"]),
                "members": row["members"],
            }
        )
    for entries in result.values():
        entries.sort(key=lambda e: (-e["members"], SYNC_RANK.get(e["sync"], 9), e["language"]))
        del entries[MAX_SHOWN:]
    return result
