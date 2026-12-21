"""
Sign-in of a TV by approval from a signed-in phone, mounted under /auth/device.

The TV calls start and shows the user code and QR code, then polls with its device code. A
signed-in phone opens /link, reads the link with GET /{userCode}, and approves it for a profile
or denies it. app.core.device_links describes the storage and the limits.
"""

from datetime import datetime
from typing import List, Optional

import asyncpg
from fastapi import APIRouter, Body, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.api.v1.endpoints.auth import get_current_user, issueTokens
from app.core import device_links as links
from app.core.login_limits import clearFailures, clientAddress, recordFailure, requireNotLocked
from app.core.passkeys import passkeySite
from app.core.two_factor import generate_qr_code_data_url
from app.db import get_db
from app.schemas.user import UserWithPermissions
from app.services import profiles, server_identity

router = APIRouter()

KIDS_REFUSAL = "A kids profile can't sign in other devices. Switch to another profile on this phone first."
NO_SESSION_REFUSAL = "This sign-in can't approve other devices. Sign out and in again, then try once more."
WRONG_PIN_DETAIL = "That PIN is wrong."


class DeviceStartRequest(BaseModel):
    # A name for the device in the signed-in devices list. Read from the User-Agent when left out.
    deviceName: Optional[str] = Field(default=None, max_length=links.DEVICE_NAME_MAX_LENGTH)
    # SHA-256 of the root certificate the TV's connection was verified against, sent when the TV
    # connects over a local network address. Hex, with or without colons.
    tlsRootSha256: Optional[str] = Field(default=None, max_length=128)


class DeviceStartResponse(BaseModel):
    deviceCode: str
    userCode: str
    deviceName: str
    verificationUrl: str
    verificationUrlComplete: str
    # PNG data URL of a QR code holding verificationUrlComplete. None when it could not be drawn.
    qrCode: Optional[str] = None
    expiresIn: int
    interval: int


class DevicePollRequest(BaseModel):
    deviceCode: str = Field(max_length=200)


class DevicePollResponse(BaseModel):
    # pending, slow_down, denied, expired, certificate_mismatch or approved. Tokens and the
    # server's addresses and root certificate come with approved only.
    status: str
    interval: int = links.POLL_INTERVAL_SECONDS
    accessToken: Optional[str] = None
    refreshToken: Optional[str] = None
    serverId: Optional[str] = None
    localAddresses: Optional[List[str]] = None
    publicAddress: Optional[str] = None
    rootCertificate: Optional[str] = None
    rootCertificateSha256: Optional[str] = None


class DeviceLinkInfo(BaseModel):
    userCode: str
    deviceName: str
    browser: str
    os: str
    ipAddress: Optional[str] = None
    createdAt: datetime
    expiresAt: datetime
    # Why this sign-in may not approve the link, or None when it may.
    approvalBlockedReason: Optional[str] = None


class DeviceApproveRequest(BaseModel):
    # The profile the TV watches as. Left out, the TV asks who is watching itself.
    profileId: Optional[int] = None
    # The PIN of a profile that has one.
    pin: Optional[str] = Field(default=None, max_length=16)


class DeviceDecision(BaseModel):
    status: str
    deviceName: str
    profileId: Optional[int] = None


def tooManyRequests(seconds: int, detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=detail, headers={"Retry-After": str(seconds)}
    )


