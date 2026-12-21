"""
HDR and quality routes under /playback for the profile settings.

GET /quality-options lists the HDR modes, the tone mapping curves the stream service's
tone mapper offers, the quality levels and how Dolby Vision profile 5 is converted.
GET /hdr-files lists HDR files the active profile can see, newest first, to pick a preview
from. GET /hdr-preview renders one frame of such a file as a PNG with a plain 8-bit
conversion on the left and the chosen tone mapping on the right, see
app.services.playback.hdr_preview.
"""

from typing import Any, Dict, List, Literal, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.api.v1.endpoints.auth import get_current_user
from app.core.cache import getCacheClient
from app.db import ConnectionLease, get_db, get_lease
from app.schemas.user import UserWithPermissions
from app.services import profiles
from app.services.ffmpeg_hardware import TONE_MAP_METHOD_LABELS, resolveToneMapMethod, toneMapMethods
from app.services.playback import decision as playbackDecision
from app.services.playback import hdr_preview, limits, quality

router = APIRouter()

HDR_FILE_LIMIT = 50
# Curve of a preview when the stream service has not reported its tone mapper yet.
DEFAULT_CURVE = "hable"
# media_files owner types with their item table and library permission prefix.
OWNERS = {"movie": ("movies", "movies"), "show": ("shows", "shows"), "anime": ("anime", "anime")}
HDR_MODE_LABELS = {
    "auto": "Automatic",
    "alwaysSdr": "Always standard dynamic range",
    "preferHdr": "Prefer HDR",
}
HDR_MODE_DESCRIPTIONS = {
    "auto": "HDR when the screen and the browser show it",
    "alwaysSdr": "Converts every HDR video to SDR",
    "preferHdr": "HDR whenever the browser decodes it, even when the screen reports none",
}

ToneMapping = Literal["auto", "bt.2390", "bt.2446a", "spline", "hable", "mobius", "reinhard"]


def _qualityLabel(level: str) -> str:
    if level == quality.QUALITY_ORIGINAL:
        return "Original"
    return playbackDecision.heightLabel(int(level))


@router.get("/quality-options")
async def qualityOptions(currentUser: UserWithPermissions = Depends(get_current_user)) -> Dict[str, Any]:
    """The choices of the profile picture settings on this server."""
    client = await getCacheClient()
    _codecs, _toneMapAvailable, hardware = await limits.streamHardware(client)
    toneMapFilter = hardware.toneMapFilter if hardware else None
    methods = toneMapMethods(toneMapFilter) if hardware else ()
    default = resolveToneMapMethod(toneMapFilter, None)
    return {
        "hdrModes": [
            {"value": mode, "label": HDR_MODE_LABELS[mode], "description": HDR_MODE_DESCRIPTIONS[mode]}
            for mode in playbackDecision.HDR_MODES
        ],
        "toneMappings": [
            {
                "value": "auto",
                "label": "Automatic",
                "description": f"{TONE_MAP_METHOD_LABELS[default]} on this server" if default else None,
            }
        ]
        + [{"value": method, "label": TONE_MAP_METHOD_LABELS[method], "description": None} for method in methods],
        "toneMapFilter": toneMapFilter,
        "dolbyVision": hardware.dolbyVisionFilter if hardware else None,
        "qualityLevels": [{"value": level, "label": _qualityLabel(level)} for level in quality.QUALITY_CHOICES],
    }


async def _visibleFile(
    conn: asyncpg.Connection, currentUser: UserWithPermissions, profile: Dict[str, Any], row: Dict[str, Any]
) -> Optional[str]:
    """The title of a file's item when the user may play it on the profile, else None."""
    owner = OWNERS.get(row["media_type"])
    if owner is None:
        return None
    table, scope = owner
    if f"{scope}.play" not in (currentUser.permissions or []):
        return None
    condition, params = await profiles.profileContentFilter(conn, profile, row["media_type"], "item", paramStart=2)
    return await conn.fetchval(
        f"SELECT item.title FROM {table} item WHERE item.id = $1 AND {condition}", row["media_id"], *params
    )


