"""
Viewer profile routes under /profiles.

Only the signed-in account manages its own profiles. Creating, changing and deleting them is
refused while a kids profile is active, unless the account has no other kind of profile.
Selecting a profile stores it on the sign-in session. A profile with a PIN needs it to be
selected, and changing or removing that PIN needs the current PIN or the account password.
Wrong answers count against the login limits of the account from the client address.

playerSettings carries the audio, picture and music settings of the player, full on the way
out and partial on the way in, see app.services.playback.player_settings. eqPresets is the
profile's list of saved equalizer presets, replaced whole by a change.
"""

from datetime import datetime
from datetime import time as clockTime
from typing import Annotated, Any, Dict, List, Literal, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import AfterValidator, BaseModel, Field

from app.api.v1.endpoints.auth import get_current_user
from app.core.login_limits import clearFailures, clientAddress, recordFailure, requireNotLocked
from app.core.security import checkPassword
from app.db import get_db
from app.schemas.user import UserWithPermissions
from app.services import profiles
from app.services.languages import normalizeLanguage
from app.services.playback import player_settings
from app.services.subtitles import style as subtitle_style

router = APIRouter()

KIDS_ONLY_DETAIL = "Switch to a profile that is not a kids profile to manage profiles."
WRONG_PIN_DETAIL = "The PIN is wrong."
WRONG_SECRET_DETAIL = "The current PIN or the account password is wrong."
# Episodes started on their own in a row before the player asks whether anyone is watching.
DEFAULT_STILL_WATCHING_AFTER = 3
MAX_STILL_WATCHING_AFTER = 20
# Most trailers cinema mode plays before a movie.
MAX_CINEMA_TRAILERS = 3

HdrMode = Literal["auto", "alwaysSdr", "preferHdr"]
ToneMapping = Literal["auto", "bt.2390", "bt.2446a", "spline", "hable", "mobius", "reinhard"]
QualityLevel = Literal["original", "2160", "1440", "1080", "720", "480"]


def _checkPin(value: str) -> str:
    if not profiles.PIN_PATTERN.match(value):
        raise ValueError("A PIN has 4 to 8 digits.")
    return value


def _checkClock(value: str) -> str:
    try:
        parsed = clockTime.fromisoformat(value)
    except ValueError:
        raise ValueError("Use a time such as 20:30.")
    return parsed.strftime("%H:%M")


def _checkAvatar(value: str) -> str:
    if value not in profiles.AVATARS:
        raise ValueError(f"Pick one of {', '.join(profiles.AVATARS)}.")
    return value


def _checkColor(value: str) -> str:
    if not profiles.COLOR_PATTERN.match(value):
        raise ValueError("Use a color such as #3b82f6.")
    return value


def _checkLanguage(value: str) -> Optional[str]:
    if value == "":
        return None
    code = normalizeLanguage(value)
    if code is None:
        raise ValueError("Use a language code such as en or eng.")
    return code


Pin = Annotated[str, AfterValidator(_checkPin)]
Avatar = Annotated[str, AfterValidator(_checkAvatar)]
Color = Annotated[str, AfterValidator(_checkColor)]
Clock = Annotated[str, AfterValidator(_checkClock)]
Language = Annotated[str, AfterValidator(_checkLanguage)]


class ProfileFields(BaseModel):
    avatar: Optional[Avatar] = None
    color: Optional[Color] = None
    maxAge: Optional[int] = Field(None, ge=0, le=21)
    dailyMinutes: Optional[int] = Field(None, ge=1, le=1440)
    bedtimeStart: Optional[Clock] = None
    bedtimeEnd: Optional[Clock] = None
    audioLanguage: Optional[Language] = None
    subtitleLanguage: Optional[Language] = None


