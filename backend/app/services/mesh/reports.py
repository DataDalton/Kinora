"""
Safety reports received from mesh members, and the lookups the rest of Kinora uses.

Three record kinds carry them:
- malware names a torrent a member's validator failed for executable files, or one its
  administrator marked fake. This instance checks the torrent's file list itself, see
  verify. Automatic downloads skip it only once that check confirms the report, rank it
  below alternatives while the check is pending, and manual search shows a warning with
  the check's state. Kinora's own validation still runs on every torrent it adds.
- dead names a stalled torrent whose public trackers reported no seeders. Search ranks it
  below every alternative until a newer report, a scrape by this instance, or a source that
  was not already listing seeders before the report shows seeders. See deadHashes.
- indexer.status says a built-in site is up, down or blocked. It is shown as a notice next
  to the indexer and never changes how searches run.

Each received report is one row per mesh, subject and reporting member. Lookups count only
members that are still in a mesh this instance serves, leave out this instance's own
reports where a count of other members is shown, and return nothing while the mesh is off
or the feature's use switch is off. Nothing is ever deleted or blocked outright because of
a report.

With the global switch on, the lookups also count reports fetched from the global mesh, see
globaluse, kept apart as global_reporters and global_down or global_blocked. A global malware
report goes through the same local check, global malware and dead reports count only once the
weights of the trusted keys behind them add up to globaluse.REPORT_MIN_WEIGHT, a dead report
needs several such keys, and a global site notice needs several keys of some age.
"""

import datetime
from typing import Any, Dict, Iterable, List, Literal, Optional, Set

import asyncpg
from fastapi import HTTPException, status

from app.services.mesh.records import Record, isInfoHash

# Switch columns in mesh_settings for each feature.
FEATURES = {
    "malware": ("share_malware", "use_malware"),
    "dead": ("share_dead", "use_dead"),
    "indexer.status": ("share_indexer_status", "use_indexer_status"),
}

# Switch columns for the release facts, see facts. Seeder refresh results are used with the
# release facts, so both kinds share the use switch.
RELEASE_FEATURES = {
    "release.bundle": ("share_releases", "use_releases"),
    "release.seeders": ("refresh_seeders", "use_releases"),
}

# Switch columns for the shared work, see work and searchcache. proactive is a choice rather
# than a record kind, so a mesh can be left out of the proactive indexing split. The splits
# have one switch each, which counts as both share and use.
WORK_FEATURES = {
    "proactive": ("proactive_split", "proactive_split"),
    "rss.poll": ("rss_split", "rss_split"),
    "search.cache": ("share_search_cache", "use_search_cache"),
}

# Switch columns for release convergence and the download speed facts, see convergence.
DOWNLOAD_FEATURES = {
    "release.confirm": ("share_confirmations", "use_confirmations"),
    "release.speed": ("share_speed", "use_speed"),
}

# Switch columns for release truth, shared title matches, subtitle facts, skip markers and
# subtitle delays, see truth, titles, subtitles, markers and offsets.
INSIGHT_FEATURES = {
    "release.truth": ("share_truth", "use_truth"),
    "title.match": ("share_title_matches", "use_title_matches"),
    "subtitle.fact": ("share_subtitles", "use_subtitles"),
    "media.markers": ("share_markers", "use_markers"),
    "subtitle.offset": ("share_subtitle_offsets", "use_subtitle_offsets"),
}

# Every record kind with switches, by kind.
SWITCHES = {**FEATURES, **RELEASE_FEATURES, **WORK_FEATURES, **DOWNLOAD_FEATURES, **INSIGHT_FEATURES}

# Every switch column, each once.
SWITCH_COLUMNS = list(dict.fromkeys(column for pair in SWITCHES.values() for column in pair))

# Features that only use what members published, with a use switch and no record kind of
# their own, by the name a per-mesh choice uses. A mesh whose own choice is off leaves its
# members' facts out of the feature. See reputation and hints.
USE_CHOICES = {"reputation": "use_reputation", "hints": "use_hints"}

# Every column the feature switches page sets, the share and use switches and the use choices.
FEATURE_COLUMNS = SWITCH_COLUMNS + list(USE_CHOICES.values())

