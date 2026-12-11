"""Play on another device: command validation, device-addressed delivery, socket budgets and device limits."""

import json

import pytest
from pydantic import ValidationError

from app.core.webtransport import WebTransportManager
from app.services.remote import messages, presence
from app.services.remote.commands import RemoteCommand, commandMessage


class FakeSocket:
    def __init__(self):
        self.texts = []
        self.closed = None

    async def send_text(self, text: str) -> None:
        self.texts.append(text)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = code


@pytest.fixture
def manager(monkeypatch):
    from app.core import webtransport

    async def accountPermissions(userId):
        return {"movies.play"} if userId in (1, 2) else None

    monkeypatch.setattr(webtransport, "accountPermissions", accountPermissions)

    async def accountPermissionsMany(userIds):
        return {userId: await accountPermissions(userId) for userId in userIds}

    monkeypatch.setattr(webtransport, "accountPermissionsMany", accountPermissionsMany)
    return WebTransportManager()


@pytest.mark.parametrize(
    "body",
    [
        {"command": "seek"},
        {"command": "volume"},
        {"command": "load", "mediaType": "movie"},
        {"command": "audio"},
        {"command": "rewind"},
        {"command": "seek", "position": -1},
        {"command": "volume", "volume": 2},
        {"command": "pause", "fromDeviceId": "bad id"},
    ],
)
def test_commands_without_their_arguments_are_refused(body):
    with pytest.raises(ValidationError):
        RemoteCommand.model_validate(body)


def test_a_subtitle_command_without_an_index_turns_subtitles_off():
    command = RemoteCommand.model_validate({"command": "subtitle"})
    message = commandMessage("device-0001", command, None)
    assert message["command"] == {"command": "subtitle"} and message["type"] == "remote_command"


def test_device_hello_and_state_are_bounded():
    with pytest.raises(ValidationError):
        presence.DeviceHello.model_validate({"deviceId": "short", "name": "TV"})
    with pytest.raises(ValidationError):
        presence.DeviceHello.model_validate({"deviceId": "device-0001", "name": "   "})
    with pytest.raises(ValidationError):
        presence.DeviceHello.model_validate(
            {"deviceId": "device-0001", "name": "TV", "capabilities": {"x": "y" * presence.MAX_CAPABILITIES_BYTES}}
        )
    with pytest.raises(ValidationError):
        presence.DeviceState.model_validate({"volume": 3})
    hello = presence.DeviceHello.model_validate({"deviceId": "device-0001", "name": "  Living   room ", "kind": "tv"})
    assert hello.name == "Living room"


async def test_a_device_addressed_message_reaches_only_that_device_of_that_user(manager):
    tv, laptop, twin = FakeSocket(), FakeSocket(), FakeSocket()
    await manager.connect("s-tv", 1, tv)
    await manager.connect("s-laptop", 1, laptop)
    await manager.connect("s-twin", 2, twin)
    assert manager.attachDevice("s-tv", "device-0001", 4)
    assert manager.attachDevice("s-twin", "device-0001", 4)

    delivered = await manager.deliverLocal(
        {"userId": 1, "permission": None, "deviceId": "device-0001", "message": {"type": "remote_command"}}
    )
    assert delivered == 1
    assert [json.loads(text)["type"] for text in tv.texts] == ["remote_command"]
    assert laptop.texts == [] and twin.texts == []

    # An envelope with a device but no user reaches nobody.
    assert await manager.deliverLocal({"deviceId": "device-0001", "message": {"type": "remote_command"}}) == 0


def test_a_socket_holds_a_limited_number_of_devices(manager):
    manager.active_sessions["s1"] = {"user_id": 1, "devices": set()}
    assert all(manager.attachDevice("s1", f"device-000{index}", 2) for index in range(2))
    assert manager.attachDevice("s1", "device-0009", 2) is False
    assert manager.attachDevice("s1", "device-0000", 2), "a device already held is accepted again"
    manager.detachDevice("s1", "device-0000")
    assert manager.socketDevices("s1") == {"device-0001"}
    assert manager.attachDevice("missing", "device-0001", 2) is False