class ProfileCreate(ProfileFields):
    name: str = Field(..., min_length=1, max_length=profiles.NAME_MAX_LENGTH)
    pin: Optional[Pin] = None
    isKids: bool = False
    autoplayNext: bool = True
    autoSkipIntro: bool = False
    autoSkipCredits: bool = False
    stillWatchingAfter: int = Field(DEFAULT_STILL_WATCHING_AFTER, ge=0, le=MAX_STILL_WATCHING_AFTER)
    hdrMode: HdrMode = "auto"
    toneMapping: ToneMapping = "auto"
    maxQuality: QualityLevel = "original"
    remoteMaxQuality: QualityLevel = "original"
    startInWatchMode: bool = False
    ambientMode: bool = False
    spoilerFree: bool = False
    cinemaTrailers: int = Field(0, ge=0, le=MAX_CINEMA_TRAILERS)


class SubtitleStyleBody(BaseModel):
    """Keys of the subtitle style to change. A key sent as null goes back to its default."""

    size: Optional[Literal["small", "medium", "large", "huge"]] = None
    color: Optional[Color] = None
    background: Optional[Literal["none", "shadow", "box"]] = None
    position: Optional[Literal["bottom", "raised"]] = None
    font: Optional[Literal["default", "serif", "mono", "rounded", "condensed"]] = None
    # A free subtitle size in percent. Null follows the size preset.
    sizePercent: Optional[int] = Field(
        None, ge=subtitle_style.SIZE_PERCENT_RANGE[0], le=subtitle_style.SIZE_PERCENT_RANGE[1], strict=True
    )
    # Distance from the bottom edge in percent of the picture height. Null follows the position preset.
    positionPercent: Optional[int] = Field(
        None, ge=subtitle_style.POSITION_PERCENT_RANGE[0], le=subtitle_style.POSITION_PERCENT_RANGE[1], strict=True
    )
    # Where the center of the text sits in percent of the picture width. Null keeps it centered.
    horizontalPercent: Optional[int] = Field(
        None, ge=subtitle_style.HORIZONTAL_PERCENT_RANGE[0], le=subtitle_style.HORIZONTAL_PERCENT_RANGE[1], strict=True
    )
    # Color and opacity percent of the box behind the text, used while the background is the box.
    boxColor: Optional[Color] = None
    boxOpacity: Optional[int] = Field(
        None, ge=subtitle_style.BOX_OPACITY_RANGE[0], le=subtitle_style.BOX_OPACITY_RANGE[1], strict=True
    )


class ProfileUpdate(ProfileFields):
    name: Optional[str] = Field(None, min_length=1, max_length=profiles.NAME_MAX_LENGTH)
    # A new PIN, or null to remove it.
    pin: Optional[Pin] = None
    # Proof needed to change or remove an existing PIN, one of the two.
    currentPin: Optional[str] = None
    password: Optional[str] = None
    isKids: Optional[bool] = None
    autoplayNext: Optional[bool] = None
    autoSkipIntro: Optional[bool] = None
    autoSkipCredits: Optional[bool] = None
    # Episodes started on their own in a row before the player asks whether anyone is watching. 0 never asks.
    stillWatchingAfter: Optional[int] = Field(None, ge=0, le=MAX_STILL_WATCHING_AFTER)
    # How HDR plays, the tone mapping curve and the quality caps at home and away from it.
    hdrMode: Optional[HdrMode] = None
    toneMapping: Optional[ToneMapping] = None
    maxQuality: Optional[QualityLevel] = None
    remoteMaxQuality: Optional[QualityLevel] = None
    startInWatchMode: Optional[bool] = None
    # Colors from the picture around the video, blurred unwatched episodes, and trailers before a movie.
    ambientMode: Optional[bool] = None
    spoilerFree: Optional[bool] = None
    cinemaTrailers: Optional[int] = Field(None, ge=0, le=MAX_CINEMA_TRAILERS)
    # Keys of the subtitle style to change, or null to go back to the default style.
    subtitleStyle: Optional[SubtitleStyleBody] = None
    # A partial nested object of player settings. A leaf sent as null goes back to its default, and
    # null for the whole object resets every player setting.
    playerSettings: Optional[Dict[str, Any]] = None
    # The full list of saved equalizer presets, or null for none.
    eqPresets: Optional[List[Dict[str, Any]]] = None


class SelectBody(BaseModel):
    pin: Optional[str] = None