# Choices with a mode rather than an on and off switch, by the name a per-mesh choice uses.
# have shares the have list and the qBittorrent address, peers adds members as peers, serve
# lets members download from this instance, and seedhelp re-adds releases from the library
# for them. Each is off or invite, for the invite meshes. peers and serve may also be
# invite_global, which adds the global mesh, see globalpeers. have and seedhelp stay invite only.
MODES = {"have": "have_mode", "peers": "peers_mode", "serve": "serve_mode", "seedhelp": "seed_help_mode"}
MODE_VALUES = ("off", "invite")
GLOBAL_MODES = ("peers", "serve")
INVITE_MODE_VALUES = ("invite", "invite_global")
# Every value a mode in GLOBAL_MODES may take.
GLOBAL_MODE_VALUES = ("off",) + INVITE_MODE_VALUES
MODE_LABELS = {"off": "Off", "invite": "Private meshes", "invite_global": "Private and global"}
InviteMode = Literal[MODE_VALUES]
GlobalMode = Literal[GLOBAL_MODE_VALUES]

# On and off switches for serving members, by the name a per-mesh choice uses. raise lifts
# upload slots and a torrent's upload limit while a member downloads from this instance.
SERVE_SWITCHES = {"raise": "raise_upload_slots"}

# On and off switches for the encrypted settings backup, by the name a per-mesh choice uses.
# backup places this instance's backup with members, backuphold holds members' backups. Both
# apply only in invite meshes, see backup.
BACKUP_SWITCHES = {"backup": "backup_store", "backuphold": "backup_hold"}
# backup_copies stays in the table, and Kinora picks the count itself, see backup.copiesFor.
BACKUP_COLUMNS = ["backup_store", "backup_hold", "backup_hold_cap_kb", "backup_include_key"]
# Bounds of backup_hold_cap_kb, the same as the database check.
BACKUP_HOLD_CAP_KB_MIN = 256
BACKUP_HOLD_CAP_KB_MAX = 65536

# The caps on serving strangers of the global mesh, read with the switches.
GLOBAL_SERVE_COLUMNS = [
    "global_serve_max_peers",
    "global_serve_max_torrents",
    "global_serve_upload_kib",
    "global_serve_limits",
    "global_serve_measure",
]

# The seed help scope, caps and stop rule, read with the switches. The scope is present, which
# only resumes torrents still in qBittorrent, or library, which also re-adds from the library.
SEED_HELP_SCOPES = ("present", "library")
SEED_HELP_SCOPE_LABELS = {"present": "Only torrents still in qBittorrent", "library": "Also re-add from my library"}
# What seed help does to a torrent once its stop rule is reached. The library files stay either way.
SEED_HELP_STOP_ACTIONS = ("pause", "remove")
SEED_HELP_STOP_ACTION_LABELS = {"pause": "Pause the torrent", "remove": "Remove the torrent, keep the files"}
SeedHelpScope = Literal[SEED_HELP_SCOPES]
SeedHelpStopAction = Literal[SEED_HELP_STOP_ACTIONS]
# Bounds of the seed help caps and stop rule by column, the same as the database checks.
SEED_HELP_BOUNDS = {
    "seed_help_max_torrents": (1, 100),
    "seed_help_upload_cap_gb": (1, 100000),
    "seed_help_stop_hours": (1, 8760),
    "seed_help_stop_ratio": (0.1, 100),
}
SEED_HELP_COLUMNS = [
    "seed_help_scope",
    "seed_help_rare",
    "seed_help_max_torrents",
    "seed_help_upload_cap_gb",
    "seed_help_stop_hours",
    "seed_help_stop_ratio",
    "seed_help_stop_action",
]

INDEXER_STATE_LABELS = {"up": "up", "down": "down", "blocked": "blocked by Cloudflare or a similar check"}
MALWARE_REASON_LABELS = {"executable": "executable files", "fake": "a fake release"}

# The name of every record kind and choice above, and of the global only kinds, for the
# settings page, the share preview and the activity log.
KIND_LABELS = {
    "malware": "Malware reports",
    "dead": "Dead torrent reports",
    "indexer.status": "Indexer status",
    "release.bundle": "Release facts",
    "release.seeders": "Seeder refresh",
    "proactive": "Proactive indexing split",
    "rss.poll": "RSS polling split",
    "search.cache": "Search cache",
    "release.confirm": "Release confirmations",
    "release.speed": "Download speed facts",
    "release.truth": "Release truth",
    "title.match": "Title matches",
    "subtitle.fact": "Subtitle facts",
    "media.markers": "Skip markers",
    "subtitle.offset": "Subtitle delays",
    "reputation": "Uploader reputation",
    "hints": "Better-release hints",
    "have": "Have list and qBittorrent address",
    "peers": "Mesh peers for downloads",
    "serve": "Members download from me",
    "seedhelp": "Seed help from the library",
    "raise": "Raise upload slots for members",
    "backup": "Keep my settings with friends",
    "backuphold": "Hold members' settings backups",
    "release.hashed": "Release facts with hashed titles",
    "search.hashed": "Searches of popular titles, by digest",
}

