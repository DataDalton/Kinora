"""Play on another device: presence over the realtime socket, the devices list, commands, account
isolation, command rate limits and removal of a revoked sign-in session's devices."""

import json

import httpx
import pytest
from jose import jwt

from app.core.security import get_password_hash
from app.core.webtransport import webtransport_manager
from app.services.remote import commands, presence
from app.services.remote.messages import handleDeviceMessage

PASSWORD = "correct horse battery"
ORIGIN = "http://kinora.test"


class FakeSocket:
    def __init__(self):
        self.texts = []
        self.closed = None

    async def send_text(self, text: str) -> None:
        self.texts.append(text)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = code

    def messages(self, kind: str):
        return [message for message in map(json.loads, self.texts) if message.get("type") == kind]


@pytest.fixture
async def users(pool):
    made = []

    async def make(username: str, groupNames=("media_manager",)) -> int:
        userId = await pool.fetchval(
            "INSERT INTO users (username, hashed_password, is_active) VALUES ($1, $2, true) RETURNING id",
            username,
            get_password_hash(PASSWORD),
        )
        for name in groupNames:
            await pool.execute(
                "INSERT INTO user_groups (user_id, group_id) SELECT $1, id FROM permission_groups WHERE name = $2",
                userId,
                name,
            )
        made.append(userId)
        return userId

    yield make
    for userId in made:
        await pool.execute("DELETE FROM user_groups WHERE user_id = $1", userId)
        await pool.execute("DELETE FROM users WHERE id = $1", userId)


@pytest.fixture
async def client(pool):
    from app.main import app

    transport = httpx.ASGITransport(app=app, client=("10.20.0.7", 50000))
    async with httpx.AsyncClient(transport=transport, base_url=f"{ORIGIN}/api/v1") as signedOut:
        yield signedOut


@pytest.fixture
def localDelivery(monkeypatch):
    """Delivers realtime messages straight to this process's sockets, the way the Dragonfly listener would."""

    async def publish(message, userId=None, permission=None, deviceId=None):
        envelope = {"userId": userId, "permission": permission, "message": message}
        if deviceId is not None:
            envelope["deviceId"] = deviceId
        await webtransport_manager.deliverLocal(envelope)

    monkeypatch.setattr(webtransport_manager, "publish", publish)


@pytest.fixture
def sockets():
    """Registers fake sockets with the shared manager and disconnects them after the test."""
    opened = []

    async def open_(socketId: str, userId: int, authSessionId=None) -> FakeSocket:
        socket = FakeSocket()
        assert await webtransport_manager.connect(socketId, userId, socket, authSessionId)
        opened.append(socketId)
        return socket

    yield open_
    for socketId in opened:
        webtransport_manager.active_sessions.pop(socketId, None)
    for userId in list(webtransport_manager.user_sessions):
        webtransport_manager.user_sessions[userId] -= set(opened)
        if not webtransport_manager.user_sessions[userId]:
            del webtransport_manager.user_sessions[userId]