class ProfileOut(BaseModel):
    id: int
    name: str
    avatar: str
    color: str
    hasPin: bool
    isKids: bool
    maxAge: Optional[int] = None
    dailyMinutes: Optional[int] = None
    bedtimeStart: Optional[str] = None
    bedtimeEnd: Optional[str] = None
    autoplayNext: bool
    autoSkipIntro: bool = False
    autoSkipCredits: bool = False
    stillWatchingAfter: int = DEFAULT_STILL_WATCHING_AFTER
    hdrMode: str = "auto"
    toneMapping: str = "auto"
    maxQuality: str = "original"
    remoteMaxQuality: str = "original"
    startInWatchMode: bool
    ambientMode: bool = False
    spoilerFree: bool = False
    cinemaTrailers: int = 0
    audioLanguage: Optional[str] = None
    subtitleLanguage: Optional[str] = None
    subtitleStyle: Dict[str, Any]
    playerSettings: Dict[str, Any]
    eqPresets: List[Dict[str, Any]]
    isDefault: bool
    active: bool
    createdAt: Optional[datetime] = None
    updatedAt: Optional[datetime] = None


class ActiveProfileOut(ProfileOut):
    # True when the sign-in session picked this profile, False when it is the default one.
    chosen: bool
    profileCount: int
    minutesWatchedToday: int
    # Plain reason the profile may not start playback now, or null.
    blockedReason: Optional[str] = None


# Player settings of a profile with the defaults of their columns.
PLAYER_SETTING_COLUMNS = {
    "autoSkipIntro": "auto_skip_intro",
    "autoSkipCredits": "auto_skip_credits",
    "stillWatchingAfter": "still_watching_after",
    "hdrMode": "hdr_mode",
    "toneMapping": "tone_mapping",
    "maxQuality": "max_quality",
    "remoteMaxQuality": "remote_max_quality",
    "ambientMode": "ambient_mode",
    "spoilerFree": "spoiler_free",
    "cinemaTrailers": "cinema_trailers",
}
PLAYER_SETTING_DEFAULTS = {
    "autoSkipIntro": False,
    "autoSkipCredits": False,
    "stillWatchingAfter": DEFAULT_STILL_WATCHING_AFTER,
    "hdrMode": "auto",
    "toneMapping": "auto",
    "maxQuality": "original",
    "remoteMaxQuality": "original",
    "ambientMode": False,
    "spoilerFree": False,
    "cinemaTrailers": 0,
}

# Column names of the fields a request may set, beside name, pin and isKids.
COLUMNS = {
    "avatar": "avatar",
    "color": "color",
    "maxAge": "max_age",
    "dailyMinutes": "daily_minutes",
    "bedtimeStart": "bedtime_start",
    "bedtimeEnd": "bedtime_end",
    "audioLanguage": "audio_language",
    "subtitleLanguage": "subtitle_language",
    "autoplayNext": "autoplay_next",
    **PLAYER_SETTING_COLUMNS,
    "startInWatchMode": "start_in_watch_mode",
    "name": "name",
    "isKids": "is_kids",
}


# Fields a request may change but never clear.
NOT_NULL_FIELDS = (
    "name",
    "isKids",
    "autoplayNext",
    "autoSkipIntro",
    "autoSkipCredits",
    "stillWatchingAfter",
    "hdrMode",
    "toneMapping",
    "maxQuality",
    "remoteMaxQuality",
    "startInWatchMode",
    "ambientMode",
    "spoilerFree",
    "cinemaTrailers",
)


def _clockText(value: Optional[clockTime]) -> Optional[str]:
    return value.strftime("%H:%M") if value else None