# Choices about using something members publish, where the per-mesh choice reads use and do
# not use. Every other choice reads share and do not share.
USE_ONLY_KINDS = frozenset(USE_CHOICES) | {"peers"}


def kindLabel(kind: str) -> str:
    return KIND_LABELS.get(kind, kind)


def switchCatalog() -> List[Dict[str, Any]]:
    """Each record kind and use choice with its label and the share and use columns it sets."""
    return [
        {"kind": kind, "label": kindLabel(kind), "share": share, "use": use} for kind, (share, use) in SWITCHES.items()
    ] + [
        {"kind": name, "label": kindLabel(name), "share": None, "use": column} for name, column in USE_CHOICES.items()
    ]


def optionList(values: Iterable[str], labels: Dict[str, str]) -> List[Dict[str, str]]:
    return [{"value": value, "label": labels[value]} for value in values]


# The code a manual download refusal carries when mesh members reported the torrent as malware.
MALWARE_CONFIRM_CODE = "mesh_malware_reported"
MALWARE_CONFIRM_MESSAGE = "Mesh members reported this torrent as malware. Confirm the warning to download it anyway"

# Joins a report table aliased r to the meshes and members that still let it count.
_ACTIVE_REPORT_JOIN = """
    JOIN meshes m ON m.id = r.mesh_id AND m.is_enabled
    JOIN mesh_members mm ON mm.mesh_id = r.mesh_id AND mm.public_key = r.author_key AND mm.revoked_at IS NULL
"""
_ACTIVE_REPORT_WHERE = """
    r.expires_at > (NOW() AT TIME ZONE 'UTC')
    AND NOT EXISTS (SELECT 1 FROM mesh_join_requests j WHERE j.mesh_id = r.mesh_id)
"""


def _utc(seconds: int) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).replace(tzinfo=None)


def shortHash(infoHash: str) -> str:
    return infoHash[:8]


async def featureSettings(conn: asyncpg.Connection) -> Dict[str, Any]:
    """
    The mesh switch, this instance's key, every feature switch and every mode, as one dict,
    with the ids of the invite meshes under invite_meshes.
    """
    columns = ", ".join(
        FEATURE_COLUMNS + list(MODES.values()) + list(SERVE_SWITCHES.values()) + SEED_HELP_COLUMNS + BACKUP_COLUMNS
    )
    row = await conn.fetchrow(
        f"SELECT enabled, public_key, global_enabled, {columns}, {', '.join(GLOBAL_SERVE_COLUMNS)} "
        "FROM mesh_settings WHERE id = 1"
    )
    settings = dict(row) if row else {"enabled": False, "public_key": None}
    settings["invite_meshes"] = {r["id"] for r in await conn.fetch("SELECT id FROM meshes WHERE kind = 'invite'")}
    return settings


def useChoiceIn(settings: Dict[str, Any], overrides: Dict[int, Dict[str, bool]], name: str, meshId: int) -> bool:
    """Whether a use choice takes one mesh's facts in. The mesh's own choice wins over the global switch."""
    if not settings.get("enabled"):
        return False
    choice = overrides.get(meshId, {}).get(name)
    if choice is not None:
        return bool(choice)
    return bool(settings.get(USE_CHOICES[name]))


async def useChoiceMeshes(conn: asyncpg.Connection, name: str) -> List[int]:
    """The enabled meshes whose facts a use choice takes in now, empty while the mesh is off."""
    settings = await featureSettings(conn)
    if not settings.get("enabled"):
        return []
    overrides = await kindOverrides(conn)
    meshIds = [r["id"] for r in await conn.fetch("SELECT id FROM meshes WHERE is_enabled")]
    return [m for m in meshIds if useChoiceIn(settings, overrides, name, m)]


