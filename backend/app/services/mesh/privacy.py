"""
What may leave this instance through the mesh.

Three rules decide whether a release may be shared:
- a source that allows sharing listed it. Built-in indexers are public sites and share
  unless turned off. Indexers an administrator added are off until turned on, and so is any
  other name, such as one a deleted or renamed indexer left on its releases. Private
  trackers are off and cannot be turned on, because their torrents carry passkeys and
  their members are bound by the tracker's rules.
- its torrent does not carry the private flag. The flag is read when the torrent is added
  to qBittorrent, and a release found private is never shared again.
- it has an info hash. Only the hash, title, size and site name are shared, never a link.

releases.mesh_source records the first source allowed to share that listed the release,
and is the only site name ever sent, so a private tracker's name never leaves even when it
listed the release first. releases.private_torrent records the second rule. The mesh node
checks everything again right before sending, through outgoingRelease, so a bug elsewhere
cannot leak a private release.

Each mesh can give an indexer its own choice, which wins over the global one in that mesh
only. A private tracker stays locked off in every mesh.

The global mesh has stricter rules, see globalShareableHashes and globalrecords. Only a
release a built-in public indexer listed may go there, by that indexer's global choice alone,
since a choice made for one invite mesh never reaches strangers. A custom indexer never goes
there, even one shared in an invite mesh, and its name never leaves. Titles never go there
either, only a digest of each.

A release row made from members' facts, marked by releases.mesh_origin_key, is never
shareable. Its mesh_source stays empty and every check here refuses it as well, so what
this instance learned from the mesh never goes out again as its own observation.
"""

from typing import Any, Dict, Iterable, List, Optional, Set

import asyncpg

from app.services.mesh.records import SEARCH_SITES, isInfoHash

# The indexers built into Kinora, the only ones that share without an administrator's choice.
BUILTIN_INDEXERS = frozenset(SEARCH_SITES)


async def sharingPolicy(conn: asyncpg.Connection) -> Dict[str, Any]:
    """The custom indexers and every sharing choice an administrator made, globally and per mesh."""
    custom = await conn.fetch("SELECT name, is_private FROM custom_indexers")
    choices = {r["indexer"]: r["share"] for r in await conn.fetch("SELECT indexer, share FROM indexer_sharing")}
    meshChoices: Dict[int, Dict[str, bool]] = {}
    for row in await conn.fetch("SELECT mesh_id, indexer, share FROM mesh_indexer_overrides"):
        meshChoices.setdefault(row["mesh_id"], {})[row["indexer"]] = row["share"]
    return {
        "custom": {r["name"]: bool(r["is_private"]) for r in custom},
        "choices": choices,
        "meshChoices": meshChoices,
    }


def indexerShares(policy: Dict[str, Any], indexer: Optional[str]) -> bool:
    """
    The global choice for an indexer, which every mesh without its own choice follows. Only a
    built-in indexer shares until turned off. Any other name, a custom indexer or one that was
    deleted or renamed, shares only once an administrator turned it on.
    """
    if not indexer:
        return False
    custom = policy["custom"]
    if indexer in custom:
        return not custom[indexer] and bool(policy["choices"].get(indexer, False))
    return bool(policy["choices"].get(indexer, indexer in BUILTIN_INDEXERS))


def _isPrivate(policy: Dict[str, Any], indexer: str) -> bool:
    return bool(policy["custom"].get(indexer, False))


def indexerSharesIn(policy: Dict[str, Any], indexer: Optional[str], meshId: Optional[int]) -> bool:
    """
    Whether an indexer's releases may be shared in one mesh. The mesh's own choice wins over
    the global one, and a private tracker never shares anywhere. With no mesh given, whether
    some mesh shares it.
    """
    if not indexer or _isPrivate(policy, indexer):
        return False
    meshChoices = policy.get("meshChoices", {})
    if meshId is None:
        return indexerShares(policy, indexer) or any(c.get(indexer) for c in meshChoices.values())
    choice = meshChoices.get(meshId, {}).get(indexer)
    return bool(choice) if choice is not None else indexerShares(policy, indexer)


def indexerStatusShares(policy: Dict[str, Any], indexer: Optional[str], meshId: Optional[int] = None) -> bool:
    """Whether a site's status may be shared. Only built-in indexers that share qualify, never a custom one."""
    if meshId is None:
        return bool(indexer) and indexer not in policy["custom"] and indexerShares(policy, indexer)
    return bool(indexer) and indexer not in policy["custom"] and indexerSharesIn(policy, indexer, meshId)