@router.post("/start", response_model=DeviceStartResponse)
async def startDeviceLink(
    request: Request,
    body: Optional[DeviceStartRequest] = Body(default=None),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Open a sign-in link for this device. Needs no sign-in. The verification URLs point at the
    /link page of the address the request came from.
    """
    reported = body.tlsRootSha256 if body else None
    tlsRootSha256 = links.normalizeFingerprint(reported) if reported else None
    if reported and tlsRootSha256 is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="tlsRootSha256 is not a SHA-256 fingerprint"
        )
    address = clientAddress(request)
    waitSeconds = await links.takeWindowSlot(
        links.startLimitKey(address), links.START_LIMIT, links.START_WINDOW_SECONDS
    )
    if waitSeconds:
        raise tooManyRequests(waitSeconds, "Too many sign-in codes were requested. Wait a few minutes and try again.")

    started = await links.startLink(
        conn, body.deviceName if body else None, request.headers.get("user-agent"), address, tlsRootSha256
    )
    _rpId, origin = passkeySite(request)
    verificationUrl = f"{origin}/link"
    verificationUrlComplete = f"{verificationUrl}?code={started['userCode']}"
    return DeviceStartResponse(
        **started,
        verificationUrl=verificationUrl,
        verificationUrlComplete=verificationUrlComplete,
        qrCode=generate_qr_code_data_url(verificationUrlComplete),
    )


@router.post("/poll", response_model=DevicePollResponse)
async def pollDeviceLink(body: DevicePollRequest, request: Request, conn: asyncpg.Connection = Depends(get_db)):
    """
    The state of a link for the device that started it. An approved link answers once with a
    token pair for the session the approval created, and reads as expired after that. The
    approved answer also carries the server id, its addresses and its root certificate, so a TV
    on the local network keeps both addresses and pins the certificate. A poll sooner than the
    interval answers slow_down.
    """
    address = clientAddress(request)
    waitSeconds = await links.takeWindowSlot(
        links.pollAddressKey(address), links.POLL_ADDRESS_LIMIT, links.POLL_WINDOW_SECONDS
    )
    if waitSeconds:
        raise tooManyRequests(waitSeconds, "Too many sign-in checks from this address. Wait a moment.")
    if await links.pollTooSoon(links.hashDeviceCode(body.deviceCode)):
        return DevicePollResponse(status="slow_down")

    async with conn.transaction():
        state = await links.takeLinkForPoll(conn, body.deviceCode)
        if state["status"] != links.STATUS_APPROVED:
            return DevicePollResponse(status=state["status"])
        await conn.execute("UPDATE users SET last_login_at = NOW() WHERE id = $1", state["userId"])

    tokens = issueTokens(state["userId"], state["username"], state["sessionId"])
    server = await server_identity.identity(conn, request)
    return DevicePollResponse(
        status=links.STATUS_APPROVED,
        accessToken=tokens.access_token,
        refreshToken=tokens.refresh_token,
        serverId=server["serverId"],
        localAddresses=server["localAddresses"],
        publicAddress=server["publicAddress"],
        rootCertificate=server["rootCertificate"],
        rootCertificateSha256=server["rootCertificateSha256"],
    )


async def kidsRefusal(conn: asyncpg.Connection, currentUser: UserWithPermissions) -> Optional[str]:
    """
    KIDS_REFUSAL while this sign-in watches as a kids profile and the account has a profile of
    another kind, the same rule profile management follows.
    """
    active = await profiles.activeProfile(conn, currentUser)
    if not active["is_kids"]:
        return None
    hasOther = await conn.fetchval(
        "SELECT EXISTS(SELECT 1 FROM viewer_profiles WHERE user_id = $1 AND NOT is_kids)", currentUser.id
    )
    return KIDS_REFUSAL if hasOther else None


async def openLinkCounted(
    conn: asyncpg.Connection, request: Request, currentUser: UserWithPermissions, userCode: str, forUpdate: bool
) -> asyncpg.Record:
    """
    The open link for a user code. A code matching no link counts as a failure against the
    account from this address, and a locked counter gets a 429.
    """
    counters = links.wrongCodeCounters(currentUser.id, clientAddress(request))
    await requireNotLocked(counters)
    try:
        link = await links.openLink(conn, userCode, forUpdate=forUpdate)
    except links.DeviceLinkError as e:
        if e.status == status.HTTP_404_NOT_FOUND:
            await recordFailure(counters)
            await requireNotLocked(counters)
        raise HTTPException(status_code=e.status, detail=str(e))
    await clearFailures(counters)
    return link


@router.get("/{userCode}", response_model=DeviceLinkInfo)
async def getDeviceLink(
    userCode: str,
    request: Request,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """The device asking to sign in with this code, and whether this sign-in may approve it."""
    link = await openLinkCounted(conn, request, currentUser, userCode, forUpdate=False)
    blocked = await links.certificateRefusal(link["tls_root_sha256"])
    if blocked is None:
        blocked = await kidsRefusal(conn, currentUser)
    if blocked is None and not currentUser.sessionId:
        blocked = NO_SESSION_REFUSAL
    return DeviceLinkInfo(**links.linkView(link), approvalBlockedReason=blocked)


async def requireProfileChoice(
    conn: asyncpg.Connection, request: Request, currentUser: UserWithPermissions, body: DeviceApproveRequest
) -> Optional[int]:
    """The chosen profile id after checking it belongs to the account and its PIN, if it has one, matches."""
    if body.profileId is None:
        return None
    row = await profiles.profileOf(conn, currentUser.id, body.profileId)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found")
    if row["pin_hash"]:
        counters = profiles.pinCounters(currentUser.id, clientAddress(request))
        await requireNotLocked(counters)
        if not await profiles.verifyPin(body.pin, row["pin_hash"]):
            await recordFailure(counters)
            await requireNotLocked(counters)
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=WRONG_PIN_DETAIL)
        await clearFailures(counters)
    return row["id"]


@router.post("/{userCode}/approve", response_model=DeviceDecision)
async def approveDeviceLink(
    userCode: str,
    request: Request,
    body: Optional[DeviceApproveRequest] = Body(default=None),
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Sign the device in to this account, watching as the chosen profile. Needs a sign-in with a
    session that is not on a kids profile. The device shows in the signed-in devices list at once.
    """
    body = body or DeviceApproveRequest()
    if not currentUser.sessionId:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=NO_SESSION_REFUSAL)
    refusal = await kidsRefusal(conn, currentUser)
    if refusal:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=refusal)
    opened = await openLinkCounted(conn, request, currentUser, userCode, forUpdate=False)
    certificateRefusal = await links.certificateRefusal(opened["tls_root_sha256"])
    if certificateRefusal:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=certificateRefusal)
    profileId = await requireProfileChoice(conn, request, currentUser, body)

    async with conn.transaction():
        link = await openLinkCounted(conn, request, currentUser, userCode, forUpdate=True)
        approved = await links.approveLink(conn, link, currentUser.id, profileId)
    return DeviceDecision(status=links.STATUS_APPROVED, deviceName=approved["deviceName"], profileId=profileId)


@router.post("/{userCode}/deny", response_model=DeviceDecision)
async def denyDeviceLink(
    userCode: str,
    request: Request,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Refuse the device's sign-in. It stops asking and shows that it was denied."""
    async with conn.transaction():
        link = await openLinkCounted(conn, request, currentUser, userCode, forUpdate=True)
        await links.denyLink(conn, link, currentUser.id)
    return DeviceDecision(status=links.STATUS_DENIED, deviceName=link["device_name"])
