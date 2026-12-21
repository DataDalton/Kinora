"""
Kinora mesh settings, meshes, invites, members, indexer sharing and the activity log.

Everything here is administration. The mesh node, which runs inside gluetun's network,
does the connecting and syncing, and reads what this API writes.
"""

import datetime
from typing import Any, Dict, List, Literal, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, create_model

from app.services.indexers.names import BUILTIN_INDEXERS
from app.api.v1.endpoints.auth import check_media_permission, get_current_user, require_permission
from app.core.permissions import mediaPermission
from app.db import get_db, get_statement_db
from app.services.mesh import (
    backup,
    globalrecords,
    globalserve,
    globaluse,
    health,
    hints,
    holds,
    keys,
    membership,
    peers,
    preview,
    privacy,
    protocol,
    records,
    reports,
    reputation,
    searchcache,
    seedhelp,
    serve,
    versions,
)
from app.services.mesh.identity import loadIdentity
from app.services.mesh.records import RecordError
from app.core.clock import utcNowNaive

router = APIRouter()

PERMISSION = "system.settings"
# Download holds belong to the download pipeline, so they follow the downloads permission.
HOLDS_PERMISSION = "system.downloads"

NODE_STALE_SECONDS = membership.NODE_STALE_SECONDS
# Shown once the heartbeat stops. The node cannot write it itself, because a node whose VPN
# container was recreated has lost its network along with the database.
NODE_GONE_ERROR = (
    "The mesh node stopped reporting. If the VPN container was recreated or updated, run docker compose up -d"
)


# Every share and use switch in mesh_settings, for the safety reports, release facts, shared
# work, download facts and release insight, and the use choices for reputation and hints.
FEATURE_COLUMNS = reports.FEATURE_COLUMNS

# The serving choices, the seed help caps and its stop rule in mesh_settings.
SERVE_COLUMNS = ["serve_mode", "raise_upload_slots", "seed_help_mode"] + reports.SEED_HELP_COLUMNS

# The caps on serving strangers of the global mesh, with the bounds the database allows.
GLOBAL_SERVE_BOUNDS = globalserve.CAP_BOUNDS


def _refuse(error: Exception) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))


async def _meshPort(conn: asyncpg.Connection) -> Optional[int]:
    from app.services.automation_settings import loadAutomation

    return (await loadAutomation(conn))["mesh_forwarded_port"]


@router.get("")
async def mesh_overview(
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Pool = Depends(get_statement_db),
):
    """Mesh state for the settings page, with whether it runs or is paused, identity, node health, port and meshes."""
    from app.services.gluetun import get_gluetun_client, portStatus

    settings = await conn.fetchrow("SELECT * FROM mesh_settings WHERE id = 1")
    port = await _meshPort(conn)
    gluetun = await get_gluetun_client()
    mode = await gluetun.get_port_forwarding_mode() if gluetun else None
    openPorts = await gluetun.get_forwarded_ports() if gluetun else []
    portOpen = bool(port and port in openPorts)
    nodeSeen = settings["node_seen_at"]
    nodeRunning = bool(nodeSeen and (utcNowNaive() - nodeSeen).total_seconds() < NODE_STALE_SECONDS)
    meshes = await conn.fetch(
        """
        SELECT m.id, m.name, m.mesh_uid, m.is_enabled, m.leave_requested_at,
               (j.mesh_id IS NOT NULL) AS pending, j.last_error AS join_error,
               COUNT(mm.id) FILTER (WHERE mm.revoked_at IS NULL) AS member_count,
               COUNT(mm.id) FILTER (
                   WHERE mm.revoked_at IS NULL AND mm.last_seen_at > NOW() - INTERVAL '5 minutes'
               ) AS online_count,
               BOOL_OR(
                   mm.public_key = $1 AND (mm.is_admin OR mm.is_owner OR mm.is_coowner) AND mm.revoked_at IS NULL
               ) AS is_admin,
               BOOL_OR(mm.public_key = $1 AND mm.is_owner AND mm.revoked_at IS NULL) AS is_owner,
               BOOL_OR(mm.public_key = $1 AND mm.is_coowner AND mm.revoked_at IS NULL) AS is_coowner,
               BOOL_OR(mm.public_key = $1 AND mm.revoked_at IS NULL) AS is_member
        FROM meshes m
        LEFT JOIN mesh_join_requests j ON j.mesh_id = m.id
        LEFT JOIN mesh_members mm ON mm.mesh_id = m.id
        GROUP BY m.id, j.mesh_id, j.last_error
        ORDER BY m.name
        """,
        settings["public_key"],
    )
    return {
        # Whether the mesh runs, from the meshes, the global switch and the pause.
        "enabled": settings["enabled"],
        "paused": settings["paused"],
        "run_wanted": await membership.runWanted(conn),
        "global_enabled": settings["global_enabled"],
        "display_name": settings["display_name"],
        "public_key": settings["public_key"],
        "retired_key": (
            {
                "public_key": settings["retired_public_key"],
                "reason": settings["retired_reason"],
                "retired_at": settings["retired_at"],
            }
            if settings["retired_public_key"]
            else None
        ),
        # Kept key.revoke records of keys this instance rotated away from, not published yet.
        "pending_revocations": await keys.pendingRevocations(conn),
        "node": {
            "running": nodeRunning,
            "host": settings["node_host"] if nodeRunning else None,
            "port": settings["node_port"] if nodeRunning else None,
            "error": settings["node_error"] if nodeRunning or not nodeSeen else NODE_GONE_ERROR,
        },
        "port": {
            "configured": port,
            "open": portOpen,
            # Whether the port works from outside, with the reason when it does not.
            **await portStatus(port, openPorts, gluetun, mode),
            # The mesh needs a second forwarded port. Providers gluetun forwards for itself
            # assign it there, and ones with static ports have it entered here.
            "mode": mode,
        },
        "features": {column: settings[column] for column in FEATURE_COLUMNS},
        # Each record kind and use choice with its label and the columns its switches set.
        "feature_switches": reports.switchCatalog(),
        "peers": {"have_mode": settings["have_mode"], "peers_mode": settings["peers_mode"]},
        # The values past off that mesh peers and serving may take.
        "global_mode_options": reports.optionList(reports.INVITE_MODE_VALUES, reports.MODE_LABELS),
        "serve": {column: settings[column] for column in SERVE_COLUMNS},
        "search_cache": {
            "hours": settings["search_cache_hours"],
            "manual": settings["search_cache_manual"],
            "min_hours": searchcache.MIN_HOURS,
            "max_hours": searchcache.MAX_HOURS,
        },
        "meshes": [
            {
                "id": m["id"],
                "name": m["name"],
                "pending": m["pending"],
                "join_error": m["join_error"],
                "is_admin": bool(m["is_admin"]),
                "is_owner": bool(m["is_owner"]),
                "is_coowner": bool(m["is_coowner"]),
                # This instance's key no longer belongs to the mesh, after a removal or a self-revoke.
                "key_ended": not m["pending"] and not m["is_member"],
                "leaving": m["leave_requested_at"] is not None,
                "member_count": m["member_count"],
                "online_count": m["online_count"],
            }
            for m in meshes
        ],
    }


