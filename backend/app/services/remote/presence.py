"""
Device presence for play on another device, kept in Dragonfly.

Each device is one JSON record under kinora:remote:device:{userId}:{deviceId} that expires
DEVICE_TTL_SECONDS after its last hello, heartbeat or state update. Its playback state is kept
apart under kinora:remote:state:{userId}:{deviceId} with the same expiry, so a state update
writes only the state and costs one round trip, without reading and writing the whole record
with its capabilities. The set
kinora:remote:devices:{userId} indexes an account's devices and
kinora:remote:byauth:{authSessionId} indexes the devices registered with one sign-in session,
so revoking that session removes them at once. Index members whose record expired are pruned
whenever the index is read.

The user id is part of every key, so a device is only ever found through its own account.
Without Dragonfly there is no presence. Listing answers an empty list and registering does nothing.
"""

import json
import logging
import time
from typing import Any, Dict, Iterable, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.core.cache import getCacheClient

logger = logging.getLogger(__name__)

KEY_PREFIX = "kinora:remote"
# A device is dropped this long after the last message it sent. Clients send a heartbeat
# several times within it.
DEVICE_TTL_SECONDS = 45
# The heartbeat interval the frontend uses, sent to it in the hello answer.
HEARTBEAT_SECONDS = 15
# The account and sign-in session indexes live a few device lifetimes longer than any member.
INDEX_TTL_SECONDS = DEVICE_TTL_SECONDS * 4
MAX_DEVICES_PER_ACCOUNT = 32
DEVICE_ID_PATTERN = r"^[A-Za-z0-9_-]{8,64}$"
MAX_NAME_LENGTH = 80
MAX_TITLE_LENGTH = 300
MAX_URL_LENGTH = 2000
MAX_CAPABILITIES_BYTES = 4096
MAX_TRACKS = 64

DeviceKind = Literal["browser", "tv", "phone"]
# What a device may report playing and be told to load, extras included, see app.services.media_extras.
PlayableMediaType = Literal["movie", "episode", "anime_episode", "track", "extra"]


def deviceKey(userId: int, deviceId: str) -> str:
    return f"{KEY_PREFIX}:device:{userId}:{deviceId}"


def stateKey(userId: int, deviceId: str) -> str:
    return f"{KEY_PREFIX}:state:{userId}:{deviceId}"


def accountIndexKey(userId: int) -> str:
    return f"{KEY_PREFIX}:devices:{userId}"


def authIndexKey(authSessionId: str) -> str:
    return f"{KEY_PREFIX}:byauth:{authSessionId}"


class DeviceHello(BaseModel):
    deviceId: str = Field(..., pattern=DEVICE_ID_PATTERN)
    name: str = Field(..., min_length=1, max_length=MAX_NAME_LENGTH)
    kind: DeviceKind = "browser"
    capabilities: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def stripName(cls, value: str) -> str:
        stripped = " ".join(value.split())
        if not stripped:
            raise ValueError("name is empty")
        return stripped

    @field_validator("capabilities")
    @classmethod
    def limitCapabilities(cls, value: Dict[str, Any]) -> Dict[str, Any]:
        if len(json.dumps(value)) > MAX_CAPABILITIES_BYTES:
            raise ValueError("capabilities are too large")
        return value


class TrackOption(BaseModel):
    index: int
    label: str = Field(..., max_length=MAX_NAME_LENGTH * 2)


class NextItem(BaseModel):
    mediaType: PlayableMediaType
    mediaId: int = Field(..., ge=1)
    title: str = Field(..., max_length=MAX_TITLE_LENGTH)


class SkipOffer(BaseModel):
    """The marked part a skip button jumps past right now, ending at end seconds."""

    kind: Literal["intro", "recap", "credits", "preview"]
    end: float = Field(..., ge=0)


class UpNextCard(BaseModel):
    """The next episode card while it shows. secondsLeft is None when it has no countdown."""

    title: str = Field(..., max_length=MAX_TITLE_LENGTH)
    imageUrl: Optional[str] = Field(None, max_length=MAX_URL_LENGTH)
    secondsLeft: Optional[float] = Field(None, ge=0)


