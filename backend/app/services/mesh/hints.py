"""
Better-release hints from what invite mesh members imported.

A hint says that members have a release of something this instance owns that scores higher
under this instance's own profile than the file it has. Candidates come from what other
members published about a library item:
- release.confirm records with the imported outcome
- release.truth records naming the item

A candidate needs at least MIN_MEMBERS distinct members behind it, a release row this
instance can read its title from, no wrong content, failed validation or malware report,
and no dead report. It must pass the profile's hard filters, its safety template and the
title matcher like any release a search would consider. It is scored with the members'
agreed measurements where truth is in use, and the file this instance has is scored with
what Kinora measured of it, both with the profile's seeder, size and date weights left out
so only what the files hold decides.

Movies, single episodes of series and season packs are covered. A season pack, evidence
naming a season with no episode, is compared with each episode file this instance has that
the pack holds, read from its name. It is a hint only when it scores higher than every one of
them, the same rule an episode upgrade follows, and the profile's season pack preference is
left out of both scores so only what the files hold decides. A profile that avoids season
packs gets no season pack hints.

Hints are shown only. Nothing here starts a download or an upgrade, and the profile's own
upgrade rules decide whether a search ever downloads the release.

The release rows and library items of all evidence are read in one query each, the file this
instance has, the match target and the profile once per item, episode or season however many
releases name it, and the finished list is kept by usecache until a table it reads changes.
"""

import dataclasses
import logging
from typing import Any, Dict, List, Optional

import asyncpg

from app.services import media_types, release_vocab
from app.services.mesh import insight, reports, usecache

logger = logging.getLogger("kinora.mesh")

MAX_HINTS = 50

# Tables whose changes make a kept list of hints stale. releases, mesh_members and mesh_settings
# change all the time for other reasons, so usecache.MAX_SECONDS covers them.
CACHE_TABLES = (
    "mesh_release_confirmations",
    "mesh_release_truth",
    "mesh_title_matches",
    "mesh_malware_reports",
    "mesh_malware_checks",
    "mesh_dead_reports",
    "mesh_global_reports",
    "meshes",
    "mesh_join_requests",
    "movies",
    "shows",
    "anime",
    "episodes",
    "anime_episodes",
    "media_files",
    "download_history",
    "media_profiles",
)

# Media types the mesh gives upgrade hints for.
HINT_TYPES = ("movie", "show", "anime")

# ffprobe channel layouts mapped to channel counts.
LAYOUT_CHANNELS = {"7.1": 8, "6.1": 7, "5.1": 6, "5.0": 5, "4.0": 4, "quad": 4, "stereo": 2, "2.0": 2, "mono": 1}

_EVIDENCE_SQL = f"""
    SELECT r.info_hash, r.media_key, r.season, r.episode, COUNT(DISTINCT r.author_key) AS members
    FROM (
        SELECT mesh_id, author_key, info_hash, media_key, season, episode, expires_at
        FROM mesh_release_confirmations WHERE outcome = 'imported'
        UNION ALL
        SELECT mesh_id, author_key, info_hash, media_key, season, episode, expires_at
        FROM mesh_release_truth WHERE media_key IS NOT NULL
    ) r {insight.ACTIVE_JOIN}
    WHERE r.mesh_id = ANY($1::int[]) AND {insight.ACTIVE_WHERE} AND ($3::text IS NULL OR r.media_key = $3)
      AND NOT EXISTS (
          SELECT 1 FROM mesh_release_confirmations bad
          WHERE bad.info_hash = r.info_hash AND bad.outcome IN ('wrong', 'failed') AND bad.expires_at > (NOW() AT TIME ZONE 'UTC')
      )
    GROUP BY r.info_hash, r.media_key, r.season, r.episode
    HAVING COUNT(DISTINCT r.author_key) >= {insight.MIN_MEMBERS}
"""


def _neutral(profile: Any) -> Any:
    """The profile without its seeder, size and date weighting, so only what the files hold is scored."""
    return dataclasses.replace(profile, search_sort_preference="quality")