def serializeProfile(row: Dict[str, Any], activeId: Optional[int], defaultId: Optional[int]) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "avatar": row["avatar"],
        "color": row["color"],
        "hasPin": bool(row["pin_hash"]),
        "isKids": bool(row["is_kids"]),
        "maxAge": row["max_age"],
        "dailyMinutes": row["daily_minutes"],
        "bedtimeStart": _clockText(row["bedtime_start"]),
        "bedtimeEnd": _clockText(row["bedtime_end"]),
        "autoplayNext": bool(row["autoplay_next"]),
        "autoSkipIntro": bool(row.get("auto_skip_intro", False)),
        "autoSkipCredits": bool(row.get("auto_skip_credits", False)),
        "stillWatchingAfter": row.get("still_watching_after", DEFAULT_STILL_WATCHING_AFTER),
        "hdrMode": row.get("hdr_mode") or "auto",
        "toneMapping": row.get("tone_mapping") or "auto",
        "maxQuality": row.get("max_quality") or "original",
        "remoteMaxQuality": row.get("remote_max_quality") or "original",
        "startInWatchMode": bool(row["start_in_watch_mode"]),
        "ambientMode": bool(row.get("ambient_mode", False)),
        "spoilerFree": bool(row.get("spoiler_free", False)),
        "cinemaTrailers": int(row.get("cinema_trailers") or 0),
        "audioLanguage": row["audio_language"],
        "subtitleLanguage": row["subtitle_language"],
        "subtitleStyle": subtitle_style.profileStyle(row),
        "playerSettings": player_settings.fullSettings(row.get("player_settings")),
        "eqPresets": player_settings.storedPresets(row.get("eq_presets")),
        "isDefault": row["id"] == defaultId,
        "active": row["id"] == activeId,
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _dbValue(field: str, value: Any) -> Any:
    if field in ("bedtimeStart", "bedtimeEnd") and value is not None:
        return clockTime.fromisoformat(value)
    return value


async def _requireManager(conn: asyncpg.Connection, currentUser: UserWithPermissions) -> Dict[str, Any]:
    """The active profile, or 403 while it is a kids profile and the account has another kind."""
    active = await profiles.activeProfile(conn, currentUser)
    if active["is_kids"]:
        hasOther = await conn.fetchval(
            "SELECT EXISTS(SELECT 1 FROM viewer_profiles WHERE user_id = $1 AND NOT is_kids)", currentUser.id
        )
        if hasOther:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=KIDS_ONLY_DETAIL)
    return active


async def _ownProfile(conn: asyncpg.Connection, currentUser: UserWithPermissions, profileId: int) -> Dict[str, Any]:
    row = await profiles.profileOf(conn, currentUser.id, profileId)
    if row is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    return row


async def _nameTaken(conn: asyncpg.Connection, userId: int, name: str, exceptId: Optional[int] = None) -> bool:
    return bool(
        await conn.fetchval(
            "SELECT EXISTS(SELECT 1 FROM viewer_profiles WHERE user_id = $1 AND lower(name) = lower($2) "
            "AND id IS DISTINCT FROM $3)",
            userId,
            name,
            exceptId,
        )
    )


async def _profileList(conn: asyncpg.Connection, currentUser: UserWithPermissions) -> List[Dict[str, Any]]:
    active = await profiles.activeProfile(conn, currentUser)
    rows = await profiles.listProfiles(conn, currentUser.id)
    defaultId = rows[0]["id"] if rows else None
    return [serializeProfile(row, active["id"], defaultId) for row in rows]


