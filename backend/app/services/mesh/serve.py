"""
Mesh peers for downloads, the serving side, and fairness tracking, for the invite meshes.

The profile picks the release first, and the mesh only adds sources for it. Step one, in
peers, adds members from their have lists. This module adds the rest:

Who has. When this instance downloads a torrent no member's have list names, the peers task
queues a who has question for it in each mesh using mesh peers, and the mesh node asks every
connected member whose newest peer.serve record says it serves, see protocol. A member answers
only while it lets members of that mesh download from it, and only with hashes privacy allows
there. It names what it seeds or downloads, from the snapshot of its own torrents the peers
task keeps in mesh_own_torrents, and what it can re-add from its library when seed help is on,
see seedhelp. Answers count as candidates beside the have lists for a while, and a download
no member had is asked about again later.

Fetch. The peers task notes which members each download is getting data from or was just
introduced to, and the node tells each of those members with a fetch message, so the member
knows a mesh member is downloading from it even before qBittorrent's peer list shows it.

Raising upload slots. While a member downloads from this instance, by its fetch message or
by the upload qBittorrent's peer list shows to the member's address, and raise is on in a mesh
that member shares with this instance, the torrent's own upload limit is lifted and
qBittorrent's upload slot preferences get a few more slots per member. The previous values are
stored before any change and restored once no member has downloaded for RAISE_HOLD_SECONDS,
when the switch goes off and when the mesh goes off. A value someone changed in the meantime is
left as they set it. When more torrents need raising than RAISE_MAX_TORRENTS, the ones whose
members gave this instance the most come first, see fairness.

Fairness. Each pass reads qBittorrent's per-connection upload and download counters of the
torrents it looks at, matched to members by IP and port, and adds what changed since the last
pass to a per-key daily record. The balance over FAIRNESS_DAYS orders who is served first when
slots are scarce, with the members that only take served last. It never blocks anyone.

Everything here does nothing while the mesh is off, and each choice is off until turned on.
"""

import datetime
import json
import logging
import secrets
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import asyncpg

from app.services.mesh import privacy, protocol, records, reports
from app.services.mesh.records import Record, RecordError
from app.core.clock import utcNowNaive

logger = logging.getLogger("kinora.mesh")

# The own torrent snapshot counts as current for this long after the peers task last wrote it,
# so a stopped peers task never leaves the node answering from an old list.
OWN_FRESH_SECONDS = 600

# A member's answer counts as a candidate for this long, and a download no member had is asked
# about again after REASK_SECONDS.
ANSWER_FRESH_SECONDS = 900
REASK_SECONDS = 600

# A question the node sent waits this long for its answer.
QUERY_TIMEOUT_SECONDS = 60

# Downloads the peers task asks about per pass, and questions the node sends per pass.
MAX_QUERIES_PER_PASS = 40
MAX_QUESTIONS_PER_TICK = 200

# A torrent this instance downloads from a member counts for this long after the peers task
# last saw it, and the node repeats an unchanged fetch message this often.
FETCH_FRESH_SECONDS = 180
FETCH_REFRESH_SECONDS = 60

# A member's fetch message counts for this long.
FETCH_IN_FRESH_SECONDS = 300

# Days of transfers the fairness balance covers, and days a connection's counters are kept
# after it was last seen.
FAIRNESS_DAYS = 30
COUNTERS_KEEP_DAYS = 2

# Upload slots. Extra slots per member downloading, the most extra slots in all, the most
# torrents raised at once, and how long a raise stays after the last member stopped.
RAISE_SLOTS_PER_MEMBER = 4
RAISE_MAX_EXTRA_SLOTS = 20
RAISE_MAX_TORRENTS = 10
RAISE_HOLD_SECONDS = 120

# The qBittorrent preferences that hold upload slots. A value of zero or below means no limit.
SLOT_PREFERENCES = ("max_uploads_per_torrent", "max_uploads")
PREFS_SUBJECT = "prefs"
# Key in the applied values of the preferences row holding every value a raise wrote per
# preference, so a value this instance set is never taken for one someone else set.
WRITTEN_KEY = "written"

# A peer.serve record is republished once it is this close to expiring.
SERVE_RENEW_DAYS = 2


def _utc(seconds: int) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).replace(tzinfo=None)


def _limit(value: Any) -> int:
    """A qBittorrent limit with every way of saying no limit, zero, minus one or none, as zero."""
    try:
        number = int(value or 0)
    except TypeError, ValueError:
        return 0
    return number if number > 0 else 0


async def _activeMeshes(conn: asyncpg.Connection, selfKey: Optional[str]) -> List[int]:
    from app.services.mesh.publish import _activeMeshes as active

    return await active(conn, selfKey)


# The peer.serve record