def modeIn(settings: Dict[str, Any], overrides: Dict[int, Dict[str, bool]], name: str, meshId: int) -> bool:
    """
    Whether a mode choice is on in one mesh. The mesh's own choice wins, the global mode is
    the default, and nothing is on while the mesh is off. Every mesh now is an invite mesh,
    so the invite mode turns it on in all of them.
    """
    if not settings.get("enabled"):
        return False
    choice = overrides.get(meshId, {}).get(name)
    if choice is not None:
        return bool(choice)
    return settings.get(MODES[name]) in INVITE_MODE_VALUES


def modeAnywhere(settings: Dict[str, Any], overrides: Dict[int, Dict[str, bool]], name: str) -> bool:
    if not settings.get("enabled"):
        return False
    return settings.get(MODES[name]) in INVITE_MODE_VALUES or any(choices.get(name) for choices in overrides.values())


def globalMode(settings: Dict[str, Any], name: str) -> bool:
    """
    Whether a mode choice reaches the global mesh too. It needs the mesh on, the global switch
    on and the mode set to invite_global. Only peers and serve have a global value.
    """
    return (
        name in GLOBAL_MODES
        and bool(settings.get("enabled"))
        and bool(settings.get("global_enabled"))
        and settings.get(MODES[name]) == "invite_global"
    )


def serveSwitchIn(settings: Dict[str, Any], overrides: Dict[int, Dict[str, bool]], name: str, meshId: int) -> bool:
    """Whether a serving switch is on in one mesh. The mesh's own choice wins over the global switch."""
    if not settings.get("enabled"):
        return False
    choice = overrides.get(meshId, {}).get(name)
    if choice is not None:
        return bool(choice)
    return bool(settings.get(SERVE_SWITCHES[name]))


def backupSwitchIn(settings: Dict[str, Any], overrides: Dict[int, Dict[str, bool]], name: str, meshId: int) -> bool:
    """
    Whether a backup switch is on in one mesh. Only an invite mesh ever has it on. The mesh's
    own choice wins over the global switch.
    """
    if not settings.get("enabled") or meshId not in settings.get("invite_meshes", ()):
        return False
    choice = overrides.get(meshId, {}).get(name)
    if choice is not None:
        return bool(choice)
    return bool(settings.get(BACKUP_SWITCHES[name]))


def featureOn(settings: Dict[str, Any], kind: str, use: bool) -> bool:
    """Whether a feature's share (use=False) or use (use=True) switch is on while the mesh is on."""
    column = SWITCHES[kind][1 if use else 0]
    return bool(settings.get("enabled")) and bool(settings.get(column))


async def kindOverrides(conn: asyncpg.Connection) -> Dict[int, Dict[str, bool]]:
    """Per-mesh share choices for record kinds, by mesh id and kind."""
    result: Dict[int, Dict[str, bool]] = {}
    for row in await conn.fetch("SELECT mesh_id, kind, share FROM mesh_share_overrides"):
        result.setdefault(row["mesh_id"], {})[row["kind"]] = row["share"]
    return result


def shareSwitchIn(settings: Dict[str, Any], overrides: Dict[int, Dict[str, bool]], kind: str, meshId: int) -> bool:
    """
    Whether this instance shares a kind in one mesh. The mesh's own choice wins, the global
    share switch is the default, and nothing is shared while the mesh is off. A kind without
    a global switch shares unless the mesh turned it off.
    """
    if not settings.get("enabled"):
        return False
    choice = overrides.get(meshId, {}).get(kind)
    if choice is not None:
        return bool(choice)
    if kind in SWITCHES:
        return bool(settings.get(SWITCHES[kind][0]))
    return True


def shareSwitchAnywhere(settings: Dict[str, Any], overrides: Dict[int, Dict[str, bool]], kind: str) -> bool:
    """Whether some mesh shares the kind, by its own choice or the global switch."""
    if not settings.get("enabled"):
        return False
    if kind in SWITCHES and settings.get(SWITCHES[kind][0]):
        return True
    return any(choices.get(kind) for choices in overrides.values())


# Receiving