async def indexerSharingList(conn: asyncpg.Connection, builtinNames: List[str]) -> List[Dict[str, Any]]:
    """Every indexer with its sharing state, for the Mesh settings page."""
    policy = await sharingPolicy(conn)
    entries = [
        {"indexer": name, "kind": "builtin", "locked": False, "share": indexerShares(policy, name)}
        for name in builtinNames
    ]
    for name, isPrivate in sorted(policy["custom"].items()):
        entries.append({"indexer": name, "kind": "custom", "locked": isPrivate, "share": indexerShares(policy, name)})
    return entries


async def setIndexerSharing(conn: asyncpg.Connection, indexer: str, share: bool) -> None:
    isPrivate = await conn.fetchval("SELECT is_private FROM custom_indexers WHERE name = $1", indexer)
    if isPrivate and share:
        raise ValueError("Private trackers are never shared")
    async with conn.transaction():
        await conn.execute(
            """
            INSERT INTO indexer_sharing (indexer, share) VALUES ($1, $2)
            ON CONFLICT (indexer) DO UPDATE SET share = EXCLUDED.share, updated_at = (NOW() AT TIME ZONE 'UTC')
            """,
            indexer,
            share,
        )
        # Turning sharing on makes what that source already indexed shareable. Turning it off
        # leaves the column alone, and outgoingRelease refuses the source at send time.
        if share:
            await conn.execute(
                "UPDATE releases SET mesh_source = $1 WHERE indexer = $1 AND mesh_source IS NULL "
                "AND mesh_origin_key IS NULL",
                indexer,
            )


async def setMeshIndexerSharing(conn: asyncpg.Connection, meshId: int, indexer: str, share: Optional[bool]) -> None:
    """Give one mesh its own choice for an indexer, or with None make it follow the global choice again."""
    isPrivate = await conn.fetchval("SELECT is_private FROM custom_indexers WHERE name = $1", indexer)
    if isPrivate and share:
        raise ValueError("Private trackers are never shared")
    async with conn.transaction():
        if share is None:
            await conn.execute(
                "DELETE FROM mesh_indexer_overrides WHERE mesh_id = $1 AND indexer = $2", meshId, indexer
            )
            return
        await conn.execute(
            """
            INSERT INTO mesh_indexer_overrides (mesh_id, indexer, share) VALUES ($1, $2, $3)
            ON CONFLICT (mesh_id, indexer) DO UPDATE SET share = EXCLUDED.share
            """,
            meshId,
            indexer,
            share,
        )
        if share:
            await conn.execute(
                "UPDATE releases SET mesh_source = $1 WHERE indexer = $1 AND mesh_source IS NULL "
                "AND mesh_origin_key IS NULL",
                indexer,
            )


async def clearIndexerSharing(conn: asyncpg.Connection, indexer: Optional[str]) -> None:
    """
    Forget every sharing choice made for an indexer name, globally and per mesh, when a custom
    indexer is deleted, renamed or becomes a private tracker. A later indexer of the same name
    starts with sharing off.
    """
    if not indexer or indexer in BUILTIN_INDEXERS:
        return
    await conn.execute("DELETE FROM indexer_sharing WHERE indexer = $1", indexer)
    await conn.execute("DELETE FROM mesh_indexer_overrides WHERE indexer = $1", indexer)


async def markPrivateTorrent(conn: asyncpg.Connection, infoHash: str) -> None:
    await conn.execute("UPDATE releases SET private_torrent = TRUE WHERE info_hash = $1", infoHash.lower())


async def outgoingRelease(
    conn: asyncpg.Connection, infoHash: str, policy: Dict[str, Any], meshId: Optional[int] = None
) -> Optional[Dict[str, Any]]:
    """
    The fields of a release that may be sent to a mesh, or None when it must stay private.
    Checks the stored columns and the current indexer settings together, at send time. With
    no mesh given, whether some mesh may receive it.
    """
    if not isInfoHash(infoHash):
        return None
    row = await conn.fetchrow(
        "SELECT info_hash, title, size, mesh_source, private_torrent, mesh_origin_key FROM releases "
        "WHERE info_hash = $1 ORDER BY mesh_origin_key NULLS FIRST LIMIT 1",
        infoHash.lower(),
    )
    if (
        not row
        or row["private_torrent"]
        or row["mesh_origin_key"] is not None
        or not indexerSharesIn(policy, row["mesh_source"], meshId)
    ):
        return None
    return {"info_hash": row["info_hash"], "title": row["title"], "size": row["size"], "site": row["mesh_source"]}