async def publishServe(conn: asyncpg.Connection, identity: Any, settings, overrides) -> int:
    """
    Publish whether this instance serves members in each mesh, when that changed or the record
    is close to expiring. A mesh it never served in gets no record, and a stop is published once.
    """
    from app.services.mesh import membership

    if identity is None or not settings.get("enabled"):
        return 0
    renewBefore = utcNowNaive() + datetime.timedelta(days=SERVE_RENEW_DAYS)
    written = 0
    for meshId in await _activeMeshes(conn, identity.publicKey):
        serving = reports.modeIn(settings, overrides, "serve", meshId)
        body = {"serving": serving, "reseed": serving and reports.modeIn(settings, overrides, "seedhelp", meshId)}
        last = await conn.fetchrow(
            "SELECT payload, expires_at FROM mesh_records WHERE mesh_id = $1 AND author_key = $2 AND kind = 'peer.serve' "
            "ORDER BY created_at DESC, seq DESC LIMIT 1",
            meshId,
            identity.publicKey,
        )
        lastBody = json.loads(last["payload"]).get("body") if last else None
        if lastBody is None and not serving:
            continue
        if lastBody == body and (not serving or last["expires_at"] > renewBefore):
            continue
        try:
            async with conn.transaction():
                await membership.writeRecord(conn, identity, meshId, "peer.serve", body)
                await membership.logActivity(
                    conn,
                    meshId,
                    "sent",
                    (
                        "Told members they may download from this instance"
                        + (" and ask it to re-add releases" if body["reseed"] else "")
                        if serving
                        else "Told members this instance no longer lets them download from it"
                    ),
                    "peer.serve",
                )
            written += 1
        except RecordError as e:
            logger.warning(f"Could not publish the serving choice in mesh {meshId}. {e}")
    return written


async def applyRecord(conn: asyncpg.Connection, meshId: int, record: Record) -> None:
    """Store a peer.serve record that membership.storeRecord accepted, inside its transaction."""
    await conn.execute(
        """
        INSERT INTO mesh_peer_serve (mesh_id, author_key, serving, reseed, record_created_at, record_seq, expires_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7)
        ON CONFLICT (mesh_id, author_key) DO UPDATE SET
            serving = EXCLUDED.serving, reseed = EXCLUDED.reseed, record_created_at = EXCLUDED.record_created_at,
            record_seq = EXCLUDED.record_seq, expires_at = EXCLUDED.expires_at
        WHERE (mesh_peer_serve.record_created_at, mesh_peer_serve.record_seq)
              < (EXCLUDED.record_created_at, EXCLUDED.record_seq)
        """,
        meshId,
        record.author,
        record.body["serving"],
        record.body["reseed"],
        _utc(record.created),
        record.seq,
        _utc(record.expires),
    )
    if not record.body["serving"]:
        # A member that stopped serving gets no more fetch messages and is no candidate by its answers.
        await conn.execute(
            "DELETE FROM mesh_who_has_answers WHERE mesh_id = $1 AND public_key = $2", meshId, record.author
        )
        await conn.execute("DELETE FROM mesh_fetch_out WHERE mesh_id = $1 AND public_key = $2", meshId, record.author)


def describe(record: Record, received: bool) -> Optional[str]:
    if record.kind != "peer.serve" or not received:
        return None
    if not record.body["serving"]:
        return "A member stopped letting members download from it"
    return "A member lets members download from it" + (
        " and re-adds releases from its library" if record.body["reseed"] else ""
    )


def ownRecordAllowed(settings, overrides, meshId: int, kind: str, body: Dict[str, Any]) -> bool:
    """Whether a serving record this instance wrote may go to a mesh now. A stop always may."""
    if kind not in records.SERVE_KINDS:
        return True
    return not body.get("serving") or reports.modeIn(settings, overrides, "serve", meshId)


async def servingKeys(conn: asyncpg.Connection, meshId: int, selfKey: Optional[str]) -> Set[str]:
    """The current members of a mesh whose newest peer.serve record says they serve."""
    rows = await conn.fetch(
        """
        SELECT s.author_key FROM mesh_peer_serve s
        JOIN mesh_members mm ON mm.mesh_id = s.mesh_id AND mm.public_key = s.author_key AND mm.revoked_at IS NULL
        WHERE s.mesh_id = $1 AND s.serving AND s.expires_at > (NOW() AT TIME ZONE 'UTC') AND s.author_key IS DISTINCT FROM $2
        """,
        meshId,
        selfKey,
    )
    return {r["author_key"] for r in rows}


# Removal


async def removeAuthor(conn: asyncpg.Connection, meshId: int, authorKey: str) -> None:
    """Delete what a member published about serving in a mesh and what this instance keeps about it there."""
    for table, column in (
        ("mesh_peer_serve", "author_key"),
        ("mesh_who_has_answers", "public_key"),
        ("mesh_fetch_in", "public_key"),
        ("mesh_fetch_out", "public_key"),
    ):
        await conn.execute(f"DELETE FROM {table} WHERE mesh_id = $1 AND {column} = $2", meshId, authorKey)
    await conn.execute(
        "UPDATE mesh_seed_help SET requested_by = NULL WHERE mesh_id = $1 AND requested_by = $2", meshId, authorKey
    )


async def removeMeasurements(conn: asyncpg.Connection, key: str) -> None:
    """Delete what this instance measured and counted about a member key."""
    for table in ("mesh_fairness", "mesh_fairness_counters", "mesh_live_transfers", "mesh_message_quota"):
        await conn.execute(f"DELETE FROM {table} WHERE public_key = $1", key)
    await conn.execute("UPDATE mesh_seed_help SET requested_by = NULL WHERE requested_by = $1", key)