async def applyReport(conn: asyncpg.Connection, meshId: int, record: Record) -> None:
    """Store a safety record that membership.storeRecord accepted, inside its transaction."""
    body = record.body
    created = _utc(record.created)
    expires = _utc(record.expires)
    if record.kind == "malware":
        # A report from another member is checked locally, see verify. A finished check
        # gives the new report its verdict at once.
        checked = await conn.fetchval(
            "SELECT state FROM mesh_malware_checks WHERE info_hash = $1 AND state IN ('confirmed', 'unconfirmed')",
            body["info_hash"],
        )
        verdict = "pending"
        if checked == "confirmed":
            verdict = "confirmed"
        elif checked == "unconfirmed":
            verdict = "contradicted" if body["reason"] == "executable" else "unverifiable"
        await conn.execute(
            """
            INSERT INTO mesh_malware_reports
                (mesh_id, info_hash, author_key, reason, first_reported_at, last_reported_at, expires_at, verdict)
            VALUES ($1, $2, $3, $4, $5, $5, $6, $7)
            ON CONFLICT (mesh_id, info_hash, author_key, reason) DO UPDATE SET
                first_reported_at = LEAST(mesh_malware_reports.first_reported_at, EXCLUDED.first_reported_at),
                last_reported_at = GREATEST(mesh_malware_reports.last_reported_at, EXCLUDED.last_reported_at),
                expires_at = GREATEST(mesh_malware_reports.expires_at, EXCLUDED.expires_at)
            """,
            meshId,
            body["info_hash"],
            record.author,
            body["reason"],
            created,
            expires,
            verdict,
        )
        selfKey = await conn.fetchval("SELECT public_key FROM mesh_settings WHERE id = 1")
        if record.author != selfKey:
            from app.services.mesh import verify

            await verify.enqueue(conn, body["info_hash"])
    elif record.kind == "dead":
        # Only the member's newest report counts, so a later one showing seeders replaces it.
        await conn.execute(
            """
            INSERT INTO mesh_dead_reports
                (mesh_id, info_hash, author_key, seeders, leechers, seq, reported_at, expires_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            ON CONFLICT (mesh_id, info_hash, author_key) DO UPDATE SET
                seeders = EXCLUDED.seeders, leechers = EXCLUDED.leechers, seq = EXCLUDED.seq,
                reported_at = EXCLUDED.reported_at, expires_at = EXCLUDED.expires_at
            WHERE mesh_dead_reports.seq < EXCLUDED.seq
            """,
            meshId,
            body["info_hash"],
            record.author,
            body["seeders"],
            body["leechers"],
            record.seq,
            created,
            expires,
        )
    elif record.kind == "indexer.status":
        await conn.execute(
            """
            INSERT INTO mesh_indexer_reports (mesh_id, site, author_key, state, seq, reported_at, expires_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            ON CONFLICT (mesh_id, site, author_key) DO UPDATE SET
                state = EXCLUDED.state, seq = EXCLUDED.seq,
                reported_at = EXCLUDED.reported_at, expires_at = EXCLUDED.expires_at
            WHERE mesh_indexer_reports.seq < EXCLUDED.seq
            """,
            meshId,
            body["site"],
            record.author,
            body["state"],
            record.seq,
            created,
            expires,
        )


def describe(record: Record, received: bool) -> Optional[str]:
    """The activity log text for a safety record received from a member or shared by this instance."""
    body = record.body
    if record.kind == "malware":
        reason = MALWARE_REASON_LABELS[body["reason"]]
        if received:
            return f"A member reported torrent {shortHash(body['info_hash'])} as malware, for {reason}"
        return f"Shared a malware report for torrent {shortHash(body['info_hash'])}, for {reason}"
    if record.kind == "dead":
        counts = f"{body['seeders']} seeders and {body['leechers']} leechers"
        if received:
            return f"A member reported torrent {shortHash(body['info_hash'])} as dead. Its trackers listed {counts}"
        return f"Shared a dead torrent report for {shortHash(body['info_hash'])}. Its trackers listed {counts}"
    if record.kind == "indexer.status":
        state = INDEXER_STATE_LABELS[body["state"]]
        if received:
            return f"A member reported that {body['site']} is {state}"
        return f"Shared that {body['site']} is {state}"
    return None


# Lookups


def _hashes(values: Iterable[Optional[str]]) -> List[str]:
    return sorted({v.lower() for v in values if isinstance(v, str) and isInfoHash(v.lower())})