def test_device_messages_past_the_socket_budget_are_dropped():
    sessionData = {}
    allowed = [messages.withinSocketBudget(sessionData) for _ in range(messages.SOCKET_MESSAGE_LIMIT + 5)]
    assert allowed.count(True) == messages.SOCKET_MESSAGE_LIMIT and allowed[-1] is False


def test_only_device_messages_are_handled():
    assert messages.isDeviceMessage({"type": "device_hello"})
    assert not messages.isDeviceMessage({"type": "remote_command"})
    assert not messages.isDeviceMessage(["device_hello"])


async def test_messages_from_an_unregistered_socket_are_ignored(manager):
    socket = FakeSocket()
    await messages.handleDeviceMessage(manager, "missing", socket, {"type": "device_hello", "deviceId": "x"})
    assert socket.texts == []


async def test_disconnect_removes_the_socket_devices(manager, monkeypatch):
    removed = []

    async def socketClosed(userId, socketId, deviceIds):
        removed.append((userId, socketId, sorted(deviceIds)))

    monkeypatch.setattr(messages, "socketClosed", socketClosed)
    await manager.connect("s1", 1, FakeSocket())
    manager.attachDevice("s1", "device-0001", 4)
    await manager.disconnect("s1")
    assert removed == [(1, "s1", ["device-0001"])]


async def test_the_stream_endpoint_hands_json_device_messages_to_the_handler(monkeypatch):
    from fastapi import WebSocketDisconnect

    from app.api.v1.endpoints import webtransport as endpoint
    from app.core import security

    handled = []

    class Socket:
        query_params = {"token": "token"}

        def __init__(self):
            self.incoming = ["ping", "not json", json.dumps({"type": "device_heartbeat", "deviceId": "device-0001"})]
            self.incoming.append(json.dumps({"type": "other"}))
            self.sent = []

        async def accept(self):
            pass

        async def receive_text(self):
            if not self.incoming:
                raise WebSocketDisconnect()
            return self.incoming.pop(0)

        async def send_text(self, text):
            self.sent.append(text)

        async def close(self, code=1000, reason=""):
            pass

    async def connect(sessionId, userId, socket, authSessionId=None):
        return True

    async def disconnect(sessionId):
        pass

    async def handle(manager, sessionId, socket, message):
        handled.append(message["type"])

    monkeypatch.setattr(security, "verify_token", lambda token, kind: {"user_id": 1})
    monkeypatch.setattr(endpoint.webtransport_manager, "connect", connect)
    monkeypatch.setattr(endpoint.webtransport_manager, "disconnect", disconnect)
    monkeypatch.setattr(endpoint, "handleDeviceMessage", handle)
    socket = Socket()
    await endpoint.webtransport_endpoint(socket)
    assert socket.sent == ["pong"] and handled == ["device_heartbeat"]


def test_device_state_carries_the_skip_offer_and_next_card():
    state = presence.DeviceState.model_validate(
        {
            "playing": True,
            "skip": {"kind": "intro", "end": 92.5},
            "upNext": {"title": "S1E2", "imageUrl": "https://image.tmdb.org/t/p/w300/a.jpg", "secondsLeft": 7},
        }
    ).model_dump()
    assert state["skip"] == {"kind": "intro", "end": 92.5}
    assert state["upNext"]["secondsLeft"] == 7
    with pytest.raises(ValueError):
        presence.DeviceState.model_validate({"skip": {"kind": "ending", "end": 3}})
    without = presence.DeviceState.model_validate({"upNext": {"title": "S1E2"}}).model_dump()
    assert without["upNext"]["secondsLeft"] is None


def test_cancel_next_is_a_command():
    from app.services.remote import commands

    assert commands.RemoteCommand.model_validate({"command": "cancelNext"}).command == "cancelNext"
