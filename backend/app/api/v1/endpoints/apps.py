"""
Downloads of the Kinora client apps, mounted under /apps.

GET /android returns the newest Android TV app release for the TV app page. GET
/android/download sends the caller on to the APK itself and needs no sign-in, because a TV
opens it from the Downloader app, which has no Kinora session. The APK is public on GitHub.
"""

from typing import Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from app.api.v1.endpoints.auth import get_current_user
from app.db import get_db
from app.schemas.user import UserWithPermissions
from app.services import android_app

router = APIRouter()

NO_RELEASE_DETAIL = "The TV app has no release with an APK yet."


class AndroidReleaseResponse(BaseModel):
    repository: str
    releasesUrl: str
    # False before the first release, or while the newest release carries no APK.
    available: bool
    version: Optional[str] = None
    tagName: Optional[str] = None
    name: Optional[str] = None
    publishedAt: Optional[str] = None
    releaseUrl: Optional[str] = None
    fileName: Optional[str] = None
    downloadUrl: Optional[str] = None
    size: Optional[int] = None
    sha256: Optional[str] = None
    notes: Optional[str] = None
    # PNG data URL of a QR code for downloadUrl.
    qrCode: Optional[str] = None
    # Path on the web app that redirects to downloadUrl.
    shortPath: str
    checkedAt: str


async def releaseOrError(conn: asyncpg.Connection) -> dict:
    repository = await android_app.readRepository(conn)
    try:
        return await android_app.latestRelease(repository)
    except android_app.ReleaseUnavailable:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=android_app.UNAVAILABLE_DETAIL)


@router.get("/android", response_model=AndroidReleaseResponse)
async def getAndroidRelease(
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(get_current_user),
):
    """The newest Android TV app release, or available false before there is one."""
    return await releaseOrError(conn)


@router.get("/android/download")
async def downloadAndroidApp(conn: asyncpg.Connection = Depends(get_db)):
    """Redirects to the APK of the newest release."""
    release = await releaseOrError(conn)
    if not release.get("available") or not release.get("downloadUrl"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NO_RELEASE_DETAIL)
    return RedirectResponse(release["downloadUrl"], status_code=status.HTTP_302_FOUND)