async def malwareReports(conn: asyncpg.Connection, infoHashes: Iterable[Optional[str]]) -> Dict[str, Dict[str, Any]]:
    """
    Malware reports from other members for each hash that has any, with the number of
    distinct reporting members, the reasons, and the first and last report times.
    """
    hashes = _hashes(infoHashes)
    if not hashes:
        return {}
    settings = await featureSettings(conn)
    if not featureOn(settings, "malware", use=True):
        return {}
    rows = await conn.fetch(
        f"""
        SELECT r.info_hash, COUNT(DISTINCT r.author_key) AS reporters,
               ARRAY_AGG(DISTINCT r.reason ORDER BY r.reason) AS reasons,
               MIN(r.first_reported_at) AS first_reported_at, MAX(r.last_reported_at) AS last_reported_at,
               COUNT(DISTINCT r.author_key) FILTER (WHERE r.verdict = 'contradicted') AS contradicted,
               MAX(c.state) AS check_state
        FROM mesh_malware_reports r {_ACTIVE_REPORT_JOIN}
        LEFT JOIN mesh_malware_checks c ON c.info_hash = r.info_hash
        WHERE r.info_hash = ANY($1::text[]) AND r.author_key IS DISTINCT FROM $2 AND {_ACTIVE_REPORT_WHERE}
        GROUP BY r.info_hash
        """,
        hashes,
        settings.get("public_key"),
    )
    from app.services.mesh import globaluse
    from app.services.mesh.verify import verificationLabel

    found = {
        r["info_hash"]: {
            "reporters": r["reporters"],
            "global_reporters": 0,
            "global_weighty": False,
            "reasons": list(r["reasons"]),
            "first_reported_at": r["first_reported_at"],
            "last_reported_at": r["last_reported_at"],
            # confirmed, unconfirmed or pending, from this instance's own check of the file list
            "verification": verificationLabel(r["check_state"]),
            "contradicted": r["contradicted"],
        }
        for r in rows
    }
    fromGlobal = await globaluse.globalMalware(conn, hashes, settings)
    if fromGlobal:
        checks = {
            r["info_hash"]: r["state"]
            for r in await conn.fetch(
                "SELECT info_hash, state FROM mesh_malware_checks WHERE info_hash = ANY($1::text[])", list(fromGlobal)
            )
        }
        for infoHash, entry in fromGlobal.items():
            current = found.setdefault(
                infoHash,
                {
                    "reporters": 0,
                    "global_reporters": 0,
                    "global_weighty": False,
                    "reasons": [],
                    "first_reported_at": entry["first_reported_at"],
                    "last_reported_at": entry["last_reported_at"],
                    "verification": verificationLabel(checks.get(infoHash)),
                    "contradicted": 0,
                },
            )
            current["global_reporters"] = entry["reporters"]
            current["global_weighty"] = bool(entry["weighty"])
            current["reasons"] = sorted(set(current["reasons"]) | {r for r in entry["reasons"] if r})
            current["first_reported_at"] = min(current["first_reported_at"], entry["first_reported_at"])
            current["last_reported_at"] = max(current["last_reported_at"], entry["last_reported_at"])
    return found


def malwareCounts(report: Optional[Dict[str, Any]]) -> bool:
    """
    Whether a malware report may hold an automatic download or rank its release lower. A
    member's report does, a global one only once its keys weigh enough together, and any report
    this instance's own check confirmed does. Every report still warns.
    """
    return bool(
        report and (report["reporters"] > 0 or report["global_weighty"] or report["verification"] == "confirmed")
    )


async def isMalwareReported(conn: asyncpg.Connection, infoHash: Optional[str]) -> bool:
    """Whether another member reported the torrent, checked or not. Manual downloads ask for confirmation."""
    return bool(await malwareReports(conn, [infoHash]))


async def requireMalwareConfirmation(
    conn: asyncpg.Connection, infoHash: Optional[str], confirmed: bool, username: Optional[str], subject: str
) -> None:
    """
    Refuse a manual download of a torrent mesh members reported as malware until the user
    confirms the warning. The refusal is a 409 whose detail carries MALWARE_CONFIRM_CODE. A
    confirmed download is logged with the user and the subject, a link or a release title.
    """
    if not await isMalwareReported(conn, infoHash):
        return
    if not confirmed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": MALWARE_CONFIRM_CODE, "message": MALWARE_CONFIRM_MESSAGE},
        )
    print(
        f"Manual download of a torrent mesh members reported as malware confirmed by "
        f"{username or 'unknown user'}. {subject}"
    )


async def isMalwareConfirmed(conn: asyncpg.Connection, infoHash: Optional[str]) -> bool:
    """Whether a report was confirmed by this instance's own check. Only then do automatic downloads skip it."""
    report = (await malwareReports(conn, [infoHash])).get((infoHash or "").lower())
    return bool(report and report["verification"] == "confirmed")