async def removeExpired(conn: asyncpg.Connection) -> None:
    """Delete expired serving records, old answers, questions and counters, and rows of keys no mesh holds."""
    await conn.execute("DELETE FROM mesh_peer_serve WHERE expires_at <= (NOW() AT TIME ZONE 'UTC')")
    await conn.execute(
        "DELETE FROM mesh_who_has_answers WHERE answered_at < (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1)",
        float(ANSWER_FRESH_SECONDS * 4),
    )
    await conn.execute(
        "DELETE FROM mesh_fetch_in WHERE received_at < (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1)",
        float(FETCH_IN_FRESH_SECONDS * 4),
    )
    await conn.execute(
        "DELETE FROM mesh_fetch_out WHERE updated_at < (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1)",
        float(FETCH_FRESH_SECONDS * 4),
    )
    await conn.execute("DELETE FROM mesh_message_quota WHERE day < (NOW() AT TIME ZONE 'UTC')::date - 1")
    await conn.execute(
        "DELETE FROM mesh_fairness WHERE day < (NOW() AT TIME ZONE 'UTC')::date - $1::int", FAIRNESS_DAYS
    )
    await conn.execute(
        "DELETE FROM mesh_fairness_counters WHERE seen_at < (NOW() AT TIME ZONE 'UTC') - make_interval(days => $1)",
        COUNTERS_KEEP_DAYS,
    )
    for table in ("mesh_fairness", "mesh_fairness_counters", "mesh_live_transfers", "mesh_message_quota"):
        await conn.execute(
            f"DELETE FROM {table} t WHERE NOT EXISTS "
            "(SELECT 1 FROM mesh_members mm WHERE mm.public_key = t.public_key AND mm.revoked_at IS NULL)"
        )


# Daily message limits


async def consumeQuota(conn: asyncpg.Connection, key: str, kind: str, amount: int, limit: int) -> bool:
    """Count amount against a key's daily limit for a message kind. False, and nothing counted, once it would pass."""
    used = await conn.fetchval(
        """
        INSERT INTO mesh_message_quota (public_key, kind, day, used) VALUES ($1, $2, (NOW() AT TIME ZONE 'UTC')::date, $3)
        ON CONFLICT (public_key, kind, day) DO UPDATE SET used = mesh_message_quota.used + EXCLUDED.used
        WHERE mesh_message_quota.used + EXCLUDED.used <= $4
        RETURNING used
        """,
        key,
        kind,
        amount,
        limit,
    )
    return used is not None and used <= limit


# The own torrent snapshot the node answers from


async def writeOwnTorrents(conn: asyncpg.Connection, torrents: List[Any]) -> int:
    """
    Bring the snapshot of this instance's torrents up to date. Only rows whose state changed are
    written, the rows of torrents that left are deleted, and mesh_settings.own_torrents_at notes
    the pass, which is what keeps the snapshot current. Returns the torrents listed.
    """
    from app.services.mesh import peers

    states: Dict[str, str] = {}
    for torrent in torrents:
        infoHash = (torrent.hash or "").lower()
        if not records.isInfoHash(infoHash):
            continue
        states[infoHash] = peers._state(torrent) or "present"
    async with conn.transaction():
        await conn.execute("DELETE FROM mesh_own_torrents WHERE NOT (info_hash = ANY($1::text[]))", list(states))
        if states:
            await conn.execute(
                """
                INSERT INTO mesh_own_torrents (info_hash, state, updated_at)
                SELECT h, s, (NOW() AT TIME ZONE 'UTC') FROM unnest($1::text[], $2::text[]) AS e(h, s)
                ON CONFLICT (info_hash) DO UPDATE SET state = EXCLUDED.state, updated_at = (NOW() AT TIME ZONE 'UTC')
                WHERE mesh_own_torrents.state IS DISTINCT FROM EXCLUDED.state
                """,
                list(states),
                list(states.values()),
            )
        await conn.execute("UPDATE mesh_settings SET own_torrents_at = (NOW() AT TIME ZONE 'UTC') WHERE id = 1")
    return len(states)


async def clearOwnTorrents(conn: asyncpg.Connection) -> None:
    async with conn.transaction():
        await conn.execute("DELETE FROM mesh_own_torrents")
        await conn.execute("UPDATE mesh_settings SET own_torrents_at = NULL WHERE id = 1")


async def ownTorrents(conn: asyncpg.Connection, hashes: Iterable[str]) -> Dict[str, str]:
    """The state of each of these hashes in the own torrent snapshot, while the snapshot is current."""
    rows = await conn.fetch(
        "SELECT info_hash, state FROM mesh_own_torrents WHERE info_hash = ANY($1::text[]) "
        "AND (SELECT own_torrents_at FROM mesh_settings WHERE id = 1) > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $2)",
        list(hashes),
        float(OWN_FRESH_SECONDS),
    )
    return {r["info_hash"]: r["state"] for r in rows}


# Who has, the asking side


async def queueQueries(conn: asyncpg.Connection, wanted: Dict[int, List[str]], downloading: Iterable[str]) -> int:
    """
    Queue a question per mesh for each download that has no candidate there, and drop the
    questions about torrents no longer downloading. wanted maps a mesh to the hashes privacy
    allows asking about there. Returns the questions added.
    """
    current = list(downloading)
    await conn.execute("DELETE FROM mesh_who_has_queries WHERE NOT (info_hash = ANY($1::text[]))", current)
    added = 0
    for meshId, hashes in wanted.items():
        if not hashes:
            continue
        added += len(
            await conn.fetch(
                "INSERT INTO mesh_who_has_queries (mesh_id, info_hash) SELECT $1, h FROM unnest($2::text[]) AS h "
                "ON CONFLICT (mesh_id, info_hash) DO NOTHING RETURNING 1",
                meshId,
                hashes,
            )
        )
    return added


async def answeredRecently(conn: asyncpg.Connection, meshId: int, hashes: List[str]) -> Set[str]:
    """The hashes some member of a mesh answered about within ANSWER_FRESH_SECONDS, whatever it said."""
    rows = await conn.fetch(
        "SELECT DISTINCT info_hash FROM mesh_who_has_answers WHERE mesh_id = $1 AND info_hash = ANY($2::text[]) "
        "AND answered_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $3)",
        meshId,
        hashes,
        float(ANSWER_FRESH_SECONDS),
    )
    return {r["info_hash"] for r in rows}


