"""
Commands from one of an account's devices to another.

A command is published as a remote_command realtime message addressed to the account and the
target device id together. Delivery only writes it to sockets of that account that registered
that device id, so a command can never reach a device of another account. Each account may send
COMMAND_LIMIT commands per COMMAND_WINDOW_SECONDS, counted in Dragonfly across every process.
"""

import time
from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, Field, model_validator

from app.core.cache import getCacheClient
from app.services.remote.presence import DEVICE_ID_PATTERN, KEY_PREFIX, PlayableMediaType

COMMAND_LIMIT = 40
COMMAND_WINDOW_SECONDS = 10
# The longest position a seek or load may name, one week of playback.
MAX_POSITION_SECONDS = 7 * 24 * 3600

CommandName = Literal["play", "pause", "seek", "stop", "next", "cancelNext", "volume", "load", "audio", "subtitle"]


class RemoteCommand(BaseModel):
    command: CommandName
    position: Optional[float] = Field(None, ge=0, le=MAX_POSITION_SECONDS)
    volume: Optional[float] = Field(None, ge=0, le=1)
    muted: Optional[bool] = None
    mediaType: Optional[PlayableMediaType] = None
    mediaId: Optional[int] = Field(None, ge=1)
    # The audio or subtitle stream index for audio and subtitle. A subtitle command without one turns subtitles off.
    index: Optional[int] = Field(None, ge=0)
    fromDeviceId: Optional[str] = Field(None, pattern=DEVICE_ID_PATTERN)

    @model_validator(mode="after")
    def requireArguments(self) -> "RemoteCommand":
        if self.command == "seek" and self.position is None:
            raise ValueError("seek needs a position")
        if self.command == "volume" and self.volume is None and self.muted is None:
            raise ValueError("volume needs a volume or muted")
        if self.command == "load" and (self.mediaType is None or self.mediaId is None):
            raise ValueError("load needs a mediaType and a mediaId")
        if self.command == "audio" and self.index is None:
            raise ValueError("audio needs an index")
        return self


class CommandRateLimited(Exception):
    """The account sent more commands than the window allows."""

    def __init__(self, retryAfter: int):
        super().__init__("Too many remote commands")
        self.retryAfter = retryAfter


def rateKey(userId: int, window: int) -> str:
    return f"{KEY_PREFIX}:commands:{userId}:{window}"


async def countCommand(userId: int) -> None:
    """Count one command for the account and raise CommandRateLimited past COMMAND_LIMIT in the window."""
    client = await getCacheClient()
    if client is None:
        return
    now = time.time()
    window = int(now // COMMAND_WINDOW_SECONDS)
    key = rateKey(userId, window)
    pipe = client.pipeline()
    pipe.incr(key)
    pipe.expire(key, COMMAND_WINDOW_SECONDS * 2)
    count, _ = await pipe.execute()
    if int(count) > COMMAND_LIMIT:
        retryAfter = max(1, int((window + 1) * COMMAND_WINDOW_SECONDS - now) + 1)
        raise CommandRateLimited(retryAfter)


def commandMessage(deviceId: str, command: RemoteCommand, fromName: Optional[str]) -> Dict[str, Any]:
    """The realtime message the target device receives."""
    return {
        "type": "remote_command",
        "deviceId": deviceId,
        "command": command.model_dump(mode="json", exclude_none=True),
        "fromName": fromName,
        "sentAt": time.time(),
    }


async def deliverCommand(userId: int, deviceId: str, command: RemoteCommand, fromName: Optional[str]) -> None:
    """Publish a command to the sockets of the account's device, in every API process."""
    from app.core.webtransport import webtransport_manager

    await webtransport_manager.publishToDevice(userId, deviceId, commandMessage(deviceId, command, fromName))
