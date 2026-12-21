"""
Routes under /jellyfin-import for the one-time import of watch history from a Jellyfin server.

Every route needs system.admin, because the import writes into the profiles of every account.
The credentials arrive in the users and preview requests only. They are read as secret strings,
handed to the service and dropped when the request or its preview task ends.
"""

from typing import Any, Dict, List, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, SecretStr
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.api.v1.endpoints.auth import require_permission
from app.db import get_db, get_statement_db
from app.schemas.user import UserWithPermissions
from app.services import jellyfin_import

router = APIRouter()

ADMIN = "system.admin"


class ConnectionRequest(BaseModel):
    url: str = Field(..., max_length=500)
    apiKey: Optional[SecretStr] = Field(None, max_length=200)
    username: Optional[str] = Field(None, max_length=200)
    password: Optional[SecretStr] = Field(None, max_length=500)

    def credentials(self) -> jellyfin_import.Credentials:
        return jellyfin_import.Credentials(
            url=self.url,
            apiKey=self.apiKey.get_secret_value() if self.apiKey else "",
            username=self.username or "",
            password=self.password.get_secret_value() if self.password else "",
        )


class UserMapping(BaseModel):
    jellyfinUserId: str = Field(..., min_length=1, max_length=100)
    jellyfinUserName: str = Field("", max_length=200)
    profileId: int


class PathMapping(BaseModel):
    kinora_path: str = Field(..., max_length=1000)
    jellyfin_path: str = Field(..., max_length=1000)


class PreviewRequest(ConnectionRequest):
    mappings: List[UserMapping] = Field(..., min_length=1, max_length=100)
    pathMappings: List[PathMapping] = Field(default_factory=list, max_length=100)


# Errors of a job route when Dragonfly, which holds every job, cannot be reached.
CACHE_ERRORS = (jellyfin_import.CacheUnavailableError, RedisConnectionError, RedisTimeoutError)


def _failed(error: Exception) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))


def _cacheDown() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="The import needs the cache server, which can't be reached.",
    )


@router.get("/profiles")
async def list_profiles(
    conn: asyncpg.Connection = Depends(get_db),
    current_user: UserWithPermissions = Depends(require_permission(ADMIN)),
) -> List[Dict[str, Any]]:
    """Every viewer profile with its account, for mapping Jellyfin users."""
    rows = await conn.fetch(
        "SELECT vp.id, vp.name, vp.is_kids, u.id AS account_id, u.username "
        "FROM viewer_profiles vp JOIN users u ON u.id = vp.user_id ORDER BY lower(u.username), vp.id"
    )
    return [
        {
            "id": row["id"],
            "name": row["name"],
            "isKids": row["is_kids"],
            "accountId": row["account_id"],
            "accountName": row["username"],
        }
        for row in rows
    ]


@router.post("/users")
async def list_jellyfin_users(
    body: ConnectionRequest,
    current_user: UserWithPermissions = Depends(require_permission(ADMIN)),
) -> Dict[str, Any]:
    """Sign in to Jellyfin with the typed credentials and list the users they can read."""
    try:
        async with jellyfin_import.connect(body.credentials()) as connection:
            users = await jellyfin_import.listUsers(connection)
            return {"serverName": connection.serverName, "version": connection.version, "users": users}
    except jellyfin_import.JellyfinImportError as error:
        raise _failed(error)


@router.post("/preview", status_code=status.HTTP_202_ACCEPTED)
async def start_preview(
    body: PreviewRequest,
    db: asyncpg.Pool = Depends(get_statement_db),
    current_user: UserWithPermissions = Depends(require_permission(ADMIN)),
) -> Dict[str, Any]:
    """Start reading and matching the history of the mapped Jellyfin users. Nothing is written yet."""
    profileIds = sorted({mapping.profileId for mapping in body.mappings})
    rows = await db.fetch(
        "SELECT vp.id, vp.name, u.username FROM viewer_profiles vp JOIN users u ON u.id = vp.user_id "
        "WHERE vp.id = ANY($1::int[])",
        profileIds,
    )
    profiles = {row["id"]: row for row in rows}
    missing = [profileId for profileId in profileIds if profileId not in profiles]
    if missing:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A chosen profile no longer exists")
    if len({mapping.jellyfinUserId for mapping in body.mappings}) != len(body.mappings):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Each Jellyfin user can be mapped once")
    mappings = [
        {
            "jellyfinUserId": mapping.jellyfinUserId,
            "jellyfinUserName": mapping.jellyfinUserName or mapping.jellyfinUserId,
            "profileId": mapping.profileId,
            "profileName": profiles[mapping.profileId]["name"],
            "accountName": profiles[mapping.profileId]["username"],
        }
        for mapping in body.mappings
    ]
    try:
        jellyfin_import.normalizeUrl(body.url)
        return await jellyfin_import.startPreview(
            body.credentials(),
            mappings,
            [mapping.model_dump() for mapping in body.pathMappings],
            current_user.id,
        )
    except jellyfin_import.JobBusyError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except CACHE_ERRORS:
        raise _cacheDown()
    except jellyfin_import.JellyfinImportError as error:
        raise _failed(error)


@router.get("/jobs/latest")
async def get_latest_job(
    current_user: UserWithPermissions = Depends(require_permission(ADMIN)),
) -> Optional[Dict[str, Any]]:
    """The most recent import job, or null when none is kept."""
    try:
        return await jellyfin_import.latestJob()
    except CACHE_ERRORS:
        raise _cacheDown()


@router.get("/jobs/{jobId}")
async def get_job(
    jobId: str,
    current_user: UserWithPermissions = Depends(require_permission(ADMIN)),
) -> Dict[str, Any]:
    try:
        job = await jellyfin_import.readJob(jobId)
    except CACHE_ERRORS:
        raise _cacheDown()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No import with that id")
    return job


@router.post("/jobs/{jobId}/import", status_code=status.HTTP_202_ACCEPTED)
async def start_import(
    jobId: str,
    current_user: UserWithPermissions = Depends(require_permission(ADMIN)),
) -> Dict[str, Any]:
    """Write the previewed history into the mapped profiles."""
    try:
        return await jellyfin_import.startImport(jobId)
    except jellyfin_import.JobBusyError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except CACHE_ERRORS:
        raise _cacheDown()
    except LookupError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error))
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))


@router.delete("/jobs/{jobId}", status_code=status.HTTP_204_NO_CONTENT)
async def discard_job(
    jobId: str,
    current_user: UserWithPermissions = Depends(require_permission(ADMIN)),
) -> Response:
    """Forget a job that is not running, with its preview and report."""
    try:
        discarded = await jellyfin_import.discardJob(jobId)
    except CACHE_ERRORS:
        raise _cacheDown()
    if not discarded:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The import is still running")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