@router.get("", response_model=List[ProfileOut])
@router.get("/", response_model=List[ProfileOut], include_in_schema=False)
async def listProfiles(
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> List[Dict[str, Any]]:
    """The account's profiles, oldest first. The first one is the default profile."""
    return await _profileList(conn, currentUser)


@router.get("/active", response_model=ActiveProfileOut)
async def getActiveProfile(
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """The profile this sign-in watches as, with its watch time today and whether it may play now."""
    active = await profiles.activeProfile(conn, currentUser)
    defaultId = await profiles.defaultProfileId(conn, currentUser.id)
    count = await conn.fetchval("SELECT count(*) FROM viewer_profiles WHERE user_id = $1", currentUser.id)
    seconds = await profiles.secondsWatchedToday(active["id"])
    return {
        **serializeProfile(active, active["id"], defaultId),
        "chosen": active["chosen"],
        "profileCount": count,
        "minutesWatchedToday": int(seconds // 60),
        "blockedReason": await profiles.playbackAllowed(conn, active),
    }


@router.post("", response_model=ProfileOut, status_code=status.HTTP_201_CREATED)
@router.post("/", response_model=ProfileOut, status_code=status.HTTP_201_CREATED, include_in_schema=False)
async def createProfile(
    body: ProfileCreate,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Add a profile. A kids profile without an age limit gets DEFAULT_KIDS_MAX_AGE."""
    active = await _requireManager(conn, currentUser)
    count = await conn.fetchval("SELECT count(*) FROM viewer_profiles WHERE user_id = $1", currentUser.id)
    if count >= profiles.MAX_PROFILES:
        raise HTTPException(status_code=400, detail=f"An account can have at most {profiles.MAX_PROFILES} profiles.")
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="A profile needs a name.")
    if await _nameTaken(conn, currentUser.id, name):
        raise HTTPException(status_code=400, detail="Another profile already has that name.")
    maxAge = body.maxAge
    if body.isKids and maxAge is None:
        maxAge = profiles.DEFAULT_KIDS_MAX_AGE
    row = await conn.fetchrow(
        """
        INSERT INTO viewer_profiles (
            user_id, name, avatar, color, pin_hash, is_kids, max_age, daily_minutes, bedtime_start,
            bedtime_end, autoplay_next, start_in_watch_mode, audio_language, subtitle_language
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)
        RETURNING *
        """,
        currentUser.id,
        name,
        body.avatar or profiles.DEFAULT_AVATAR,
        body.color or profiles.DEFAULT_COLOR,
        await profiles.hashPin(body.pin) if body.pin else None,
        body.isKids,
        maxAge,
        body.dailyMinutes,
        _dbValue("bedtimeStart", body.bedtimeStart),
        _dbValue("bedtimeEnd", body.bedtimeEnd),
        body.autoplayNext,
        body.startInWatchMode,
        body.audioLanguage,
        body.subtitleLanguage,
    )
    # The player settings are written only when they differ from the column defaults.
    playerSettings = {
        column: getattr(body, field)
        for field, column in PLAYER_SETTING_COLUMNS.items()
        if getattr(body, field) != PLAYER_SETTING_DEFAULTS[field]
    }
    if playerSettings:
        columns = list(playerSettings)
        setters = ", ".join(f"{column} = ${index + 2}" for index, column in enumerate(columns))
        row = await conn.fetchrow(
            f"UPDATE viewer_profiles SET {setters} WHERE id = $1 RETURNING *",
            row["id"],
            *(playerSettings[column] for column in columns),
        )
    defaultId = await profiles.defaultProfileId(conn, currentUser.id)
    return serializeProfile(dict(row), active["id"], defaultId)


async def _requirePinProof(
    conn: asyncpg.Connection, request: Request, currentUser: UserWithPermissions, row: Dict[str, Any], body
) -> None:
    """Raise unless the body carries the profile's current PIN or the account password. Wrong answers are counted."""
    counters = profiles.pinCounters(currentUser.id, clientAddress(request))
    await requireNotLocked(counters)
    if body.currentPin and await profiles.verifyPin(body.currentPin, row["pin_hash"]):
        await clearFailures(counters)
        return
    if body.password:
        hashed = await conn.fetchval("SELECT hashed_password FROM users WHERE id = $1", currentUser.id)
        if hashed and await checkPassword(body.password, hashed):
            await clearFailures(counters)
            return
    await recordFailure(counters)
    await requireNotLocked(counters)
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=WRONG_SECRET_DETAIL)


@router.patch("/{profileId}", response_model=ProfileOut)
async def updateProfile(
    profileId: int,
    body: ProfileUpdate,
    request: Request,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """
    Change the fields the body names. Fields sent as null are cleared. Setting a PIN on a
    profile without one needs nothing more, changing or removing one needs currentPin or password.
    """
    active = await _requireManager(conn, currentUser)
    row = await _ownProfile(conn, currentUser, profileId)
    sent = body.model_fields_set
    assignments: Dict[str, Any] = {}
    if "pin" in sent:
        if row["pin_hash"]:
            await _requirePinProof(conn, request, currentUser, row, body)
        assignments["pin_hash"] = await profiles.hashPin(body.pin) if body.pin else None
    for field, column in COLUMNS.items():
        if field not in sent:
            continue
        value = getattr(body, field)
        if field in NOT_NULL_FIELDS and value is None:
            raise HTTPException(status_code=422, detail=f"{field} can't be empty.")
        if field == "name":
            value = value.strip()
            if not value:
                raise HTTPException(status_code=422, detail="A profile needs a name.")
            if await _nameTaken(conn, currentUser.id, value, profileId):
                raise HTTPException(status_code=400, detail="Another profile already has that name.")
        assignments[column] = _dbValue(field, value)
    if "subtitleStyle" in sent:
        changes = body.subtitleStyle.model_dump(exclude_unset=True) if body.subtitleStyle is not None else None
        assignments["subtitle_style"] = (
            None if changes is None else subtitle_style.mergedStyle(row.get("subtitle_style"), changes)
        )
    try:
        if "playerSettings" in sent:
            assignments["player_settings"] = (
                None
                if body.playerSettings is None
                else player_settings.mergeStored(
                    row.get("player_settings"), player_settings.checkChanges(body.playerSettings)
                )
            )
        if "eqPresets" in sent:
            assignments["eq_presets"] = (
                player_settings.checkPresets(body.eqPresets) or None if body.eqPresets is not None else None
            )
    except player_settings.PlayerSettingsError as error:
        raise HTTPException(status_code=422, detail=str(error))
    becomesKids = assignments.get("is_kids", row["is_kids"])
    if becomesKids and assignments.get("max_age", row["max_age"]) is None:
        assignments["max_age"] = profiles.DEFAULT_KIDS_MAX_AGE
    if assignments:
        columns = list(assignments)
        setters = ", ".join(f"{column} = ${index + 2}" for index, column in enumerate(columns))
        row = dict(
            await conn.fetchrow(
                f"UPDATE viewer_profiles SET {setters}, updated_at = now() WHERE id = $1 RETURNING *",
                profileId,
                *(assignments[column] for column in columns),
            )
        )
    defaultId = await profiles.defaultProfileId(conn, currentUser.id)
    return serializeProfile(row, active["id"], defaultId)


@router.delete("/{profileId}", status_code=status.HTTP_204_NO_CONTENT)
async def deleteProfile(
    profileId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Response:
    """Delete a profile with its watch progress. The last profile of an account stays."""
    await _requireManager(conn, currentUser)
    await _ownProfile(conn, currentUser, profileId)
    count = await conn.fetchval("SELECT count(*) FROM viewer_profiles WHERE user_id = $1", currentUser.id)
    if count <= 1:
        raise HTTPException(status_code=400, detail="An account keeps at least one profile.")
    await conn.execute("DELETE FROM viewer_profiles WHERE id = $1 AND user_id = $2", profileId, currentUser.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{profileId}/select", response_model=ProfileOut)
async def selectProfile(
    profileId: int,
    request: Request,
    body: Optional[SelectBody] = None,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Watch as this profile on the current sign-in. 429 with Retry-After after too many wrong PINs."""
    row = await _ownProfile(conn, currentUser, profileId)
    if row["pin_hash"]:
        counters = profiles.pinCounters(currentUser.id, clientAddress(request))
        await requireNotLocked(counters)
        if not await profiles.verifyPin((body.pin if body else None), row["pin_hash"]):
            await recordFailure(counters)
            await requireNotLocked(counters)
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=WRONG_PIN_DETAIL)
        await clearFailures(counters)
    if not currentUser.sessionId:
        raise HTTPException(
            status_code=400,
            detail="This sign-in can't keep a profile choice. Sign out and in again to switch profiles.",
        )
    await conn.execute(
        "UPDATE user_sessions SET profile_id = $2 WHERE id = $1::uuid AND user_id = $3",
        str(currentUser.sessionId),
        profileId,
        currentUser.id,
    )
    defaultId = await profiles.defaultProfileId(conn, currentUser.id)
    return serializeProfile(row, profileId, defaultId)