@router.get("/hdr-files")
async def hdrFiles(
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> List[Dict[str, Any]]:
    """HDR files of movies, shows and anime the active profile can play, newest first."""
    profile = await profiles.activeProfile(conn, currentUser)
    rows = await conn.fetch(
        """
        SELECT id, media_type, media_id, file_name, hdr_type, dv_profile, duration_seconds
        FROM media_files
        WHERE hdr_type IN ('HDR10', 'HDR10+', 'HLG', 'DV') AND media_type = ANY($1::text[])
        ORDER BY updated_at DESC, id DESC
        LIMIT $2
        """,
        list(OWNERS),
        HDR_FILE_LIMIT * 4,
    )
    result = []
    for row in rows:
        title = await _visibleFile(conn, currentUser, profile, dict(row))
        if title is None:
            continue
        result.append(
            {
                "fileId": row["id"],
                "title": title,
                "fileName": row["file_name"],
                "hdrType": row["hdr_type"],
                "dolbyVisionProfile": row["dv_profile"],
                "duration": row["duration_seconds"],
            }
        )
        if len(result) >= HDR_FILE_LIMIT:
            break
    return result


@router.get("/hdr-preview")
async def hdrPreview(
    fileId: int,
    position: float = Query(0, ge=0),
    toneMapping: ToneMapping = "auto",
    currentUser: UserWithPermissions = Depends(get_current_user),
    lease: ConnectionLease = Depends(get_lease),
) -> Response:
    """
    One frame of an HDR file at position seconds as a PNG, plain on the left and tone mapped
    with toneMapping on the right. auto uses the default curve of the stream service's tone
    mapper. 404 for a file the profile can't play, 422 for a file without HDR.
    """
    conn = lease.conn
    profile = await profiles.activeProfile(conn, currentUser)
    row = await conn.fetchrow(
        "SELECT id, media_type, media_id, file_path, hdr_type, dv_profile, dv_bl_compat_id, duration_seconds "
        "FROM media_files WHERE id = $1",
        fileId,
    )
    if row is None or await _visibleFile(conn, currentUser, profile, dict(row)) is None:
        raise HTTPException(status_code=404, detail="That file is not available on this profile.")
    hdrType = (row["hdr_type"] or "SDR").upper()
    if hdrType not in ("HDR10", "HDR10+", "HLG", "DV"):
        raise HTTPException(status_code=422, detail="That file has no HDR to tone map.")
    if not hdr_preview.fileExists(row["file_path"]):
        raise HTTPException(status_code=404, detail="The file is missing on disk.")
    # Rendering runs ffmpeg and reads no more rows, so the connection goes back first.
    await lease.release()
    client = await getCacheClient()
    _codecs, _toneMapAvailable, hardware = await limits.streamHardware(client)
    if toneMapping != "auto":
        curve = toneMapping
    else:
        curve = resolveToneMapMethod(hardware.toneMapFilter if hardware else None, None) or DEFAULT_CURVE
    base = playbackDecision.dolbyVisionBaseLayer(row["dv_profile"], row["dv_bl_compat_id"])
    profile5 = hdrType == "DV" and base is None
    sourceHdrType = "HLG" if base == "HLG" else hdrType if hdrType != "DV" else "HDR10"
    duration = row["duration_seconds"] or 0
    position = min(position, max(0.0, duration - 1)) if duration else position
    args = hdr_preview.previewCommand(row["file_path"], position, sourceHdrType, curve, dolbyVisionProfile5=profile5)
    try:
        image = await hdr_preview.renderPreview(args)
    except hdr_preview.PreviewError as error:
        raise HTTPException(status_code=500, detail=f"The preview could not be rendered. {error}")
    return Response(
        content=image,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=300", "X-Tone-Mapping": curve},
    )