async def dueQueries(conn: asyncpg.Connection) -> Dict[int, List[str]]:
    """The questions due to go out per mesh, the new ones and the ones last asked REASK_SECONDS ago."""
    rows = await conn.fetch(
        """
        SELECT q.mesh_id, q.info_hash FROM mesh_who_has_queries q JOIN meshes m ON m.id = q.mesh_id AND m.is_enabled
        WHERE q.asked_at IS NULL OR q.asked_at < (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1)
        ORDER BY q.asked_at NULLS FIRST, q.created_at LIMIT $2
        """,
        float(REASK_SECONDS),
        MAX_QUESTIONS_PER_TICK,
    )
    due: Dict[int, List[str]] = {}
    for row in rows:
        due.setdefault(row["mesh_id"], []).append(row["info_hash"])
    return due


async def markAsked(conn: asyncpg.Connection, meshId: int, hashes: List[str]) -> None:
    await conn.execute(
        "UPDATE mesh_who_has_queries SET asked_at = (NOW() AT TIME ZONE 'UTC') WHERE mesh_id = $1 AND info_hash = ANY($2::text[])",
        meshId,
        hashes,
    )


def newQueryId() -> str:
    return secrets.token_hex(32)


async def storeAnswers(
    conn: asyncpg.Connection,
    meshId: int,
    key: str,
    asked: Iterable[str],
    seeding: Iterable[str],
    downloading: Iterable[str],
    reseed: Iterable[str],
) -> int:
    """Keep what a member answered about the hashes it was asked. Hashes it did not name are kept as none."""
    askedSet = set(asked)
    states = {h: "none" for h in askedSet}
    for state, hashes in (("reseed", reseed), ("downloading", downloading), ("seeding", seeding)):
        for infoHash in hashes:
            if infoHash in askedSet:
                states[infoHash] = state
    if not states:
        return 0
    await conn.execute(
        """
        INSERT INTO mesh_who_has_answers (mesh_id, public_key, info_hash, state, answered_at)
        SELECT $1, $2, e.h, e.s, (NOW() AT TIME ZONE 'UTC') FROM unnest($3::text[], $4::text[]) AS e(h, s)
        ON CONFLICT (mesh_id, public_key, info_hash) DO UPDATE SET state = EXCLUDED.state, answered_at = (NOW() AT TIME ZONE 'UTC')
        """,
        meshId,
        key,
        list(states),
        list(states.values()),
    )
    return sum(1 for s in states.values() if s != "none")


# Who has and fetch, the serving side


async def answerWhoHas(
    conn: asyncpg.Connection, meshId: int, askerKey: str, hashes: List[str]
) -> Optional[Dict[str, List[str]]]:
    """
    The answer to a member's question. None means no answer, because this instance does not
    serve that mesh, the asker is no current member, or the asker passed its daily limit.
    Only hashes privacy allows in the mesh are named.
    """
    from app.services.mesh import seedhelp

    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    if not reports.modeIn(settings, overrides, "serve", meshId):
        return None
    member = await conn.fetchval(
        "SELECT 1 FROM mesh_members WHERE mesh_id = $1 AND public_key = $2 AND revoked_at IS NULL", meshId, askerKey
    )
    if not member:
        return None
    if not await consumeQuota(conn, askerKey, "whohas", len(hashes), protocol.WHOHAS_DAILY_HASHES):
        return None
    policy = await privacy.sharingPolicy(conn)
    allowed = await privacy.shareableHashes(conn, hashes, policy, meshId)
    own = await ownTorrents(conn, allowed)
    answer: Dict[str, List[str]] = {
        "seeding": sorted(h for h in allowed if own.get(h) == "seeding"),
        "downloading": sorted(h for h in allowed if own.get(h) == "downloading"),
        "reseed": [],
    }
    if reports.modeIn(settings, overrides, "seedhelp", meshId):
        # A library torrent still in qBittorrent but stopped is resumed, and with the library
        # scope one no longer there is re-added. Neither is ever added a second time.
        stopped = sorted(h for h in allowed if own.get(h) == "present")
        missing = sorted(h for h in allowed if h not in own) if seedhelp.scopeOf(settings) == "library" else []
        for hashes, reason in ((stopped, seedhelp.RESUME_REASON), (missing, "request")):
            if not hashes:
                continue
            for infoHash in sorted(await seedhelp.libraryHashes(conn, hashes, policy, meshId)):
                if await seedhelp.request(conn, infoHash, meshId, askerKey, reason):
                    answer["reseed"].append(infoHash)
        answer["reseed"].sort()
    return answer


async def storeFetchIn(conn: asyncpg.Connection, meshId: int, key: str, hashes: List[str]) -> Optional[int]:
    """
    Keep the torrents a member says it downloads from this instance now, in place of its last
    list. None when this instance does not serve the mesh or the member passed its daily limit.
    Only torrents this instance has now and privacy allows in the mesh are kept.
    """
    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    if not reports.modeIn(settings, overrides, "serve", meshId):
        return None
    if not await consumeQuota(conn, key, "fetch", 1, protocol.FETCH_DAILY_MESSAGES):
        return None
    policy = await privacy.sharingPolicy(conn)
    allowed = await privacy.shareableHashes(conn, hashes, policy, meshId)
    own = await ownTorrents(conn, allowed)
    kept = sorted(h for h in allowed if own.get(h) in ("seeding", "downloading"))
    async with conn.transaction():
        await conn.execute("DELETE FROM mesh_fetch_in WHERE mesh_id = $1 AND public_key = $2", meshId, key)
        if kept:
            await conn.execute(
                "INSERT INTO mesh_fetch_in (mesh_id, public_key, info_hash, received_at) "
                "SELECT $1, $2, h, (NOW() AT TIME ZONE 'UTC') FROM unnest($3::text[]) AS h",
                meshId,
                key,
                kept,
            )
    return len(kept)