def _fileTruth(row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """What Kinora measured of a library file, in the shape truth.measuredFields reads."""
    if not row:
        return {}
    from app.services.mesh.truth import AUDIO_WORDS, VIDEO_CODECS

    measured: Dict[str, Any] = {}
    if row.get("quality"):
        measured["res"] = row["quality"]
    codec = VIDEO_CODECS.get(str(row.get("codec") or "").lower())
    if codec:
        measured["codec"] = codec
    audio = str(row.get("audio_codec") or "").lower()
    if audio in AUDIO_WORDS:
        measured["audio_codecs"] = [audio]
    channels = LAYOUT_CHANNELS.get(str(row.get("audio_channels") or "").lower())
    if channels:
        measured["channels"] = channels
    if row.get("hdr") is False:
        measured["hdr"] = "sdr"
    return measured


async def _items(conn: asyncpg.Connection, mediaKey: str) -> List[Dict[str, Any]]:
    return (await _itemsMany(conn, [mediaKey])).get(mediaKey, [])


async def _itemsMany(conn: asyncpg.Connection, mediaKeys: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    """The library items each media key names, with one query per library table."""
    numbers: Dict[str, Dict[int, str]] = {}
    for mediaKey in mediaKeys:
        kind, _source, number = mediaKey.split(":")
        if kind in HINT_TYPES and number.isdigit():
            numbers.setdefault(kind, {})[int(number)] = mediaKey
    found: Dict[str, List[Dict[str, Any]]] = {}
    for kind, byNumber in numbers.items():
        table, column = media_types.BY_KEY[kind].table, media_types.BY_KEY[kind].externalIdColumn
        rows = await conn.fetch(
            (
                f"SELECT id, title, media_profile_id, has_file, file_path, file_size, {column} AS external_id "
                f"FROM {table} WHERE {column} = ANY($1::int[]) ORDER BY id"
                if kind == "movie"
                else f"SELECT id, title, media_profile_id, TRUE AS has_file, NULL AS file_path, "
                f"NULL::bigint AS file_size, {column} AS external_id FROM {table} WHERE {column} = ANY($1::int[]) "
                "ORDER BY id"
            ),
            sorted(byNumber),
        )
        for row in rows:
            item = dict(row)
            mediaKey = byNumber[item.pop("external_id")]
            found.setdefault(mediaKey, []).append(item | {"media_type": kind})
    return found


async def _profile(conn: asyncpg.Connection, profileId: Optional[int], cache: Dict[int, Any]) -> Any:
    from app.services.media_profile import MediaProfile

    if not profileId:
        return None
    if profileId not in cache:
        row = await conn.fetchrow("SELECT * FROM media_profiles WHERE id = $1", profileId)
        cache[profileId] = MediaProfile.from_row(dict(row)) if row else None
    return cache[profileId]


async def _currentFile(conn: asyncpg.Connection, item: Dict[str, Any], season, episode) -> Optional[Dict[str, Any]]:
    """The file this instance has for the item or episode, with its name, size, measurements and download hash."""
    mediaType = item["media_type"]
    if mediaType == "movie":
        if not item["has_file"] or not item["file_path"]:
            return None
        path, size = item["file_path"], item["file_size"]
        historyFilter, historyArgs = "", []
    else:
        if season is None or episode is None:
            return None
        table, parent = media_types.episodeRow(mediaType)
        row = await conn.fetchrow(
            f"SELECT id, file_path, file_size FROM {table} WHERE {parent} = $1 AND season_number = $2 "
            "AND episode_number = $3 AND has_file AND file_path IS NOT NULL",
            item["id"],
            season,
            episode,
        )
        if not row:
            return None
        path, size = row["file_path"], row["file_size"]
        historyFilter, historyArgs = " AND (episode_id IS NULL OR episode_id = $3)", [row["id"]]
    measured = await conn.fetchrow("SELECT * FROM media_files WHERE file_path = $1", path)
    history = await conn.fetchrow(
        "SELECT torrent_hash, torrent_title FROM download_history WHERE media_type = $1 AND media_id = $2 "
        f"AND status = 'completed'{historyFilter} ORDER BY COALESCE(completed_at, created_at) DESC LIMIT 1",
        mediaType,
        item["id"],
        *historyArgs,
    )
    import os

    return {
        "path": path,
        "size": size,
        "title": (history["torrent_title"] if history else None) or os.path.basename(path),
        "hash": (history["torrent_hash"] or "").lower() if history else None,
        "measured": _fileTruth(dict(measured) if measured else None),
        "quality": (measured["quality"] if measured else None),
    }


async def _seasonFiles(conn: asyncpg.Connection, item: Dict[str, Any], season: int) -> List[Dict[str, Any]]:
    """The episode files this instance has in one season of a series, each as _currentFile gives it with its episode."""
    mediaType = item["media_type"]
    episodeRow = media_types.episodeRow(mediaType)
    if episodeRow is None:
        return []
    table, parent = episodeRow
    seasonColumn, episodeColumn = (
        ("COALESCE(season_number, 1)", "COALESCE(season_episode, episode_number)")
        if mediaType == "anime"
        else ("season_number", "episode_number")
    )
    rows = await conn.fetch(
        f"SELECT {episodeColumn} AS episode FROM {table} WHERE {parent} = $1 AND {seasonColumn} = $2 "
        f"AND has_file AND file_path IS NOT NULL ORDER BY {episodeColumn}",
        item["id"],
        season,
    )
    files = []
    for row in rows:
        current = await _currentFile(conn, item, season, row["episode"])
        if current is not None:
            files.append(current | {"season": season, "episode": row["episode"]})
    return files


async def computeHints(
    conn: asyncpg.Connection, mediaType: Optional[str] = None, mediaId: Optional[int] = None, limit: int = MAX_HINTS
) -> List[Dict[str, Any]]:
    """
    The better releases members have for library items, best gain first. With an item given,
    only that item's hints. Empty while the mesh or the feature is off. Reads only.
    """
    meshIds = await reports.useChoiceMeshes(conn, "hints")
    if not meshIds:
        return []
    hints = await usecache.cached(
        conn,
        ("hints", tuple(meshIds), mediaType, mediaId, limit),
        CACHE_TABLES,
        lambda: _computeHints(conn, meshIds, mediaType, mediaId, limit),
    )
    return [dict(h) for h in hints]


async def _computeHints(
    conn: asyncpg.Connection, meshIds: List[int], mediaType: Optional[str], mediaId: Optional[int], limit: int
) -> List[Dict[str, Any]]:
    from app.services import release_index, release_matching, release_trust
    from app.services.automation.search_engine import _load_match_target
    from app.services.media_profile import media_profile_service as scorer
    from app.services.mesh import convergence, titles, truth

    wanted = None
    if mediaType is not None:
        wanted = await convergence.mediaKey(conn, mediaType, mediaId)
        if wanted is None:
            return []
    selfKey = await conn.fetchval("SELECT public_key FROM mesh_settings WHERE id = 1")
    evidence = await conn.fetch(_EVIDENCE_SQL, meshIds, selfKey, wanted)
    if not evidence:
        return []
    hashes = sorted({r["info_hash"] for r in evidence})
    flags = await reports.releaseFlags(conn, hashes)
    measured = await truth.consensus(conn, hashes)
    matched = await titles.lookup(conn, hashes)
    releaseRows = {
        r["info_hash"]: r
        for r in await conn.fetch(
            "SELECT DISTINCT ON (info_hash) * FROM releases WHERE info_hash = ANY($1::text[]) "
            "ORDER BY info_hash, mesh_origin_key NULLS FIRST",
            hashes,
        )
    }
    itemsByKey = await _itemsMany(conn, sorted({r["media_key"] for r in evidence}))
    profiles: Dict[int, Any] = {}
    currentFiles: Dict[tuple, Any] = {}
    targets: Dict[tuple, Any] = {}

    async def loadTarget(connection, kind, itemId, query, episodeTarget):
        # The target of a season pack depends on the files it is compared with, so only the others are kept.
        if episodeTarget and "library" in episodeTarget:
            return await _load_match_target(connection, kind, itemId, query, episodeTarget)
        key = (kind, itemId, query, (episodeTarget or {}).get("season"), (episodeTarget or {}).get("episode"))
        if key not in targets:
            targets[key] = await _load_match_target(connection, kind, itemId, query, episodeTarget)
        return targets[key]

    hints: List[Dict[str, Any]] = []
    for row in evidence:
        if flags.get(row["info_hash"]):
            continue
        release = releaseRows.get(row["info_hash"])
        if not release or release["private_torrent"]:
            continue
        for item in itemsByKey.get(row["media_key"], []):
            if mediaId is not None and item["id"] != mediaId:
                continue
            profile = await _profile(conn, item["media_profile_id"], profiles)
            if profile is None:
                continue
            if _isSeasonPack(item, row):
                key = ("season", item["media_type"], item["id"], row["season"])
                if key not in currentFiles:
                    currentFiles[key] = await _seasonFiles(conn, item, row["season"])
                current = currentFiles[key]
                if not current or any(f["hash"] == row["info_hash"] for f in current):
                    continue
            else:
                key = ("file", item["media_type"], item["id"], row["season"], row["episode"])
                if key not in currentFiles:
                    currentFiles[key] = await _currentFile(conn, item, row["season"], row["episode"])
                current = currentFiles[key]
                if current is None or current["hash"] == row["info_hash"]:
                    continue
            hint = await _compare(
                conn,
                item,
                row,
                dict(release),
                profile,
                current,
                measured,
                matched,
                scorer,
                release_index,
                release_matching,
                release_trust,
                truth,
                titles,
                loadTarget,
            )
            if hint:
                hints.append(hint)
    hints.sort(key=lambda h: h["gain"], reverse=True)
    return hints[:limit]


def _isSeasonPack(item: Dict[str, Any], row: Any) -> bool:
    """Whether evidence names a season of a series with no episode."""
    return (
        media_types.episodeRow(item["media_type"]) is not None and row["season"] is not None and row["episode"] is None
    )


async def _compare(
    conn,
    item,
    row,
    releaseRow,
    profile,
    current,
    measured,
    matched,
    scorer,
    release_index,
    release_matching,
    release_trust,
    truth,
    titles,
    loadTarget,
) -> Optional[Dict[str, Any]]:
    from app.services.indexers.base import TorrentRelease

    mediaType = item["media_type"]
    pack = _isSeasonPack(item, row)
    if pack and profile.season_pack_preference == "avoid":
        return None
    candidate = release_index._rowToRelease(releaseRow)
    episodeTarget = None
    if mediaType != "movie":
        episodeTarget = {"season": row["season"], "episode": row["episode"], "absolute_episode": None}
        if pack:
            # A library list lets the target accept packs, see _load_match_target.
            episodeTarget["library"] = current
    target = await loadTarget(conn, mediaType, item["id"], "", episodeTarget)
    if target is None:
        return None
    truth.annotate([candidate], measured)
    titles.annotate([candidate], matched)
    await titles.markLocalMatches(conn, [candidate])
    if not release_matching.releaseMatches(candidate.title, target) and not titles.hintMatches(candidate, target):
        return None
    haves = [current]
    if pack:
        held = release_matching.coveredEpisodes(candidate.title, target, target.episodes or [])
        if not held:
            return None
        heldKeys = {(e.get("season"), e.get("episode")) for e in held}
        haves = [f for f in current if (f["season"], f["episode"]) in heldKeys]
        if not haves:
            return None
        candidate.episode_count = len(held)
    await release_trust.annotate([candidate])
    allowed, _reason = release_trust.isAllowed(
        candidate, getattr(profile, "safety_template", release_trust.FALLBACK_TEMPLATE)
    )
    if not allowed:
        return None
    seeders = max(profile.min_seeds if profile.min_seeds is not None else 1, 1)
    candidate.seeders = seeders
    candidate.upload_date = None
    neutral = _neutral(profile)
    if pack:
        neutral = dataclasses.replace(neutral, season_pack_preference=None)
    candidateScore = scorer.score_release(candidate, neutral, None, None, mediaType)
    if candidateScore < 0:
        return None
    haveScore = None
    best = None
    for file in haves:
        have = TorrentRelease(title=file["title"], size=file["size"], seeders=seeders, indexer="library")
        have = dataclasses.replace(have, **truth.measuredFields(file["measured"], profile, mediaType))
        score = scorer.score_release(have, neutral, None, None, mediaType)
        if haveScore is None or score > haveScore:
            haveScore, best = score, file
    if candidateScore <= haveScore:
        return None
    view = truth.scoringView(candidate, profile, mediaType)
    verified = truth.searchHint((candidate.raw_data or {}).get("mesh_truth"), candidate.title)
    return {
        "media_type": mediaType,
        "media_id": item["id"],
        "item_title": item["title"],
        "season": row["season"],
        "episode": row["episode"],
        "info_hash": row["info_hash"],
        "release_title": candidate.title,
        "release_quality": view.quality or release_vocab.parseVideoTitle(candidate.title or "")["quality"],
        "size": candidate.size,
        "site": releaseRow.get("mesh_source") or releaseRow.get("mesh_origin_site") or releaseRow.get("indexer"),
        "members": row["members"],
        "verified": verified,
        "episodes": len(haves) if pack else None,
        "current_title": best["title"],
        "current_quality": best["quality"],
        "score": round(candidateScore, 1),
        "current_score": round(max(haveScore, 0), 1),
        "gain": round(candidateScore - max(haveScore, 0), 1),
    }