class MeshSettingsUpdate(BaseModel):
    display_name: Optional[str] = Field(None, max_length=64)
    port: Optional[int] = Field(None, ge=1, le=65535)


@router.put("/settings")
async def update_mesh_settings(
    body: MeshSettingsUpdate,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Pool = Depends(get_statement_db),
):
    """Name this instance and set the mesh's forwarded port."""
    from app.api.v1.endpoints.downloads import applyVpnPortsNow
    from app.services.automation_settings import enabledClientRow, mergeAutomation

    name = (body.display_name or "").strip() or None
    if name and not name.isprintable():
        raise _refuse(ValueError("The instance name can only use printable characters"))
    await conn.execute("UPDATE mesh_settings SET display_name = $1, updated_at = NOW() WHERE id = 1", name)

    row = await enabledClientRow(conn)
    if row:
        automation = mergeAutomation(row["automation_settings"])
        if body.port and body.port == automation["vpn_forwarded_port"]:
            raise _refuse(ValueError("The mesh needs a different port from qBittorrent's"))
        if automation["mesh_forwarded_port"] != body.port:
            automation["mesh_forwarded_port"] = body.port
            await conn.execute(
                "UPDATE download_clients SET automation_settings = $1::jsonb, updated_at = NOW() WHERE id = $2",
                automation,
                row["id"],
            )
            await applyVpnPortsNow(automation)
    return {"success": True}


class MeshPause(BaseModel):
    paused: bool