async def noteFetchOut(conn: asyncpg.Connection, entries: Iterable[Tuple[int, str, str]]) -> None:
    """Note that this instance downloads each (mesh, member, hash) now, for the node's fetch messages."""
    entries = list(entries)
    if not entries:
        return
    await conn.execute(
        """
        INSERT INTO mesh_fetch_out (mesh_id, public_key, info_hash, updated_at)
        SELECT m, k, h, (NOW() AT TIME ZONE 'UTC') FROM unnest($1::int[], $2::text[], $3::text[]) AS e(m, k, h)
        ON CONFLICT (mesh_id, public_key, info_hash) DO UPDATE SET updated_at = (NOW() AT TIME ZONE 'UTC')
        """,
        [e[0] for e in entries],
        [e[1] for e in entries],
        [e[2] for e in entries],
    )


async def fetchOut(conn: asyncpg.Connection, meshIds: Iterable[int]) -> Dict[Tuple[int, str], List[str]]:
    """The torrents this instance downloads from each member now, for its fetch messages, by mesh and member."""
    rows = await conn.fetch(
        "SELECT mesh_id, public_key, info_hash FROM mesh_fetch_out WHERE mesh_id = ANY($1::int[]) "
        "AND updated_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $2) ORDER BY updated_at DESC",
        sorted(meshIds),
        float(FETCH_FRESH_SECONDS),
    )
    byMember: Dict[Tuple[int, str], List[str]] = {}
    for row in rows:
        byMember.setdefault((row["mesh_id"], row["public_key"]), []).append(row["info_hash"])
    return {member: sorted(hashes[: protocol.FETCH_MAX_HASHES]) for member, hashes in byMember.items()}


# Fairness


def counterDelta(previous: Optional[int], current: int) -> int:
    """Bytes moved since the last reading of a connection's counter. A smaller reading is a new connection."""
    current = max(int(current or 0), 0)
    if previous is None or current < previous:
        return current
    return current - previous


def matchTransfers(
    peerList: Dict[str, Dict[str, Any]], addresses: Dict[Tuple[str, int], Set[str]]
) -> Dict[str, Dict[str, int]]:
    """The members among a torrent's peers by IP and port, with the speeds and counters both ways."""
    matched: Dict[str, Dict[str, int]] = {}
    for entry in peerList.values():
        if not isinstance(entry, dict):
            continue
        host = str(entry.get("ip") or "").lower().strip("[]")
        try:
            port = int(entry.get("port") or 0)
        except TypeError, ValueError:
            continue
        for key in addresses.get((host, port), ()):
            matched[key] = {
                "dl_speed": max(int(entry.get("dl_speed") or 0), 0),
                "up_speed": max(int(entry.get("up_speed") or 0), 0),
                "downloaded": max(int(entry.get("downloaded") or 0), 0),
                "uploaded": max(int(entry.get("uploaded") or 0), 0),
            }
    return matched


async def recordFairness(conn: asyncpg.Connection, transfers: Dict[str, Dict[str, Dict[str, int]]]) -> Dict[str, Any]:
    """
    Add what each member's connections moved since the last reading to its daily record, and
    replace the live transfers. transfers maps a hash to the matched members on it.
    """
    totals: Dict[str, List[int]] = {}
    hashes, keys, uploaded, downloaded = [], [], [], []
    previous = {}
    if transfers:
        rows = await conn.fetch(
            "SELECT info_hash, public_key, uploaded, downloaded FROM mesh_fairness_counters "
            "WHERE info_hash = ANY($1::text[])",
            list(transfers),
        )
        previous = {(r["info_hash"], r["public_key"]): (r["uploaded"], r["downloaded"]) for r in rows}
    live: List[Tuple[str, str, str, int]] = []
    for infoHash, members in transfers.items():
        for key, peer in members.items():
            before = previous.get((infoHash, key))
            up = counterDelta(before[0] if before else None, peer["uploaded"])
            down = counterDelta(before[1] if before else None, peer["downloaded"])
            total = totals.setdefault(key, [0, 0])
            total[0] += up
            total[1] += down
            hashes.append(infoHash)
            keys.append(key)
            uploaded.append(peer["uploaded"])
            downloaded.append(peer["downloaded"])
            if peer["up_speed"] > 0:
                live.append((infoHash, key, "up", peer["up_speed"]))
            if peer["dl_speed"] > 0:
                live.append((infoHash, key, "down", peer["dl_speed"]))
    async with conn.transaction():
        if hashes:
            await conn.execute(
                """
                INSERT INTO mesh_fairness_counters (info_hash, public_key, uploaded, downloaded, seen_at)
                SELECT h, k, u, d, (NOW() AT TIME ZONE 'UTC') FROM unnest($1::text[], $2::text[], $3::bigint[], $4::bigint[]) AS e(h, k, u, d)
                ON CONFLICT (info_hash, public_key) DO UPDATE SET
                    uploaded = EXCLUDED.uploaded, downloaded = EXCLUDED.downloaded, seen_at = (NOW() AT TIME ZONE 'UTC')
                """,
                hashes,
                keys,
                uploaded,
                downloaded,
            )
        moved = {k: v for k, v in totals.items() if v[0] or v[1]}
        if moved:
            await conn.execute(
                """
                INSERT INTO mesh_fairness (public_key, day, up_bytes, down_bytes)
                SELECT k, (NOW() AT TIME ZONE 'UTC')::date, u, d FROM unnest($1::text[], $2::bigint[], $3::bigint[]) AS e(k, u, d)
                ON CONFLICT (public_key, day) DO UPDATE SET
                    up_bytes = mesh_fairness.up_bytes + EXCLUDED.up_bytes,
                    down_bytes = mesh_fairness.down_bytes + EXCLUDED.down_bytes
                """,
                list(moved),
                [v[0] for v in moved.values()],
                [v[1] for v in moved.values()],
            )
        await conn.execute("DELETE FROM mesh_live_transfers")
        if live:
            await conn.execute(
                """
                INSERT INTO mesh_live_transfers (info_hash, public_key, direction, bps, updated_at)
                SELECT h, k, d, b, (NOW() AT TIME ZONE 'UTC') FROM unnest($1::text[], $2::text[], $3::text[], $4::bigint[]) AS e(h, k, d, b)
                ON CONFLICT DO NOTHING
                """,
                [e[0] for e in live],
                [e[1] for e in live],
                [e[2] for e in live],
                [e[3] for e in live],
            )
    return {"members": sorted(moved), "live": len(live)}