async def deadHashes(conn: asyncpg.Connection, infoHashes: Iterable[Optional[str]]) -> Set[str]:
    """
    The hashes whose newest dead report, from any member including this instance, lists no
    seeders. A report stops counting once one of these shows seeders after it:
    - a newer dead record from any member, which becomes the newest report
    - a tracker scrape by this instance
    - a source whose current run of listings with seeders began after the report

    The last rule leaves out every source that was already listing seeders before the report,
    since a site that kept showing seeders while the trackers had none serves outdated counts.
    A source counts again once it lists the release with no seeders and later with seeders.
    """
    hashes = _hashes(infoHashes)
    if not hashes:
        return set()
    settings = await featureSettings(conn)
    if not featureOn(settings, "dead", use=True):
        return set()
    rows = await conn.fetch(
        f"""
        WITH latest AS (
            SELECT DISTINCT ON (r.info_hash) r.info_hash, r.seeders, r.reported_at
            FROM mesh_dead_reports r {_ACTIVE_REPORT_JOIN}
            WHERE r.info_hash = ANY($1::text[]) AND {_ACTIVE_REPORT_WHERE}
            ORDER BY r.info_hash, r.reported_at DESC, r.seq DESC
        )
        SELECT l.info_hash FROM latest l
        WHERE l.seeders = 0
          AND NOT EXISTS (
              SELECT 1 FROM releases rl
              WHERE rl.info_hash = l.info_hash
                AND (
                    rl.scrape_seeded_at > l.reported_at
                    OR EXISTS (
                        SELECT 1 FROM jsonb_each(COALESCE(rl.seed_sources, '{{}}'::jsonb)) s
                        WHERE jsonb_typeof(s.value) = 'number'
                          AND s.value::text::numeric > EXTRACT(EPOCH FROM l.reported_at)
                    )
                )
          )
        """,
        hashes,
    )
    from app.services.mesh import globaluse

    return {r["info_hash"] for r in rows} | await globaluse.globalDead(conn, hashes, settings)


async def releaseFlags(conn: asyncpg.Connection, infoHashes: Iterable[Optional[str]]) -> Dict[str, Dict[str, Any]]:
    """Malware and dead flags for every hash that has either, for search results."""
    hashes = _hashes(infoHashes)
    malware = await malwareReports(conn, hashes)
    dead = await deadHashes(conn, hashes)
    return {h: {"malware": malware.get(h), "dead": h in dead} for h in hashes if h in malware or h in dead}


async def indexerNotices(conn: asyncpg.Connection) -> Dict[str, Dict[str, int]]:
    """Per site, how many other members currently report it down or blocked."""
    settings = await featureSettings(conn)
    if not featureOn(settings, "indexer.status", use=True):
        return {}
    rows = await conn.fetch(
        f"""
        WITH latest AS (
            SELECT DISTINCT ON (r.site, r.author_key) r.site, r.state
            FROM mesh_indexer_reports r {_ACTIVE_REPORT_JOIN}
            WHERE r.author_key IS DISTINCT FROM $1 AND {_ACTIVE_REPORT_WHERE}
            ORDER BY r.site, r.author_key, r.reported_at DESC, r.seq DESC
        )
        SELECT site,
               COUNT(*) FILTER (WHERE state = 'down') AS down,
               COUNT(*) FILTER (WHERE state = 'blocked') AS blocked
        FROM latest GROUP BY site
        HAVING COUNT(*) FILTER (WHERE state IN ('down', 'blocked')) > 0
        """,
        settings.get("public_key"),
    )
    from app.services.mesh import globaluse

    notices = {r["site"]: {"down": r["down"], "blocked": r["blocked"]} for r in rows}
    # Global counts are added only for a site global nodes report a problem with.
    for site, counts in (await globaluse.globalIndexerNotices(conn, settings)).items():
        entry = notices.setdefault(site, {"down": 0, "blocked": 0})
        entry["global_down"] = counts["down"]
        entry["global_blocked"] = counts["blocked"]
    return notices


async def removeExpired(conn: asyncpg.Connection) -> None:
    """Delete received reports past their record's lifetime."""
    for table in ("mesh_malware_reports", "mesh_dead_reports", "mesh_indexer_reports"):
        await conn.execute(f"DELETE FROM {table} WHERE expires_at <= (NOW() AT TIME ZONE 'UTC')")