async def login(client, username: str) -> dict:
    response = await client.post("/auth/login", data={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return response.json()


def bearer(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def sidOf(tokens: dict) -> str:
    return jwt.get_unverified_claims(tokens["access_token"])["sid"]


async def hello(socketId: str, socket: FakeSocket, deviceId: str, name: str, kind: str = "browser") -> None:
    await handleDeviceMessage(
        webtransport_manager,
        socketId,
        socket,
        {"type": "device_hello", "deviceId": deviceId, "name": name, "kind": kind, "capabilities": {"mse": True}},
    )


async def test_a_device_registers_reports_state_and_is_listed_for_its_account_only(
    client, users, sockets, localDelivery
):
    owner = await users("remote-owner")
    other = await users("remote-other")
    ownerTokens = await login(client, "remote-owner")
    otherTokens = await login(client, "remote-other")
    tv = await sockets("rp-tv", owner, sidOf(ownerTokens))
    phone = await sockets("rp-phone", owner, sidOf(ownerTokens))
    stranger = await sockets("rp-stranger", other, sidOf(otherTokens))

    await hello("rp-tv", tv, "tv-device-0001", "Living room TV", "tv")
    assert tv.messages("device_registered")[0]["heartbeatSeconds"] == presence.HEARTBEAT_SECONDS
    assert phone.messages("remote_devices_changed"), "the account's other sockets hear about the new device"
    assert stranger.texts == []

    state = {"playing": True, "mediaType": "movie", "mediaId": 7, "title": "Heat", "position": 61.5}
    state.update({"duration": 7200, "paused": False, "volume": 0.5})
    await handleDeviceMessage(
        webtransport_manager, "rp-tv", tv, {"type": "device_state", "deviceId": "tv-device-0001", "state": state}
    )
    [update] = phone.messages("remote_device_state")
    assert update["device"]["state"]["title"] == "Heat" and "authSessionId" not in update["device"]
    assert stranger.texts == []

    listed = await client.get("/remote/devices", headers=bearer(ownerTokens))
    assert listed.status_code == 200
    [device] = listed.json()
    assert device["deviceId"] == "tv-device-0001" and device["kind"] == "tv"
    assert device["state"]["position"] == 61.5 and "socketId" not in device

    assert (await client.get("/remote/devices", headers=bearer(otherTokens))).json() == []


async def test_commands_reach_only_the_addressed_device_of_the_same_account(client, users, sockets, localDelivery):
    owner = await users("remote-cmd-owner")
    other = await users("remote-cmd-other")
    ownerTokens = await login(client, "remote-cmd-owner")
    otherTokens = await login(client, "remote-cmd-other")
    tv = await sockets("rc-tv", owner, sidOf(ownerTokens))
    laptop = await sockets("rc-laptop", owner, sidOf(ownerTokens))
    # Another account registers the same device id. It must never receive the owner's commands.
    twin = await sockets("rc-twin", other, sidOf(otherTokens))
    await hello("rc-tv", tv, "shared-device-id", "TV")
    await hello("rc-laptop", laptop, "laptop-device-1", "Laptop")
    await hello("rc-twin", twin, "shared-device-id", "Twin")

    sent = await client.post(
        "/remote/devices/shared-device-id/command",
        json={"command": "seek", "position": 120, "fromDeviceId": "laptop-device-1"},
        headers=bearer(ownerTokens),
    )
    assert sent.status_code == 202, sent.text
    [command] = tv.messages("remote_command")
    assert command["command"] == {"command": "seek", "position": 120.0, "fromDeviceId": "laptop-device-1"}
    assert command["fromName"] == "Laptop"
    assert laptop.messages("remote_command") == [] and twin.messages("remote_command") == []

    # The other account cannot address the owner's laptop, which it does not have.
    refused = await client.post(
        "/remote/devices/laptop-device-1/command", json={"command": "pause"}, headers=bearer(otherTokens)
    )
    assert refused.status_code == 404
    assert laptop.messages("remote_command") == []

    invalid = await client.post(
        "/remote/devices/shared-device-id/command", json={"command": "seek"}, headers=bearer(ownerTokens)
    )
    assert invalid.status_code == 422
    badId = await client.post("/remote/devices/x/command", json={"command": "pause"}, headers=bearer(ownerTokens))
    assert badId.status_code == 422


async def test_load_needs_the_play_permission_for_the_media_type(client, users, sockets, localDelivery):
    owner = await users("remote-noplay", groupNames=())
    tokens = await login(client, "remote-noplay")
    tv = await sockets("rl-tv", owner, sidOf(tokens))
    await hello("rl-tv", tv, "tv-device-0002", "TV")
    response = await client.post(
        "/remote/devices/tv-device-0002/command",
        json={"command": "load", "mediaType": "movie", "mediaId": 3, "position": 30},
        headers=bearer(tokens),
    )
    assert response.status_code == 403
    assert tv.messages("remote_command") == []


async def test_commands_past_the_limit_are_refused(client, users, sockets, localDelivery, monkeypatch):
    monkeypatch.setattr(commands, "COMMAND_LIMIT", 3)
    owner = await users("remote-rate")
    tokens = await login(client, "remote-rate")
    tv = await sockets("rr-tv", owner, sidOf(tokens))
    await hello("rr-tv", tv, "tv-device-0003", "TV")

    statuses = []
    # Ten requests span at most two windows, so one window sees more than the limit.
    for _ in range(10):
        response = await client.post(
            "/remote/devices/tv-device-0003/command", json={"command": "play"}, headers=bearer(tokens)
        )
        statuses.append(response.status_code)
    assert 429 in statuses and statuses.count(202) <= 6
    assert len(tv.messages("remote_command")) == statuses.count(202)


async def test_revoking_a_session_removes_its_devices_and_closes_its_socket(client, users, sockets, localDelivery):
    owner = await users("remote-revoke")
    laptopTokens = await login(client, "remote-revoke")
    tvTokens = await login(client, "remote-revoke")
    laptop = await sockets("rv-laptop", owner, sidOf(laptopTokens))
    tv = await sockets("rv-tv", owner, sidOf(tvTokens))
    await hello("rv-laptop", laptop, "laptop-device-2", "Laptop")
    await hello("rv-tv", tv, "tv-device-0004", "TV", "tv")
    listed = await client.get("/remote/devices", headers=bearer(laptopTokens))
    assert {device["deviceId"] for device in listed.json()} == {"laptop-device-2", "tv-device-0004"}

    revoked = await client.delete(f"/auth/sessions/{sidOf(tvTokens)}", headers=bearer(laptopTokens))
    assert revoked.status_code == 204
    # Revocation removes the records at once, before any process closes the socket.
    listed = await client.get("/remote/devices", headers=bearer(laptopTokens))
    assert [device["deviceId"] for device in listed.json()] == ["laptop-device-2"]
    assert laptop.messages("remote_devices_changed")
    missing = await client.post(
        "/remote/devices/tv-device-0004/command", json={"command": "play"}, headers=bearer(laptopTokens)
    )
    assert missing.status_code == 404

    await webtransport_manager.closeAuthSessionsLocal([sidOf(tvTokens)])
    assert tv.closed == 1008


async def test_a_device_of_a_revoked_session_is_left_out_of_the_list(client, users, sockets, localDelivery, pool):
    owner = await users("remote-stale")
    laptopTokens = await login(client, "remote-stale")
    tvTokens = await login(client, "remote-stale")
    tv = await sockets("rs-tv", owner, sidOf(tvTokens))
    await hello("rs-tv", tv, "tv-device-0005", "TV")
    # The row is revoked without the usual cleanup, as a crashed process would leave it.
    await pool.execute("UPDATE user_sessions SET revoked_at = NOW() WHERE id = $1", sidOf(tvTokens))
    from app.core.auth_cache import setCachedSessionState

    await setCachedSessionState(sidOf(tvTokens), owner, True)
    listed = await client.get("/remote/devices", headers=bearer(laptopTokens))
    assert listed.json() == []
    assert await presence.readDevice(owner, "tv-device-0005") is None


async def test_a_closed_socket_takes_its_devices_with_it(client, users, sockets, localDelivery):
    owner = await users("remote-close")
    tokens = await login(client, "remote-close")
    tv = await sockets("rx-tv", owner, sidOf(tokens))
    phone = await sockets("rx-phone", owner, sidOf(tokens))
    await hello("rx-tv", tv, "tv-device-0006", "TV")
    await webtransport_manager.disconnect("rx-tv")
    assert await presence.readDevice(owner, "tv-device-0006") is None
    assert len(phone.messages("remote_devices_changed")) == 2


async def test_a_late_close_keeps_a_device_registered_again_on_a_new_socket(client, users, sockets, localDelivery):
    owner = await users("remote-reconnect")
    tokens = await login(client, "remote-reconnect")
    old = await sockets("ry-old", owner, sidOf(tokens))
    await hello("ry-old", old, "tv-device-0007", "TV")
    new = await sockets("ry-new", owner, sidOf(tokens))
    await hello("ry-new", new, "tv-device-0007", "TV")
    await webtransport_manager.disconnect("ry-old")
    assert await presence.readDevice(owner, "tv-device-0007") is not None


async def test_state_and_heartbeats_for_unregistered_devices_ask_for_a_hello(client, users, sockets, localDelivery):
    owner = await users("remote-unknown")
    tokens = await login(client, "remote-unknown")
    socket = await sockets("ru-tv", owner, sidOf(tokens))
    await handleDeviceMessage(
        webtransport_manager, "ru-tv", socket, {"type": "device_heartbeat", "deviceId": "tv-device-0008"}
    )
    assert socket.messages("device_unknown")[0]["deviceId"] == "tv-device-0008"

    await hello("ru-tv", socket, "tv-device-0008", "TV")
    from app.core.cache import getCacheClient

    await (await getCacheClient()).delete(presence.deviceKey(owner, "tv-device-0008"))
    await handleDeviceMessage(
        webtransport_manager,
        "ru-tv",
        socket,
        {"type": "device_state", "deviceId": "tv-device-0008", "state": {"playing": False}},
    )
    assert len(socket.messages("device_unknown")) == 2


async def test_a_device_of_a_tv_sign_in_session_is_listed_as_a_tv(client, users, sockets, localDelivery, pool):
    owner = await users("remote-tv-kind")
    phoneTokens = await login(client, "remote-tv-kind")
    tvTokens = await login(client, "remote-tv-kind")
    await pool.execute("UPDATE user_sessions SET kind = 'tv' WHERE id = $1", sidOf(tvTokens))
    tv = await sockets("rk-tv", owner, sidOf(tvTokens))
    phone = await sockets("rk-phone", owner, sidOf(phoneTokens))

    await hello("rk-tv", tv, "tv-device-0010", "Chrome on Linux", "browser")
    await hello("rk-phone", phone, "phone-device-0010", "Safari on iPhone", "phone")

    listed = await client.get("/remote/devices", headers=bearer(phoneTokens))
    kinds = {device["deviceId"]: device["kind"] for device in listed.json()}
    assert kinds == {"tv-device-0010": "tv", "phone-device-0010": "phone"}


async def test_the_session_kind_is_read_once_per_socket(client, users, sockets, localDelivery, pool, monkeypatch):
    import app.core.sessions as sessions

    owner = await users("remote-tv-once")
    tokens = await login(client, "remote-tv-once")
    await pool.execute("UPDATE user_sessions SET kind = 'tv' WHERE id = $1", sidOf(tokens))
    reads = []
    original = sessions.loadSessionKind

    async def countedLoad(conn, sessionId):
        reads.append(sessionId)
        return await original(conn, sessionId)

    monkeypatch.setattr(sessions, "loadSessionKind", countedLoad)
    socket = await sockets("ro-tv", owner, sidOf(tokens))
    await hello("ro-tv", socket, "tv-device-0011", "TV browser")
    await hello("ro-tv", socket, "tv-device-0011", "TV browser")
    await hello("ro-tv", socket, "tv-device-0012", "Second tab")

    assert reads == [sidOf(tokens)]
    assert (await presence.readDevice(owner, "tv-device-0011"))["kind"] == "tv"
    assert (await presence.readDevice(owner, "tv-device-0012"))["kind"] == "tv"


async def test_state_lives_beside_the_record_and_one_update_costs_one_round_trip(users, monkeypatch):
    from app.core import cache

    owner = await users("remote-state-split")
    client = await cache.getCacheClient()
    record = await presence.registerDevice(
        owner, presence.DeviceHello(deviceId="tv-device-0021", name="TV", capabilities={"mse": True}), "rs-1", None
    )
    assert record["state"] is None and record["updatedAt"]
    stored = json.loads(await client.get(presence.deviceKey(owner, "tv-device-0021")))

    calls = []
    original = client.pipeline

    def countedPipeline(*args, **kwargs):
        pipe = original(*args, **kwargs)
        execute = pipe.execute

        async def countedExecute(*executeArgs, **executeKwargs):
            calls.append("pipeline")
            return await execute(*executeArgs, **executeKwargs)

        pipe.execute = countedExecute
        return pipe

    for name in ("get", "set", "expire", "mget", "delete"):
        method = getattr(client, name)

        async def counted(*args, _method=method, _name=name, **kwargs):
            calls.append(_name)
            return await _method(*args, **kwargs)

        monkeypatch.setattr(client, name, counted)
    monkeypatch.setattr(client, "pipeline", countedPipeline)
    updated = await presence.updateDeviceState(
        owner, "tv-device-0021", presence.DeviceState(playing=True, title="Heat", position=12)
    )
    assert calls == ["pipeline"]
    monkeypatch.undo()

    assert updated["state"]["title"] == "Heat" and updated["capabilities"] == {"mse": True}
    assert json.loads(await client.get(presence.deviceKey(owner, "tv-device-0021"))) == stored
    assert (await presence.readDevice(owner, "tv-device-0021"))["state"]["position"] == 12
    assert await presence.refreshDevice(owner, "tv-device-0021", None)
    assert await client.ttl(presence.stateKey(owner, "tv-device-0021")) > 0

    # Saying hello again keeps the state, and removal takes the state with the record.
    again = await presence.registerDevice(
        owner, presence.DeviceHello(deviceId="tv-device-0021", name="TV"), "rs-2", None
    )
    assert again["state"]["title"] == "Heat"
    assert [device["state"]["title"] for device in await presence.listDeviceRecords(owner)] == ["Heat"]
    assert await presence.removeDevice(owner, "tv-device-0021")
    assert await client.exists(presence.stateKey(owner, "tv-device-0021")) == 0

    # A device registered after its record expired starts without the old state.
    await client.set(presence.stateKey(owner, "tv-device-0021"), json.dumps({"state": {"title": "Old"}}), ex=30)
    fresh = await presence.registerDevice(
        owner, presence.DeviceHello(deviceId="tv-device-0021", name="TV"), "rs-3", None
    )
    assert fresh["state"] is None
    await presence.removeDevice(owner, "tv-device-0021")