async def balances(conn: asyncpg.Connection, keys: Optional[List[str]] = None) -> Dict[str, Dict[str, int]]:
    """Per member key, the bytes uploaded to it and downloaded from it over FAIRNESS_DAYS."""
    rows = await conn.fetch(
        """
        SELECT public_key, SUM(up_bytes)::bigint AS uploaded, SUM(down_bytes)::bigint AS downloaded
        FROM mesh_fairness WHERE day >= (NOW() AT TIME ZONE 'UTC')::date - $1::int AND ($2::text[] IS NULL OR public_key = ANY($2::text[]))
        GROUP BY public_key
        """,
        FAIRNESS_DAYS,
        keys,
    )
    return {r["public_key"]: {"uploaded": r["uploaded"], "downloaded": r["downloaded"]} for r in rows}


def fairnessScore(balance: Optional[Dict[str, int]]) -> int:
    """What a member gave this instance less what it took. Takers score below zero and are served last."""
    if not balance:
        return 0
    return int(balance.get("downloaded") or 0) - int(balance.get("uploaded") or 0)


def fairnessOrder(keys: Iterable[str], found: Dict[str, Dict[str, int]]) -> List[str]:
    """Keys in the order they are served when slots are scarce, the most generous first."""
    return sorted(set(keys), key=lambda k: (-fairnessScore(found.get(k)), k))


# Raising upload slots


async def _raises(conn: asyncpg.Connection) -> Dict[str, Dict[str, Any]]:
    rows = await conn.fetch("SELECT subject, previous, applied, needed_at FROM mesh_upload_raises")
    found = {}
    for row in rows:
        previous, applied = row["previous"], row["applied"]
        found[row["subject"]] = {
            "previous": json.loads(previous) if isinstance(previous, str) else dict(previous),
            "applied": json.loads(applied) if isinstance(applied, str) else dict(applied),
            "needed_at": row["needed_at"],
        }
    return found


async def _saveRaise(
    conn: asyncpg.Connection, subject: str, previous: Dict[str, Any], applied: Dict[str, Any]
) -> None:
    await conn.execute(
        """
        INSERT INTO mesh_upload_raises (subject, previous, applied, raised_at, needed_at)
        VALUES ($1, $2::text::jsonb, $3::text::jsonb, (NOW() AT TIME ZONE 'UTC'), (NOW() AT TIME ZONE 'UTC'))
        ON CONFLICT (subject) DO UPDATE SET previous = EXCLUDED.previous, applied = EXCLUDED.applied, needed_at = (NOW() AT TIME ZONE 'UTC')
        """,
        subject,
        json.dumps(previous),
        json.dumps(applied),
    )


async def _restoreTorrent(client: Any, infoHash: str, state: Dict[str, Any], torrents: Dict[str, Any]) -> str:
    torrent = torrents.get(infoHash)
    if torrent is None:
        return "gone"
    previous = _limit(state["previous"].get("up_limit"))
    applied = _limit(state["applied"].get("up_limit"))
    current = _limit(torrent.up_limit)
    if current == previous:
        # Never raised or already put back, also when the raise was saved but never reached qBittorrent.
        return "unchanged"
    if current != applied:
        # Someone set another limit while it was raised, and that limit stays.
        return "changed"
    await client.set_upload_limit(torrent.hash, previous)
    return "restored"


def _ownValues(state: Optional[Dict[str, Any]], name: str) -> Set[int]:
    """Every value of a slot preference a raise wrote, from the preferences row."""
    if not state or name not in state["applied"]:
        return set()
    written = state["applied"].get(WRITTEN_KEY) or {}
    return {_limit(v) for v in written.get(name) or []} | {_limit(state["applied"][name])}


async def _restorePrefs(client: Any, state: Dict[str, Any]) -> str:
    prefs = await client.get_preferences()
    if not isinstance(prefs, dict):
        return "unknown"
    restore = {}
    for name in SLOT_PREFERENCES:
        if name not in state["applied"] or name not in state["previous"]:
            continue
        current = _limit(prefs.get(name))
        previous = _limit(state["previous"][name])
        # A value equal to the previous one is already put back, and one this instance never wrote stays.
        if current != previous and current in _ownValues(state, name):
            restore[name] = previous
    if restore:
        await client.set_preferences(restore)
        return "restored"
    return "unchanged"