@router.put("/pause")
async def pause_mesh(
    body: MeshPause,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Pause everything the mesh does, or resume it. Meshes and the global switch stay as they are."""
    if not body.paused:
        await loadIdentity(create=True)
    await conn.execute("UPDATE mesh_settings SET paused = $1, updated_at = NOW() WHERE id = 1", body.paused)
    running = await membership.syncRunFlag(conn)
    return {"success": True, "enabled": running, "paused": body.paused}


# One optional switch per feature column. A switch left out keeps its current value.
MeshFeaturesUpdate = create_model(
    "MeshFeaturesUpdate", **{column: (Optional[bool], None) for column in FEATURE_COLUMNS}
)


@router.put("/features")
async def update_mesh_features(
    body: MeshFeaturesUpdate,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Turn sharing and using each report kind, the release facts, the shared work and the speed facts on or off."""
    current = await conn.fetchrow(f"SELECT {', '.join(FEATURE_COLUMNS)} FROM mesh_settings WHERE id = 1")
    values = {column: current[column] for column in FEATURE_COLUMNS}
    values.update({k: v for k, v in body.model_dump().items() if v is not None})
    assignments = ", ".join(f"{column} = ${i + 1}" for i, column in enumerate(FEATURE_COLUMNS))
    await conn.execute(
        f"UPDATE mesh_settings SET {assignments}, updated_at = NOW() WHERE id = 1",
        *(values[column] for column in FEATURE_COLUMNS),
    )
    return {"success": True}


class PeerModesUpdate(BaseModel):
    # Off, or invite for the invite meshes. The have list stays invite only, and mesh peers may
    # also be invite_global, which adds the global mesh.
    have_mode: reports.InviteMode
    peers_mode: reports.GlobalMode


@router.put("/peers")
async def update_peer_modes(
    body: PeerModesUpdate,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Choose whether the have list is shared and whether members are added as peers to downloads."""
    await conn.execute(
        "UPDATE mesh_settings SET have_mode = $1, peers_mode = $2, updated_at = NOW() WHERE id = 1",
        body.have_mode,
        body.peers_mode,
    )
    return {"success": True}


class ServeUpdate(BaseModel):
    # Off, or invite for the invite meshes, or invite_global, which adds strangers of the global
    # mesh within the global caps. Seed help stays invite only.
    serve_mode: reports.GlobalMode
    raise_upload_slots: bool
    seed_help_mode: reports.InviteMode
    # present only resumes torrents still in qBittorrent, library also re-adds from the library.
    seed_help_scope: reports.SeedHelpScope
    seed_help_rare: bool
    seed_help_max_torrents: int = Field(
        ...,
        ge=reports.SEED_HELP_BOUNDS["seed_help_max_torrents"][0],
        le=reports.SEED_HELP_BOUNDS["seed_help_max_torrents"][1],
    )
    # Null is no cap.
    seed_help_upload_cap_gb: Optional[int] = Field(
        None,
        ge=reports.SEED_HELP_BOUNDS["seed_help_upload_cap_gb"][0],
        le=reports.SEED_HELP_BOUNDS["seed_help_upload_cap_gb"][1],
    )
    # Either stop rule, or both, or neither.
    seed_help_stop_hours: Optional[int] = Field(
        None,
        ge=reports.SEED_HELP_BOUNDS["seed_help_stop_hours"][0],
        le=reports.SEED_HELP_BOUNDS["seed_help_stop_hours"][1],
    )
    seed_help_stop_ratio: Optional[float] = Field(
        None,
        ge=reports.SEED_HELP_BOUNDS["seed_help_stop_ratio"][0],
        le=reports.SEED_HELP_BOUNDS["seed_help_stop_ratio"][1],
    )
    seed_help_stop_action: reports.SeedHelpStopAction


@router.put("/serve")
async def update_serving(
    body: ServeUpdate,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Choose whether members may download from this instance, raise its upload slots, and seed help with its caps."""
    values = body.model_dump()
    assignments = ", ".join(f"{column} = ${i + 1}" for i, column in enumerate(SERVE_COLUMNS))
    await conn.execute(
        f"UPDATE mesh_settings SET {assignments}, updated_at = NOW() WHERE id = 1",
        *(values[column] for column in SERVE_COLUMNS),
    )
    return {"success": True}


@router.get("/serving")
async def serving_state(
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """What happens right now between this instance and its members, and every torrent seed help re-added."""
    row = await conn.fetchrow("SELECT public_key, seed_help_scope FROM mesh_settings WHERE id = 1")
    live = await serve.liveView(conn, row["public_key"])
    return {
        **live,
        "seed_help": await seedhelp.listView(conn),
        "seed_help_scope": row["seed_help_scope"],
        "seed_help_scopes": reports.optionList(reports.SEED_HELP_SCOPES, reports.SEED_HELP_SCOPE_LABELS),
        "seed_help_stop_actions": reports.optionList(
            reports.SEED_HELP_STOP_ACTIONS, reports.SEED_HELP_STOP_ACTION_LABELS
        ),
        "seed_help_bounds": {
            column: {"min": low, "max": high} for column, (low, high) in reports.SEED_HELP_BOUNDS.items()
        },
        "fairness_days": serve.FAIRNESS_DAYS,
    }


class SearchCacheUpdate(BaseModel):
    hours: int = Field(..., ge=searchcache.MIN_HOURS, le=searchcache.MAX_HOURS)
    manual: bool


@router.put("/search-cache")
async def update_search_cache(
    body: SearchCacheUpdate,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Set how long a member's search counts in the cache, and whether interactive searches use it."""
    await conn.execute(
        "UPDATE mesh_settings SET search_cache_hours = $1, search_cache_manual = $2, updated_at = NOW() WHERE id = 1",
        body.hours,
        body.manual,
    )
    return {"success": True}


class MeshCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)


@router.post("/meshes")
async def create_mesh(
    body: MeshCreate,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    identity = await loadIdentity(create=True)
    try:
        meshId = await membership.createMesh(conn, identity, body.name)
    except membership.MeshError as e:
        raise _refuse(e)
    return {"id": meshId}


class MeshJoin(BaseModel):
    code: str = Field(..., min_length=1, max_length=8000)


@router.post("/join")
async def join_mesh(
    body: MeshJoin,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    identity = await loadIdentity(create=True)
    try:
        meshId = await membership.joinMesh(conn, identity, body.code)
    except membership.MeshError as e:
        raise _refuse(e)
    return {"id": meshId}


async def _meshOr404(conn: asyncpg.Connection, meshId: int):
    mesh = await conn.fetchrow("SELECT id, name, owner_key, mesh_uid FROM meshes WHERE id = $1", meshId)
    if not mesh:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mesh not found")
    return mesh


@router.get("/meshes/{meshId}")
async def mesh_detail(
    meshId: int,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    mesh = await _meshOr404(conn, meshId)
    selfKey = await conn.fetchval("SELECT public_key FROM mesh_settings WHERE id = 1")
    members = await membership.memberList(conn, meshId)
    powers = await membership.ownerPowers(conn, meshId, selfKey) if selfKey else {"owner": False, "coowner": False}
    invites = await conn.fetch(
        """
        SELECT id, max_uses, uses, expires_at, created_at FROM mesh_invites
        WHERE mesh_id = $1 AND revoked_at IS NULL AND expires_at > NOW() AND uses < max_uses
        ORDER BY created_at DESC
        """,
        meshId,
    )
    online = utcNowNaive() - datetime.timedelta(minutes=5)
    speeds = await peers.memberSpeeds(conn, [m["public_key"] for m in members if m["public_key"] != selfKey])
    peerAddresses = {
        r["author_key"]
        for r in await conn.fetch(
            "SELECT author_key FROM mesh_peer_addresses WHERE mesh_id = $1 AND expires_at > NOW()", meshId
        )
    }
    haveCounts = {
        r["author_key"]: r["n"]
        for r in await conn.fetch(
            "SELECT author_key, COUNT(*) AS n FROM mesh_have WHERE mesh_id = $1 AND expires_at > NOW() "
            "GROUP BY author_key",
            meshId,
        )
    }
    serving = {
        r["author_key"]: r
        for r in await conn.fetch(
            "SELECT author_key, serving, reseed FROM mesh_peer_serve WHERE mesh_id = $1 AND expires_at > NOW()", meshId
        )
    }
    fairness = await serve.balances(conn, [m["public_key"] for m in members if m["public_key"] != selfKey])
    live: Dict[str, Dict[str, int]] = {}
    for row in await conn.fetch(
        "SELECT public_key, direction, SUM(bps)::bigint AS bps FROM mesh_live_transfers "
        "WHERE updated_at > NOW() - make_interval(secs => $1) GROUP BY public_key, direction",
        float(serve.FETCH_IN_FRESH_SECONDS),
    ):
        live.setdefault(row["public_key"], {})[row["direction"]] = row["bps"]
    return {
        "id": mesh["id"],
        "name": mesh["name"],
        "self_is_owner": powers["owner"],
        "self_is_coowner": powers["coowner"],
        "members": [
            {
                "public_key": m["public_key"],
                "name": m["display_name"],
                "is_admin": m["is_admin"] or m["is_owner"] or m["is_coowner"],
                "is_owner": m["is_owner"],
                "is_coowner": m["is_coowner"],
                "is_self": m["public_key"] == selfKey,
                "online": bool(m["last_seen_at"] and m["last_seen_at"] > online),
                "last_seen_at": m["last_seen_at"],
                "revoked": m["revoked_at"] is not None,
                "rotated_to": m["rotated_to"],
                # What this instance measured about the member, and what it shares for peer intros.
                "speed": speeds.get(m["public_key"]),
                "shares_peers": m["public_key"] in peerAddresses,
                "have_count": haveCounts.get(m["public_key"], 0),
                # Whether the member lets members download from it, and re-adds releases.
                "serves": bool(serving.get(m["public_key"]) and serving[m["public_key"]]["serving"]),
                "reseeds": bool(serving.get(m["public_key"]) and serving[m["public_key"]]["reseed"]),
                # What this instance uploaded to and downloaded from the member, and the speeds now.
                "fairness": fairness.get(m["public_key"]),
                "live": live.get(m["public_key"]),
            }
            for m in members
        ],
        "invites": [dict(i) for i in invites],
        # Members refused for naming another major protocol version, who need to update Kinora.
        "members_need_update": await versions.membersNeedingUpdate(conn, meshId),
    }


class InviteCreate(BaseModel):
    expires_hours: int = Field(48, ge=1, le=720)
    max_uses: int = Field(1, ge=1, le=50)


@router.post("/meshes/{meshId}/invites")
async def create_invite(
    meshId: int,
    body: InviteCreate,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    await _meshOr404(conn, meshId)
    identity = await loadIdentity(create=True)
    try:
        code = await membership.createInvite(conn, identity, meshId, body.expires_hours, body.max_uses)
    except membership.MeshError as e:
        raise _refuse(e)
    return {"code": code}


@router.delete("/meshes/{meshId}/invites/{inviteId}")
async def revoke_invite(
    meshId: int,
    inviteId: int,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    await _meshOr404(conn, meshId)
    result = await conn.execute(
        "UPDATE mesh_invites SET revoked_at = NOW() WHERE id = $1 AND mesh_id = $2 AND revoked_at IS NULL",
        inviteId,
        meshId,
    )
    if result == "UPDATE 0":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invite not found or already revoked")
    return {"success": True}


@router.post("/meshes/{meshId}/members/{publicKey}/revoke")
async def revoke_member(
    meshId: int,
    publicKey: str,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    await _meshOr404(conn, meshId)
    identity = await loadIdentity(create=True)
    try:
        await membership.revokeMember(conn, identity, meshId, publicKey)
    except membership.MeshError as e:
        raise _refuse(e)
    return {"success": True}


class CoownerUpdate(BaseModel):
    active: bool


@router.post("/meshes/{meshId}/members/{publicKey}/coowner")
async def set_coowner(
    meshId: int,
    publicKey: str,
    body: CoownerUpdate,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Name a member co-owner or end that role, as the owner, or step down as a co-owner."""
    await _meshOr404(conn, meshId)
    identity = await loadIdentity(create=True)
    try:
        await membership.setCoowner(conn, identity, meshId, publicKey, body.active)
    except membership.MeshError as e:
        raise _refuse(e)
    return {"success": True}


class MeshLeave(BaseModel):
    # Ask the members to delete this instance's records. They may not honor it.
    forget: bool = False


async def _nodeRunning(conn: asyncpg.Connection) -> bool:
    seen = await conn.fetchval("SELECT node_seen_at FROM mesh_settings WHERE id = 1")
    return bool(seen and (utcNowNaive() - seen).total_seconds() < NODE_STALE_SECONDS)


@router.post("/meshes/{meshId}/leave")
async def leave_mesh(
    meshId: int,
    body: Optional[MeshLeave] = None,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Leave a mesh. With forget, the forget request goes out through the mesh node first, and
    the node deletes the mesh once the request reached a member. When the node is not
    running the mesh is left at once and the request is not sent.
    """
    await _meshOr404(conn, meshId)
    forget = bool(body and body.forget)
    forgetSent = False
    if forget and await _nodeRunning(conn):
        identity = await loadIdentity(create=False)
        try:
            forgetSent = await membership.leaveMesh(conn, meshId, forget=True, identity=identity)
        except RecordError as e:
            raise _refuse(e)
    else:
        await membership.leaveMesh(conn, meshId)
    return {"success": True, "forget_requested": forgetSent, "forget_not_sent": forget and not forgetSent}


# Sharing choices for one mesh


class MeshSharingUpdate(BaseModel):
    # Per record kind, true or false to override the global share switch, or null to follow it.
    kinds: Dict[str, Optional[bool]] = Field(default_factory=dict)
    # Per indexer, true or false to override the global sharing choice, or null to follow it.
    indexers: Dict[str, Optional[bool]] = Field(default_factory=dict)


@router.get("/meshes/{meshId}/sharing")
async def mesh_sharing(
    meshId: int,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """The kinds and indexers this mesh shares, each with its own choice when it has one and the global default."""
    await _meshOr404(conn, meshId)
    settings = await reports.featureSettings(conn)
    overrides = (await reports.kindOverrides(conn)).get(meshId, {})
    policy = await privacy.sharingPolicy(conn)
    indexerChoices = policy["meshChoices"].get(meshId, {})
    names = await _indexerNames(conn)
    entries = await privacy.indexerSharingList(conn, names)
    return {
        "kinds": [
            {
                "kind": kind,
                "label": reports.kindLabel(kind),
                "use_only": kind in reports.USE_ONLY_KINDS,
                "global": bool(settings.get(columns[0])),
                "override": overrides.get(kind),
                "effective": reports.shareSwitchIn({**settings, "enabled": True}, {meshId: overrides}, kind, meshId),
            }
            for kind, columns in reports.SWITCHES.items()
        ]
        + [
            {
                "kind": name,
                "label": reports.kindLabel(name),
                "use_only": name in reports.USE_ONLY_KINDS,
                "global": settings.get(column) in reports.INVITE_MODE_VALUES,
                "override": overrides.get(name),
                "effective": reports.modeIn({**settings, "enabled": True}, {meshId: overrides}, name, meshId),
            }
            for name, column in reports.MODES.items()
        ]
        + [
            {
                "kind": name,
                "label": reports.kindLabel(name),
                "use_only": name in reports.USE_ONLY_KINDS,
                "global": bool(settings.get(column)),
                "override": overrides.get(name),
                "effective": reports.serveSwitchIn({**settings, "enabled": True}, {meshId: overrides}, name, meshId),
            }
            for name, column in reports.SERVE_SWITCHES.items()
        ]
        + [
            {
                "kind": name,
                "label": reports.kindLabel(name),
                "use_only": name in reports.USE_ONLY_KINDS,
                "global": bool(settings.get(column)),
                "override": overrides.get(name),
                "effective": reports.useChoiceIn({**settings, "enabled": True}, {meshId: overrides}, name, meshId),
            }
            for name, column in reports.USE_CHOICES.items()
        ]
        + [
            {
                "kind": name,
                "label": reports.kindLabel(name),
                "use_only": name in reports.USE_ONLY_KINDS,
                "global": bool(settings.get(column)),
                "override": overrides.get(name),
                "effective": reports.backupSwitchIn({**settings, "enabled": True}, {meshId: overrides}, name, meshId),
            }
            for name, column in reports.BACKUP_SWITCHES.items()
        ],
        "indexers": [
            {
                "indexer": e["indexer"],
                "kind": e["kind"],
                "locked": e["locked"],
                "global": e["share"],
                "override": indexerChoices.get(e["indexer"]),
                "effective": privacy.indexerSharesIn(policy, e["indexer"], meshId),
            }
            for e in entries
        ],
    }


@router.put("/meshes/{meshId}/sharing")
async def update_mesh_sharing(
    meshId: int,
    body: MeshSharingUpdate,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Set or clear this mesh's own sharing choices. Kinds and indexers left out keep their current choice."""
    await _meshOr404(conn, meshId)
    for kind in body.kinds:
        if not records._KIND.match(kind) or (
            kind not in reports.SWITCHES
            and kind not in reports.MODES
            and kind not in reports.USE_CHOICES
            and kind not in reports.SERVE_SWITCHES
            and kind not in reports.BACKUP_SWITCHES
        ):
            raise _refuse(ValueError(f"{kind[:32]} is not a record kind this version shares"))
    async with conn.transaction():
        for kind, share in body.kinds.items():
            if share is None:
                await conn.execute("DELETE FROM mesh_share_overrides WHERE mesh_id = $1 AND kind = $2", meshId, kind)
            else:
                await conn.execute(
                    """
                    INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, $2, $3)
                    ON CONFLICT (mesh_id, kind) DO UPDATE SET share = EXCLUDED.share
                    """,
                    meshId,
                    kind,
                    share,
                )
        for indexer, share in body.indexers.items():
            try:
                await privacy.setMeshIndexerSharing(conn, meshId, indexer[:100], share)
            except ValueError as e:
                raise _refuse(e)
    return {"success": True}


@router.get("/preview")
async def share_preview(
    mesh_id: Optional[int] = Query(None),
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """What this instance would share, per record kind, with sample entries and the sent counts from the activity log."""
    if mesh_id is not None:
        await _meshOr404(conn, mesh_id)
    return await preview.sharePreview(conn, mesh_id)


@router.get("/reputation")
async def uploader_reputation(
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Uploaders and release groups with a mesh reputation, from what members reported. Only a
    suggestion, nothing is added to the Trusted uploaders list by it.
    """
    return await reputation.compute(conn)


@router.get("/hints")
async def better_release_hints(
    media_type: Optional[str] = Query(None, pattern="^(movie|show|anime)$"),
    media_id: Optional[int] = Query(None, ge=1),
    current_user=Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Releases members have that score higher under this instance's profile than the file it
    has, for one item or for the whole library. Shown only, nothing is downloaded. One item
    needs the view permission of its library, and the whole library list keeps only items of
    libraries the user can view.
    """
    if (media_type is None) != (media_id is None):
        raise _refuse(ValueError("Give both the media type and the media id, or neither"))
    if media_type is not None:
        check_media_permission(current_user, media_type, "view")
    found = await hints.computeHints(conn, media_type, media_id)
    held = set(getattr(current_user, "permissions", None) or [])
    return [hint for hint in found if mediaPermission(hint.get("media_type"), "view") in held]


# This instance's key


@router.post("/identity/rotate")
async def rotate_identity(
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Move this instance to a new key in every mesh, keeping its memberships and roles."""
    identity = await loadIdentity(create=False)
    if identity is None:
        raise _refuse(ValueError("This instance has no mesh key yet"))
    try:
        result = await keys.rotateKey(conn, identity)
    except keys.MeshKeyError as e:
        raise _refuse(e)
    return {"success": True, **result}


class RevokeConfirm(BaseModel):
    confirm: bool


@router.post("/identity/revoke-retired")
async def revoke_retired_keys(
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    End the keys this instance rotated away from, for an old key that may have leaked. Works
    after the old private key was wiped, since each revocation was signed at rotation time.
    """
    try:
        result = await keys.revokeRetiredKeys(conn)
    except keys.MeshKeyError as e:
        raise _refuse(e)
    return {"success": True, **result}


@router.post("/identity/revoke")
async def revoke_identity(
    body: RevokeConfirm,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """End this instance's key in every mesh, for a key that leaked. The instance gets a new key in no mesh."""
    if not body.confirm:
        raise _refuse(ValueError("Confirm ending the key"))
    identity = await loadIdentity(create=False)
    if identity is None:
        raise _refuse(ValueError("This instance has no mesh key yet"))
    try:
        result = await keys.revokeKey(conn, identity)
    except keys.MeshKeyError as e:
        raise _refuse(e)
    return {"success": True, **result}


# One encrypted backup of the mesh key, its meshes and the settings, see backup


@router.get("/backup")
async def backup_state(
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """The backup choices, this instance's backup and its holders, a fetched backup, and the backups held here."""
    view = await backup.view(conn)
    view["limits"] = {
        **view["limits"],
        "hold_cap_kb_min": reports.BACKUP_HOLD_CAP_KB_MIN,
        "hold_cap_kb_max": reports.BACKUP_HOLD_CAP_KB_MAX,
    }
    return view


class BackupSettingsUpdate(BaseModel):
    backup_store: bool
    backup_hold: bool
    backup_hold_cap_kb: int = Field(..., ge=reports.BACKUP_HOLD_CAP_KB_MIN, le=reports.BACKUP_HOLD_CAP_KB_MAX)
    backup_include_key: bool


@router.put("/backup/settings")
async def update_backup_settings(
    body: BackupSettingsUpdate,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Choose whether the copy of the backup is placed with members, and whether it holds members' backups."""
    values = body.model_dump()
    columns = reports.BACKUP_COLUMNS
    assignments = ", ".join(f"{column} = ${i + 1}" for i, column in enumerate(columns))
    await conn.execute(
        f"UPDATE mesh_settings SET {assignments}, updated_at = NOW() WHERE id = 1", *(values[c] for c in columns)
    )
    return {"success": True}


class BackupCreate(BaseModel):
    password: str = Field(..., min_length=backup.MIN_PASSWORD_LENGTH, max_length=1024)


@router.post("/backup")
async def create_backup(
    body: BackupCreate,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Encrypt the mesh key, its meshes and the settings under the password. Returns the backup file
    to keep, and stores the copy members hold in place of the previous one.
    """
    identity = await loadIdentity(create=False)
    try:
        return await backup.createBackup(conn, identity, body.password)
    except (backup.BackupError, keys.MeshKeyError) as e:
        raise _refuse(e)


@router.delete("/backup")
async def delete_backup(
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Delete the copy members hold. The mesh node asks every member holding it to delete it too."""
    await backup.deleteOwn(conn)
    return {"success": True}


class BackupImport(BaseModel):
    backup: str = Field(..., min_length=1, max_length=protocol.BACKUP_MAX_BLOB)
    password: str = Field(..., min_length=1, max_length=1024)


@router.post("/backup/import")
async def import_backup(
    body: BackupImport,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Open a backup file, the first step of a restore. On an instance in no mesh it installs the
    mesh key, rejoins the meshes and asks members for their copy. No setting is written.
    """
    try:
        return await backup.importBackup(conn, body.backup, body.password)
    except (backup.BackupError, keys.MeshKeyError) as e:
        raise _refuse(e)


@router.post("/backup/fetch")
async def fetch_backup(
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Ask the members that hold backups for their copy of this instance's backup, for a restore."""
    await backup.requestFetch(conn)
    return {"success": True}


@router.get("/backup/held/{ownerKey}")
async def held_backup_file(
    ownerKey: str,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """The encrypted backup held for a member, to hand to that member. It cannot be read here."""
    blob = await backup.heldFile(conn, ownerKey)
    if blob is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No backup is held for that member")
    return {"filename": f"kinora-settings-{ownerKey[:8]}.json", "backup": blob}


class BackupRestore(BaseModel):
    # own is the copy kept here for members, members the copy fetched from them, file a backup file.
    source: str = Field(..., pattern="^(own|members|file)$")
    backup: Optional[str] = Field(None, max_length=protocol.BACKUP_MAX_BLOB)
    password: str = Field(..., min_length=1, max_length=1024)
    # The digest of the previewed plan, required to apply it.
    digest: Optional[str] = Field(None, pattern="^[0-9a-f]{64}$")
    confirm: bool = False


async def _restoreSource(conn: asyncpg.Connection, body: BackupRestore) -> str:
    if body.source == "file":
        text = body.backup
    elif body.source == "members":
        text = await backup.fetchedBackup(conn)
    else:
        own = await backup.ownBackup(conn)
        text = own["blob"] if own else None
    if not text:
        raise _refuse(ValueError("There is no backup to restore from that source"))
    return text


@router.post("/backup/restore/preview")
async def preview_restore(
    body: BackupRestore,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Decrypt a backup with the password and show every setting a restore would add or change. Nothing is written."""
    text = await _restoreSource(conn, body)
    try:
        return await backup.preview(conn, text, body.password)
    except backup.BackupError as e:
        raise _refuse(e)


@router.post("/backup/restore")
async def apply_restore(
    body: BackupRestore,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Apply a previewed restore. It adds and changes settings only, and never deletes anything."""
    if not body.confirm or not body.digest:
        raise _refuse(ValueError("Preview the restore and confirm it first"))
    text = await _restoreSource(conn, body)
    try:
        return await backup.restore(conn, text, body.password, body.digest)
    except backup.BackupError as e:
        raise _refuse(e)


# Health


@router.get("/health")
async def mesh_health(
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Members online with their latency and fairness balance, and the records held per kind. Read only."""
    selfKey = await conn.fetchval("SELECT public_key FROM mesh_settings WHERE id = 1")
    return await health.healthView(conn, selfKey)


# Global mesh

# A global status older than this many seconds is from a node that stopped reporting.
GLOBAL_STATUS_STALE_SECONDS = 90


@router.get("/global")
async def global_mesh_state(
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """The global mesh switch, its space limit, what this instance would share there, and the node's last report."""
    settings = await globalrecords.globalSettings(conn)
    row = await conn.fetchrow("SELECT global_status, global_status_at FROM mesh_settings WHERE id = 1")
    statusAt = row["global_status_at"] if row else None
    fresh = bool(statusAt and (utcNowNaive() - statusAt).total_seconds() < GLOBAL_STATUS_STALE_SECONDS)
    status_ = row["global_status"] if row and fresh and globalrecords.globalOn(settings) else None
    return {
        "enabled": bool(settings.get("global_enabled")),
        "mesh_enabled": bool(settings.get("enabled")),
        "store_cap_mb": settings.get("global_store_cap_mb"),
        "min_cap_mb": globalrecords.STORE_CAP_MB_MIN,
        "max_cap_mb": globalrecords.STORE_CAP_MB_MAX,
        "shared": globalrecords.sharedKinds(settings),
        "status": status_,
        "status_at": statusAt,
        "modes": dict(await conn.fetchrow("SELECT peers_mode, serve_mode FROM mesh_settings WHERE id = 1") or {}),
        "serve_caps": await _globalServeCaps(conn),
        "serve_limits": await _globalServeLimits(conn),
        "features": await globaluse.featureStatus(conn),
    }


async def _globalServeCaps(conn: asyncpg.Connection) -> Dict[str, Dict[str, Optional[int]]]:
    """Each custom cap with its bounds. A null value is no limit."""
    row = await conn.fetchrow(f"SELECT {', '.join(GLOBAL_SERVE_BOUNDS)} FROM mesh_settings WHERE id = 1")
    return {
        column: {"value": row[column] if row else None, "min": low, "max": high}
        for column, (low, high) in GLOBAL_SERVE_BOUNDS.items()
    }


async def _globalServeLimits(conn: asyncpg.Connection) -> Dict[str, Any]:
    """Automatic or custom, and the caps in effect now with the measurement behind them."""
    row = await conn.fetchrow("SELECT global_serve_limits, global_serve_measure FROM mesh_settings WHERE id = 1")
    mode = row["global_serve_limits"] if row else "auto"
    measure = globalserve.freshMeasure(row["global_serve_measure"] if row else None)
    return {"mode": mode, "measure": measure, "ceilings": globalserve.ceilings()}


# Automatic or custom limits, with each custom cap inside its bounds. Null is no limit.
GlobalServeCapsUpdate = create_model(
    "GlobalServeCapsUpdate",
    mode=(Literal["auto", "custom"], "custom"),
    **{column: (Optional[int], Field(None, ge=low, le=high)) for column, (low, high) in GLOBAL_SERVE_BOUNDS.items()},
)


@router.put("/global/serving")
async def update_global_serving(
    body: GlobalServeCapsUpdate,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Choose automatic serving limits for strangers of the global mesh, or set them by hand."""
    values = body.model_dump()
    assignments = ", ".join(f"{column} = ${i + 2}" for i, column in enumerate(GLOBAL_SERVE_BOUNDS))
    await conn.execute(
        f"UPDATE mesh_settings SET global_serve_limits = $1, {assignments}, updated_at = NOW() WHERE id = 1",
        body.mode,
        *(values[column] for column in GLOBAL_SERVE_BOUNDS),
    )
    return {"success": True}


class GlobalMeshUpdate(BaseModel):
    enabled: bool
    store_cap_mb: int = Field(..., ge=globalrecords.STORE_CAP_MB_MIN, le=globalrecords.STORE_CAP_MB_MAX)


@router.put("/global")
async def update_global_mesh(
    body: GlobalMeshUpdate,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Join or leave the global mesh, and set the disk space kept for other nodes' entries."""
    if body.enabled:
        await loadIdentity(create=True)
    await conn.execute(
        "UPDATE mesh_settings SET global_enabled = $1, global_store_cap_mb = $2, updated_at = NOW() WHERE id = 1",
        body.enabled,
        body.store_cap_mb,
    )
    running = await membership.syncRunFlag(conn)
    return {"success": True, "enabled": running}


@router.get("/activity")
async def mesh_activity(
    limit: int = Query(100, ge=1, le=500),
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    rows = await conn.fetch(
        """
        SELECT a.id, a.event, a.kind, a.detail, a.created_at, m.name AS mesh_name
        FROM mesh_activity a LEFT JOIN meshes m ON m.id = a.mesh_id
        ORDER BY a.created_at DESC, a.id DESC LIMIT $1
        """,
        limit,
    )
    return [dict(r) for r in rows]


@router.get("/holds")
async def download_holds(
    current_user=Depends(require_permission(HOLDS_PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Automatic downloads held for a fresh malware report now, and those settled lately, for the activity page."""
    return {"holds": await holds.listHolds(conn), "hold_minutes": holds.HOLD_MINUTES}


async def _indexerNames(conn: asyncpg.Connection) -> List[str]:
    """The built-in indexers, then every other non-custom indexer that indexed a release."""
    seen = await conn.fetch(
        "SELECT DISTINCT indexer FROM releases WHERE indexer NOT IN (SELECT name FROM custom_indexers) "
        "AND mesh_origin_key IS NULL"
    )
    # Built-in indexers are listed even before they have indexed anything.
    names: List[str] = list(BUILTIN_INDEXERS)
    names += sorted(r["indexer"] for r in seen if r["indexer"] not in names and r["indexer"] != "unknown")
    return names


@router.get("/indexers")
async def indexer_sharing(
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    entries = await privacy.indexerSharingList(conn, await _indexerNames(conn))
    # What other members report about each built-in site, shown as a notice only.
    notices = await reports.indexerNotices(conn)
    for entry in entries:
        entry["mesh_status"] = notices.get(entry["indexer"]) if entry["kind"] == "builtin" else None
    return entries


class IndexerSharingUpdate(BaseModel):
    share: bool


# The path converter keeps custom indexer names that contain a slash in one parameter.
@router.put("/indexers/{indexer:path}")
async def update_indexer_sharing(
    indexer: str,
    body: IndexerSharingUpdate,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    try:
        await privacy.setIndexerSharing(conn, indexer, body.share)
    except ValueError as e:
        raise _refuse(e)
    return {"success": True}