class DeviceState(BaseModel):
    """What a device is playing. Fields beyond the first eight feed the remote control view."""

    playing: bool = False
    mediaType: Optional[PlayableMediaType] = None
    mediaId: Optional[int] = Field(None, ge=1)
    title: Optional[str] = Field(None, max_length=MAX_TITLE_LENGTH)
    position: float = Field(0, ge=0)
    duration: float = Field(0, ge=0)
    paused: bool = True
    volume: float = Field(1, ge=0, le=1)
    muted: bool = False
    subtitle: Optional[str] = Field(None, max_length=MAX_TITLE_LENGTH)
    imageUrl: Optional[str] = Field(None, max_length=MAX_URL_LENGTH)
    audioTracks: List[TrackOption] = Field(default_factory=list, max_length=MAX_TRACKS)
    subtitleTracks: List[TrackOption] = Field(default_factory=list, max_length=MAX_TRACKS)
    audioIndex: Optional[int] = None
    subtitleIndex: Optional[int] = None
    next: Optional[NextItem] = None
    skip: Optional[SkipOffer] = None
    upNext: Optional[UpNextCard] = None


def publicDevice(record: Dict[str, Any]) -> Dict[str, Any]:
    """A device as the API lists it, without the sign-in session and socket it belongs to."""
    return {
        "deviceId": record["deviceId"],
        "name": record["name"],
        "kind": record["kind"],
        "capabilities": record.get("capabilities") or {},
        "state": record.get("state"),
        "updatedAt": record.get("updatedAt"),
    }


def _decode(raw: Optional[str]) -> Optional[Dict[str, Any]]:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except TypeError, ValueError:
        return None
    return value if isinstance(value, dict) else None


def _withState(record: Optional[Dict[str, Any]], rawState: Optional[str]) -> Optional[Dict[str, Any]]:
    """A device record with its stored state and the time of that state, the registration time without one."""
    if record is None:
        return None
    entry = _decode(rawState) or {}
    record = dict(record)
    record["state"] = entry.get("state")
    record["updatedAt"] = entry.get("updatedAt") or record.get("registeredAt")
    return record


async def readDevice(userId: int, deviceId: str) -> Optional[Dict[str, Any]]:
    """The stored record of one of the account's devices with its state, or None."""
    client = await getCacheClient()
    if client is None:
        return None
    rawRecord, rawState = await client.mget([deviceKey(userId, deviceId), stateKey(userId, deviceId)])
    return _withState(_decode(rawRecord), rawState)


async def registerDevice(
    userId: int, hello: DeviceHello, socketId: str, authSessionId: Optional[str]
) -> Optional[Dict[str, Any]]:
    """
    Store or refresh a device from its hello. A device already known keeps its last state.
    Returns the record, or None when the account already has MAX_DEVICES_PER_ACCOUNT other
    devices or Dragonfly is unavailable.
    """
    client = await getCacheClient()
    if client is None:
        return None
    existing = _decode(await client.get(deviceKey(userId, hello.deviceId)))
    if existing is None:
        live = await listDeviceRecords(userId)
        if len(live) >= MAX_DEVICES_PER_ACCOUNT:
            return None
    record = {
        "deviceId": hello.deviceId,
        "name": hello.name,
        "kind": hello.kind,
        "capabilities": hello.capabilities,
        "registeredAt": (existing.get("registeredAt") or existing.get("updatedAt")) if existing else time.time(),
        "socketId": socketId,
        "authSessionId": authSessionId,
    }
    pipe = client.pipeline()
    pipe.set(deviceKey(userId, hello.deviceId), json.dumps(record), ex=DEVICE_TTL_SECONDS)
    # A known device keeps its last state. A new one starts without the state of an expired one.
    if existing is None:
        pipe.delete(stateKey(userId, hello.deviceId))
    else:
        pipe.expire(stateKey(userId, hello.deviceId), DEVICE_TTL_SECONDS)
    pipe.get(stateKey(userId, hello.deviceId))
    pipe.sadd(accountIndexKey(userId), hello.deviceId)
    pipe.expire(accountIndexKey(userId), INDEX_TTL_SECONDS)
    if authSessionId:
        pipe.sadd(authIndexKey(authSessionId), f"{userId}:{hello.deviceId}")
        pipe.expire(authIndexKey(authSessionId), INDEX_TTL_SECONDS)
    results = await pipe.execute()
    return _withState(record, results[2])