async def restoreRaises(
    conn: asyncpg.Connection, client: Any, torrents: Optional[Dict[str, Any]] = None, keep: Iterable[str] = ()
) -> List[str]:
    """
    Put back every raised value except the subjects in keep, and forget them. A value someone
    changed since it was raised is left as it is. Returns the subjects put back.
    """
    keepSet = set(keep)
    state = await _raises(conn)
    subjects = [s for s in state if s not in keepSet]
    if not subjects:
        return []
    if torrents is None:
        raisedHashes = [s for s in subjects if s != PREFS_SUBJECT]
        listed = await client.get_torrents(hashes=raisedHashes) if raisedHashes else []
        torrents = {t.hash.lower(): t for t in listed}
    restored = []
    for subject in subjects:
        try:
            if subject == PREFS_SUBJECT:
                outcome = await _restorePrefs(client, state[subject])
            else:
                outcome = await _restoreTorrent(client, subject, state[subject], torrents)
        except Exception as e:
            logger.info(f"Could not restore the upload values of {subject[:8]}. {e}")
            continue
        await conn.execute("DELETE FROM mesh_upload_raises WHERE subject = $1", subject)
        restored.append(subject)
    return restored


async def hasRaises(conn: asyncpg.Connection) -> bool:
    return bool(await conn.fetchval("SELECT 1 FROM mesh_upload_raises LIMIT 1"))


async def windDownOff(conn: asyncpg.Connection, client: Any, settings, overrides) -> Dict[str, Any]:
    """
    The peers task's pass while the mesh is off. Raised upload values are put back and seed
    help pauses and guards its torrents, reading from qBittorrent only the raised torrents and
    the ones carrying the seed help tag.
    """
    from app.services.download_clients.qbittorrent import SEED_HELP_TAG
    from app.services.mesh import seedhelp

    done: Dict[str, Any] = {"status": "off"}
    if await hasRaises(conn):
        done["restored"] = await restoreRaises(conn, client)
    await clearOwnTorrents(conn)
    await conn.execute("DELETE FROM mesh_live_transfers")
    if await seedhelp.hasRows(conn):
        torrents = await client.get_torrents(tag=SEED_HELP_TAG)
        done["seed_help"] = await seedhelp.runPass(
            conn, client, torrents, {**settings, "enabled": False}, overrides, None
        )
    return done