async def outgoingReleases(conn: asyncpg.Connection, infoHashes: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """
    outgoingRelease for many hashes in one query, before the indexer choice. The caller still
    checks each release's site with indexerSharesIn for the mesh it goes to.
    """
    hashes = sorted({h.lower() for h in infoHashes if isinstance(h, str) and isInfoHash(h.lower())})
    if not hashes:
        return {}
    rows = await conn.fetch(
        """
        SELECT DISTINCT ON (info_hash) info_hash, title, size, mesh_source, private_torrent, mesh_origin_key
        FROM releases WHERE info_hash = ANY($1::text[]) ORDER BY info_hash, mesh_origin_key NULLS FIRST
        """,
        hashes,
    )
    return {
        r["info_hash"]: {"info_hash": r["info_hash"], "title": r["title"], "size": r["size"], "site": r["mesh_source"]}
        for r in rows
        if not r["private_torrent"] and r["mesh_origin_key"] is None and r["mesh_source"]
    }


def releaseSharesIn(
    releases: Dict[str, Dict[str, Any]], infoHash: Any, policy: Dict[str, Any], meshId: Optional[int]
) -> bool:
    """Whether outgoingRelease would allow a hash, from what outgoingReleases found for it."""
    if not isinstance(infoHash, str) or not isInfoHash(infoHash):
        return False
    release = releases.get(infoHash.lower())
    return release is not None and indexerSharesIn(policy, release["site"], meshId)


async def shareableHashes(
    conn: asyncpg.Connection, infoHashes: List[str], policy: Dict[str, Any], meshId: Optional[int] = None
) -> Set[str]:
    """The hashes outgoingRelease would allow, checked in one query."""
    hashes = [h.lower() for h in infoHashes if isInfoHash(h)]
    if not hashes:
        return set()
    rows = await conn.fetch(
        "SELECT info_hash, mesh_source, private_torrent FROM releases "
        "WHERE info_hash = ANY($1::text[]) AND mesh_origin_key IS NULL",
        hashes,
    )
    private = {r["info_hash"] for r in rows if r["private_torrent"]}
    return {
        r["info_hash"]
        for r in rows
        if r["info_hash"] not in private and indexerSharesIn(policy, r["mesh_source"], meshId)
    }


async def shareableSources(conn: asyncpg.Connection, policy: Dict[str, Any], meshId: int) -> List[str]:
    """The site names of indexed releases that may be shared in one mesh, for queries that select releases in SQL."""
    rows = await conn.fetch(
        "SELECT DISTINCT mesh_source FROM releases WHERE mesh_source IS NOT NULL AND mesh_origin_key IS NULL"
    )
    return sorted(r["mesh_source"] for r in rows if indexerSharesIn(policy, r["mesh_source"], meshId))


async def seederShareableHashes(
    conn: asyncpg.Connection, infoHashes: List[str], policy: Dict[str, Any], meshId: int, selfKey: Optional[str]
) -> Set[str]:
    """
    The hashes a seeder refresh result may be shared for in one mesh. A torrent another
    member shared there qualifies, and so does one outgoingRelease allows, but never one
    this instance knows carries the private flag.
    """
    hashes = sorted({h.lower() for h in infoHashes if isInfoHash(h.lower())})
    if not hashes:
        return set()
    fromMembers = await conn.fetch(
        "SELECT DISTINCT info_hash FROM mesh_release_facts WHERE mesh_id = $1 AND info_hash = ANY($2::text[]) "
        "AND author_key IS DISTINCT FROM $3",
        meshId,
        hashes,
        selfKey,
    )
    private = await conn.fetch(
        "SELECT info_hash FROM releases WHERE info_hash = ANY($1::text[]) AND private_torrent", hashes
    )
    allowed = {r["info_hash"] for r in fromMembers} | await shareableHashes(conn, hashes, policy, meshId)
    return allowed - {r["info_hash"] for r in private}


def globalIndexerShares(policy: Dict[str, Any], indexer: Optional[str], builtinNames: Iterable[str]) -> bool:
    """Whether a source's releases may go to the global mesh. Only a built-in indexer that shares by its global choice."""
    if not indexer or indexer in policy["custom"] or indexer not in set(builtinNames):
        return False
    return bool(policy["choices"].get(indexer, True))


async def globalShareableHashes(
    conn: asyncpg.Connection, infoHashes: List[str], policy: Dict[str, Any], builtinNames: Iterable[str]
) -> Set[str]:
    """
    The hashes that may go to the global mesh. The release must be one this instance indexed
    itself, never one learned from the mesh, it must not carry the private flag, and the
    source it was first shared from must be a built-in indexer whose global choice shares.
    """
    hashes = sorted({h.lower() for h in infoHashes if isInfoHash(h.lower())})
    if not hashes:
        return set()
    names = set(builtinNames)
    rows = await conn.fetch(
        "SELECT info_hash, mesh_source, private_torrent, mesh_origin_key FROM releases "
        "WHERE info_hash = ANY($1::text[])",
        hashes,
    )
    blocked = {r["info_hash"] for r in rows if r["private_torrent"]}
    return {
        r["info_hash"]
        for r in rows
        if r["mesh_origin_key"] is None
        and r["info_hash"] not in blocked
        and globalIndexerShares(policy, r["mesh_source"], names)
    }