async def refreshDevice(userId: int, deviceId: str, authSessionId: Optional[str]) -> bool:
    """Extend a device's expiry. False when the record is gone and the device must say hello again."""
    client = await getCacheClient()
    if client is None:
        return False
    pipe = client.pipeline()
    pipe.expire(deviceKey(userId, deviceId), DEVICE_TTL_SECONDS)
    pipe.expire(stateKey(userId, deviceId), DEVICE_TTL_SECONDS)
    pipe.expire(accountIndexKey(userId), INDEX_TTL_SECONDS)
    if authSessionId:
        pipe.expire(authIndexKey(authSessionId), INDEX_TTL_SECONDS)
    results = await pipe.execute()
    return bool(results[0])


async def updateDeviceState(userId: int, deviceId: str, state: DeviceState) -> Optional[Dict[str, Any]]:
    """
    Store a device's playback state and extend its expiry, in one round trip. Returns the record
    with the new state, or None when the device is not registered.
    """
    client = await getCacheClient()
    if client is None:
        return None
    entry = {"state": state.model_dump(mode="json"), "updatedAt": time.time()}
    rawEntry = json.dumps(entry)
    pipe = client.pipeline()
    pipe.expire(deviceKey(userId, deviceId), DEVICE_TTL_SECONDS)
    pipe.get(deviceKey(userId, deviceId))
    pipe.set(stateKey(userId, deviceId), rawEntry, ex=DEVICE_TTL_SECONDS)
    extended, rawRecord, _stored = await pipe.execute()
    record = _decode(rawRecord) if extended else None
    if record is None:
        await client.delete(stateKey(userId, deviceId))
        return None
    return _withState(record, rawEntry)


async def removeDevice(userId: int, deviceId: str, socketId: Optional[str] = None) -> bool:
    """
    Remove a device. With socketId the record is only removed while it still belongs to that
    socket, so a socket closing late never removes the device a newer socket registered again.
    Returns whether a record was removed.
    """
    client = await getCacheClient()
    if client is None:
        return False
    key = deviceKey(userId, deviceId)
    record = _decode(await client.get(key))
    if record is None:
        pipe = client.pipeline()
        pipe.srem(accountIndexKey(userId), deviceId)
        pipe.delete(stateKey(userId, deviceId))
        await pipe.execute()
        return False
    if socketId is not None and record.get("socketId") != socketId:
        return False
    pipe = client.pipeline()
    pipe.delete(key, stateKey(userId, deviceId))
    pipe.srem(accountIndexKey(userId), deviceId)
    if record.get("authSessionId"):
        pipe.srem(authIndexKey(record["authSessionId"]), f"{userId}:{deviceId}")
    await pipe.execute()
    return True


async def listDeviceRecords(userId: int) -> List[Dict[str, Any]]:
    """Every live device record of an account with its state. Index members whose record expired are pruned."""
    client = await getCacheClient()
    if client is None:
        return []
    deviceIds = sorted(await client.smembers(accountIndexKey(userId)) or [])
    if not deviceIds:
        return []
    raws = await client.mget(
        [deviceKey(userId, deviceId) for deviceId in deviceIds]
        + [stateKey(userId, deviceId) for deviceId in deviceIds]
    )
    records = []
    expired = []
    for deviceId, raw, rawState in zip(deviceIds, raws[: len(deviceIds)], raws[len(deviceIds) :]):
        record = _withState(_decode(raw), rawState)
        if record is None:
            expired.append(deviceId)
        else:
            records.append(record)
    if expired:
        await client.srem(accountIndexKey(userId), *expired)
    return records


async def removeAuthSessionDevices(authSessionIds: Iterable[str]) -> List[int]:
    """
    Remove every device registered with one of the given sign-in sessions. Returns the ids of
    the accounts that lost a device.
    """
    client = await getCacheClient()
    if client is None:
        return []
    affected = set()
    for authSessionId in authSessionIds:
        members = await client.smembers(authIndexKey(authSessionId)) or []
        pipe = client.pipeline()
        for member in members:
            userText, _, deviceId = str(member).partition(":")
            try:
                userId = int(userText)
            except ValueError:
                continue
            pipe.delete(deviceKey(userId, deviceId), stateKey(userId, deviceId))
            pipe.srem(accountIndexKey(userId), deviceId)
            affected.add(userId)
        pipe.delete(authIndexKey(authSessionId))
        await pipe.execute()
    return sorted(affected)