async def applyRaises(
    conn: asyncpg.Connection,
    client: Any,
    needed: Dict[str, Set[str]],
    torrents: Dict[str, Any],
    holdSeconds: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Raise the upload limit of the torrents members download from this instance, and the upload
    slots, for at most RAISE_MAX_TORRENTS torrents chosen by the members' fairness. Raises that
    no member needed for holdSeconds, RAISE_HOLD_SECONDS unless given, are restored. needed
    maps a hash to the member keys.
    """
    holdSeconds = RAISE_HOLD_SECONDS if holdSeconds is None else holdSeconds
    state = await _raises(conn)
    found = await balances(conn, sorted({k for keys in needed.values() for k in keys})) if needed else {}

    def best(infoHash: str) -> Tuple[int, str]:
        return (-max(fairnessScore(found.get(k)) for k in needed[infoHash]), infoHash)

    chosen = sorted((h for h in needed if h in torrents), key=best)[:RAISE_MAX_TORRENTS]
    raised = []
    for infoHash in chosen:
        if infoHash in state:
            await conn.execute(
                "UPDATE mesh_upload_raises SET needed_at = (NOW() AT TIME ZONE 'UTC') WHERE subject = $1", infoHash
            )
            continue
        torrent = torrents[infoHash]
        previous = _limit(torrent.up_limit)
        # The row is saved before qBittorrent changes, so a crash in between leaves a row that a
        # restore finds already done, never a raise that no row remembers.
        await _saveRaise(conn, infoHash, {"up_limit": previous}, {"up_limit": 0})
        if previous > 0:
            try:
                await client.set_upload_limit(torrent.hash, 0)
            except Exception as e:
                logger.info(f"Could not raise the upload limit of {infoHash[:8]}. {e}")
                continue
        raised.append(infoHash)

    members = {k for h in chosen for k in needed[h]}
    if members:
        prefs = await client.get_preferences()
        if isinstance(prefs, dict):
            current = state.get(PREFS_SUBJECT)
            extra = min(RAISE_SLOTS_PER_MEMBER * len(members), RAISE_MAX_EXTRA_SLOTS)
            previous: Dict[str, Any] = {}
            applied: Dict[str, Any] = {}
            written: Dict[str, List[int]] = {}
            change: Dict[str, Any] = {}
            for name in SLOT_PREFERENCES:
                value = prefs.get(name)
                if not isinstance(value, int) or isinstance(value, bool):
                    continue
                value = _limit(value)
                base, ours = value, set()
                if current and name in current["previous"]:
                    remembered = _limit(current["previous"][name])
                    if value == remembered or value in _ownValues(current, name):
                        # A value a raise wrote is never the base, so raises never stack.
                        base, ours = remembered, _ownValues(current, name)
                target = base + extra if base > 0 else 0
                previous[name], applied[name] = base, target
                written[name] = sorted(ours | {target})
                if target != value:
                    change[name] = target
            if previous:
                # Saved first, so a crash before qBittorrent took the values leaves them known as this instance's.
                await _saveRaise(conn, PREFS_SUBJECT, previous, {**applied, WRITTEN_KEY: written})
                if change:
                    await client.set_preferences(change)

    keep = set(chosen) | ({PREFS_SUBJECT} if members else set())
    now = utcNowNaive()
    held = {
        subject
        for subject, entry in state.items()
        if subject not in keep and (now - entry["needed_at"]).total_seconds() < holdSeconds
    }
    restored = await restoreRaises(conn, client, torrents, keep=keep | held)
    return {"raised": raised, "kept": sorted(set(chosen) - set(raised)), "restored": restored}


async def servingNeeds(
    conn: asyncpg.Connection,
    transfers: Dict[str, Dict[str, Dict[str, int]]],
    settings,
    overrides,
    policy,
    selfKey: str,
) -> Dict[str, Set[str]]:
    """
    The torrents members download from this instance now, with their keys, by fetch message
    or by upload in qBittorrent's peer list. Only members of a mesh where raise is on, and
    torrents privacy allows in that mesh, count.
    """
    meshesOf: Dict[str, List[int]] = {}
    for row in await conn.fetch(
        """
        SELECT mm.mesh_id, mm.public_key FROM mesh_members mm JOIN meshes m ON m.id = mm.mesh_id AND m.is_enabled
        WHERE mm.revoked_at IS NULL AND mm.public_key IS DISTINCT FROM $1
          AND NOT EXISTS (SELECT 1 FROM mesh_join_requests j WHERE j.mesh_id = mm.mesh_id)
        """,
        selfKey,
    ):
        if reports.modeIn(settings, overrides, "serve", row["mesh_id"]) and reports.serveSwitchIn(
            settings, overrides, "raise", row["mesh_id"]
        ):
            meshesOf.setdefault(row["public_key"], []).append(row["mesh_id"])
    if not meshesOf:
        return {}
    pairs: Set[Tuple[str, str]] = set()
    for infoHash, members in transfers.items():
        for key, peer in members.items():
            if peer["up_speed"] > 0:
                pairs.add((infoHash, key))
    for row in await conn.fetch(
        "SELECT public_key, info_hash FROM mesh_fetch_in WHERE received_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1)",
        float(FETCH_IN_FRESH_SECONDS),
    ):
        pairs.add((row["info_hash"], row["public_key"]))
    needed: Dict[str, Set[str]] = {}
    allowedCache: Dict[int, Set[str]] = {}
    hashes = sorted({h for h, _k in pairs})
    for infoHash, key in pairs:
        for meshId in meshesOf.get(key, []):
            if meshId not in allowedCache:
                allowedCache[meshId] = await privacy.shareableHashes(conn, hashes, policy, meshId)
            if infoHash in allowedCache[meshId]:
                needed.setdefault(infoHash, set()).add(key)
                break
    return needed


# What is happening right now, for the settings page


async def liveView(conn: asyncpg.Connection, selfKey: Optional[str]) -> Dict[str, Any]:
    """Members downloading from this instance, members it downloads from, and the raised torrents."""
    rows = await conn.fetch(
        """
        SELECT t.info_hash, t.public_key, t.direction, t.bps, t.updated_at,
               (SELECT mm.display_name FROM mesh_members mm WHERE mm.public_key = t.public_key AND mm.revoked_at IS NULL
                ORDER BY mm.mesh_id LIMIT 1) AS name,
               (SELECT r.title FROM releases r WHERE r.info_hash = t.info_hash LIMIT 1) AS title
        FROM mesh_live_transfers t WHERE t.updated_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1)
        ORDER BY t.bps DESC
        """,
        float(FETCH_IN_FRESH_SECONDS),
    )
    requests = await conn.fetch(
        """
        SELECT f.info_hash, f.public_key, MAX(f.received_at) AS received_at,
               (SELECT mm.display_name FROM mesh_members mm WHERE mm.public_key = f.public_key AND mm.revoked_at IS NULL
                ORDER BY mm.mesh_id LIMIT 1) AS name,
               (SELECT r.title FROM releases r WHERE r.info_hash = f.info_hash LIMIT 1) AS title
        FROM mesh_fetch_in f WHERE f.received_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1)
        GROUP BY f.info_hash, f.public_key
        """,
        float(FETCH_IN_FRESH_SECONDS),
    )
    raised = await conn.fetch(
        "SELECT r.subject, r.previous, r.applied, r.raised_at, "
        "(SELECT title FROM releases WHERE info_hash = r.subject LIMIT 1) AS title FROM mesh_upload_raises r "
        "ORDER BY r.raised_at"
    )

    def entry(row, speed):
        return {
            "info_hash": row["info_hash"],
            "title": row["title"],
            "public_key": row["public_key"],
            "name": row["name"],
            "bps": speed,
        }

    uploading = [entry(r, r["bps"]) for r in rows if r["direction"] == "up"]
    shown = {(e["info_hash"], e["public_key"]) for e in uploading}
    for row in requests:
        if (row["info_hash"], row["public_key"]) not in shown:
            uploading.append(entry(row, 0))
    return {
        "uploading": uploading,
        "downloading": [entry(r, r["bps"]) for r in rows if r["direction"] == "down"],
        "raised": [
            {
                "subject": r["subject"],
                "title": r["title"],
                "previous": json.loads(r["previous"]) if isinstance(r["previous"], str) else dict(r["previous"]),
                "applied": json.loads(r["applied"]) if isinstance(r["applied"], str) else dict(r["applied"]),
                "raised_at": r["raised_at"],
            }
            for r in raised
        ],
    }
