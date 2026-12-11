"""Forward auth trusts only a listed peer and reads X-Forwarded-For from the right, and realtime messages go out
as text frames to the right sockets, through Dragonfly when it answers and locally when it does not."""

import json

import pytest
from starlette.requests import Request

from app.core import forward_auth
from app.core.webtransport import NOTIFICATION_PERMISSION, WebTransportManager


def requestFrom(peer: str, headers: dict) -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/",
        "headers": [(name.lower().encode(), value.encode()) for name, value in headers.items()],
        "client": (peer, 40000),
    }
    return Request(scope)


def test_the_config_defaults_trust_nobody_and_keep_forward_auth_off():
    assert json.loads(forward_auth.FORWARD_AUTH_SETTINGS[forward_auth.TRUSTED_PROXIES_SETTING_KEY]["value"]) == []
    assert forward_auth.FORWARD_AUTH_SETTINGS[forward_auth.ENABLED_SETTING_KEY]["value"] == "false"


def test_headers_from_an_untrusted_peer_are_ignored():
    request = requestFrom("172.17.0.1", {"Remote-User": "alice", "X-Forwarded-For": "10.0.0.2"})
    assert forward_auth.detect_forward_auth(request, ["10.0.0.2"]) is None
    assert forward_auth.detect_forward_auth(request, []) is None


def test_headers_from_a_trusted_peer_are_read():
    request = requestFrom("10.0.0.2", {"Remote-User": "alice"})
    detected = forward_auth.detect_forward_auth(request, ["10.0.0.0/24"])
    assert detected["username"] == "alice" and detected["provider_name"] == "authelia"


def test_the_client_address_is_the_rightmost_untrusted_hop():
    trusted = ["10.0.0.0/24"]
    viaProxy = requestFrom("10.0.0.2", {"X-Forwarded-For": "6.6.6.6, 203.0.113.9, 10.0.0.5"})
    assert forward_auth.get_client_ip(viaProxy, trusted) == "203.0.113.9"
    direct = requestFrom("203.0.113.20", {"X-Forwarded-For": "1.2.3.4"})
    assert forward_auth.get_client_ip(direct, trusted) == "203.0.113.20", "an untrusted peer's header is ignored"


@pytest.mark.parametrize(
    "key, value, valid",
    [
        (forward_auth.ENABLED_SETTING_KEY, "true", True),
        (forward_auth.ENABLED_SETTING_KEY, "yes", False),
        (forward_auth.TRUSTED_PROXIES_SETTING_KEY, '["10.0.0.2", "172.18.0.0/16"]', True),
        (forward_auth.TRUSTED_PROXIES_SETTING_KEY, '["proxy.local"]', False),
        (forward_auth.TRUSTED_PROXIES_SETTING_KEY, '{"a": 1}', False),
    ],
)
def test_forward_auth_values_are_checked(key, value, valid):
    try:
        forward_auth.validateForwardAuthSetting(key, value)
        accepted = True
    except ValueError:
        accepted = False
    assert accepted is valid


class FakeSocket:
    def __init__(self, failing: bool = False):
        self.texts = []
        self.closed = None
        self.failing = failing

    async def send_text(self, text: str) -> None:
        if self.failing:
            raise RuntimeError("socket gone")
        self.texts.append(text)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = code


@pytest.fixture
def manager(monkeypatch):
    from app.core import webtransport

    accounts = {1: {NOTIFICATION_PERMISSION}, 2: set()}

    async def accountPermissions(userId):
        return accounts.get(userId)

    monkeypatch.setattr(webtransport, "accountPermissions", accountPermissions)

    async def accountPermissionsMany(userIds):
        return {userId: await accountPermissions(userId) for userId in userIds}

    monkeypatch.setattr(webtransport, "accountPermissionsMany", accountPermissionsMany)
    return WebTransportManager()


async def test_a_disabled_account_socket_is_closed_and_not_registered(manager):
    socket = FakeSocket()
    assert await manager.connect("s-missing", 99, socket) is False
    assert socket.closed == 1008 and manager.get_session_count() == 0


async def test_messages_go_out_as_text_to_the_addressed_sockets(manager, monkeypatch):
    from app.core import cache

    async def noDragonfly():
        return None

    monkeypatch.setattr(cache, "getCacheClient", noDragonfly)
    downloads, viewer, broken = FakeSocket(), FakeSocket(), FakeSocket(failing=True)
    await manager.connect("s1", 1, downloads)
    await manager.connect("s2", 2, viewer)
    await manager.connect("s3", 1, broken)

    await manager.broadcast_notification({"id": 5, "title": "Imported"})
    assert [json.loads(t)["notification"]["id"] for t in downloads.texts] == [5]
    assert viewer.texts == [], "a user without the downloads permission gets no notification"
    assert manager.get_user_session_count(1) == 1, "a socket that fails is dropped"

    await manager.send_to_user(2, {"type": "rss_update"})
    assert [json.loads(t)["type"] for t in viewer.texts] == ["rss_update"]
    assert len(downloads.texts) == 1


async def test_messages_are_published_through_dragonfly_and_delivered_by_the_listener(manager, monkeypatch):
    from app.core import cache

    published = []

    class FakeClient:
        async def publish(self, channel, data):
            published.append((channel, data))

    async def dragonfly():
        return FakeClient()

    monkeypatch.setattr(cache, "getCacheClient", dragonfly)
    socket = FakeSocket()
    await manager.connect("s1", 1, socket)
    await manager.send_to_user(1, {"type": "download_complete"})
    assert socket.texts == [], "the sending process delivers through the subscription"
    channel, data = published[0]
    delivered = await manager.deliverLocal(json.loads(data))
    assert delivered == 1 and json.loads(socket.texts[0])["type"] == "download_complete"


async def test_a_background_task_message_reaches_every_user_allowed_to_see_downloads(manager, monkeypatch):
    from app.core import cache

    async def noDragonfly():
        return None

    monkeypatch.setattr(cache, "getCacheClient", noDragonfly)
    downloads, viewer = FakeSocket(), FakeSocket()
    await manager.connect("s1", 1, downloads)
    await manager.connect("s2", 2, viewer)

    # Celery tasks hold no sockets, so they send with no user and the listener fans it out.
    await manager.send_download_complete(None, 7, "movie", "Sintel")
    await manager.send_validation_update(None, "abc", "passed")
    assert [json.loads(t)["type"] for t in downloads.texts] == ["download_complete", "validation_update"]
    assert viewer.texts == []


async def test_a_demoted_account_stops_receiving_permission_messages(monkeypatch):
    from app.core import cache, webtransport

    accounts = {1: {NOTIFICATION_PERMISSION}}
    reads = []

    async def accountPermissions(userId):
        reads.append(userId)
        return accounts.get(userId)

    async def noDragonfly():
        return None

    monkeypatch.setattr(webtransport, "accountPermissions", accountPermissions)

    async def accountPermissionsMany(userIds):
        return {userId: await accountPermissions(userId) for userId in userIds}

    monkeypatch.setattr(webtransport, "accountPermissionsMany", accountPermissionsMany)
    monkeypatch.setattr(cache, "getCacheClient", noDragonfly)
    manager = WebTransportManager()
    socket = FakeSocket()
    await manager.connect("s1", 1, socket)

    await manager.broadcast_notification({"id": 1})
    await manager.broadcast_notification({"id": 2})
    assert len(socket.texts) == 2
    assert reads == [1], "deliveries inside the cache window reuse the permissions read at connect"

    accounts[1] = set()
    manager.permissionCache[1] = (0.0, manager.permissionCache[1][1])
    await manager.broadcast_notification({"id": 3})
    assert len(socket.texts) == 2, "a demoted account gets no permission-addressed message"
    assert manager.get_session_count() == 1


async def test_a_deactivated_account_socket_is_closed_on_delivery(monkeypatch):
    from app.core import cache, webtransport

    accounts = {1: {NOTIFICATION_PERMISSION}}

    async def accountPermissions(userId):
        return accounts.get(userId)

    async def noDragonfly():
        return None

    monkeypatch.setattr(webtransport, "accountPermissions", accountPermissions)

    async def accountPermissionsMany(userIds):
        return {userId: await accountPermissions(userId) for userId in userIds}

    monkeypatch.setattr(webtransport, "accountPermissionsMany", accountPermissionsMany)
    monkeypatch.setattr(cache, "getCacheClient", noDragonfly)
    manager = WebTransportManager()
    socket = FakeSocket()
    await manager.connect("s1", 1, socket)

    del accounts[1]
    manager.permissionCache[1] = (0.0, manager.permissionCache[1][1])
    await manager.send_to_user(1, {"type": "rss_update"})
    assert socket.texts == []
    assert socket.closed == 1008 and manager.get_session_count() == 0
    assert 1 not in manager.permissionCache


async def test_one_delivery_reads_every_uncached_account_in_one_batch(monkeypatch):
    from app.core import cache, webtransport

    batches = []

    async def accountPermissionsMany(userIds):
        batches.append(sorted(userIds))
        return {userId: {NOTIFICATION_PERMISSION} for userId in userIds}

    async def noDragonfly():
        return None

    monkeypatch.setattr(webtransport, "accountPermissionsMany", accountPermissionsMany)
    monkeypatch.setattr(cache, "getCacheClient", noDragonfly)
    manager = WebTransportManager()
    sockets = {userId: FakeSocket() for userId in (1, 2, 3)}
    for userId, socket in sockets.items():
        await manager.connect(f"s{userId}", userId, socket)
    batches.clear()
    for userId in sockets:
        manager.permissionCache[userId] = (0.0, manager.permissionCache[userId][1])

    await manager.broadcast_notification({"id": 9})
    assert batches == [[1, 2, 3]], "the stale accounts are read together"
    assert all(len(socket.texts) == 1 for socket in sockets.values())
    await manager.broadcast_notification({"id": 10})
    assert batches == [[1, 2, 3]], "a second delivery inside the cache window reads nothing"


async def test_a_stalled_socket_is_closed_without_holding_up_the_others(manager, monkeypatch):
    import asyncio

    from app.core import cache, webtransport

    class StalledSocket(FakeSocket):
        async def send_text(self, text: str) -> None:
            await asyncio.sleep(60)

    async def noDragonfly():
        return None

    monkeypatch.setattr(cache, "getCacheClient", noDragonfly)
    monkeypatch.setattr(webtransport, "SEND_TIMEOUT_SECONDS", 0.05)
    stalled, healthy = StalledSocket(), FakeSocket()
    await manager.connect("s-stalled", 1, stalled)
    await manager.connect("s-healthy", 1, healthy)

    loop = asyncio.get_running_loop()
    began = loop.time()
    await manager.broadcast_notification({"id": 3})
    assert loop.time() - began < 1
    assert [json.loads(text)["notification"]["id"] for text in healthy.texts] == [3]
    assert stalled.closed == 1013
    assert manager.get_user_session_count(1) == 1


async def test_the_stream_endpoint_returns_when_connect_refuses(monkeypatch):
    from app.api.v1.endpoints import webtransport as endpoint
    from app.core import security

    class RefusedSocket:
        query_params = {"token": "token"}

        def __init__(self):
            self.closes = 0
            self.reads = 0

        async def accept(self):
            pass

        async def receive_text(self):
            self.reads += 1
            raise AssertionError("receive_text on a refused socket")

        async def close(self, code=1000, reason=""):
            self.closes += 1

    async def refuse(sessionId, userId, socket, authSessionId=None):
        await socket.close(code=1008)
        return False

    monkeypatch.setattr(security, "verify_token", lambda token, kind: {"user_id": 1})
    monkeypatch.setattr(endpoint.webtransport_manager, "connect", refuse)
    socket = RefusedSocket()
    await endpoint.webtransport_endpoint(socket)
    assert socket.reads == 0 and socket.closes == 1


async def test_revoking_a_sign_in_session_closes_only_its_sockets(manager, monkeypatch):
    from app.core import cache

    published = []

    class FakeClient:
        async def publish(self, channel, data):
            published.append(data)

    async def dragonfly():
        return FakeClient()

    monkeypatch.setattr(cache, "getCacheClient", dragonfly)
    revokedSocket, otherDevice, legacy = FakeSocket(), FakeSocket(), FakeSocket()
    await manager.connect("s1", 1, revokedSocket, "sid-a")
    await manager.connect("s2", 1, otherDevice, "sid-b")
    await manager.connect("s3", 1, legacy)

    await manager.closeAuthSessions(["sid-a"])
    assert revokedSocket.closed is None, "every process closes the sockets through the subscription"
    envelope = json.loads(published[0])
    await manager.closeAuthSessionsLocal(envelope["closeAuthSessions"])
    assert revokedSocket.closed == 1008
    assert otherDevice.closed is None and legacy.closed is None
    assert manager.get_session_count() == 2


async def test_the_stream_endpoint_refuses_a_token_of_a_revoked_session(monkeypatch):
    import contextlib

    from app.api.v1.endpoints import webtransport as endpoint
    from app.core import auth_cache, security, sessions
    from app.db import connection

    class Socket:
        query_params = {"token": "token"}

        def __init__(self):
            self.closedWith = None

        async def accept(self):
            pass

        async def close(self, code=1000, reason=""):
            self.closedWith = (code, reason)

    connects = []

    async def connect(*args):
        connects.append(args)
        return False

    async def noState(username, sessionId):
        return None, {"userId": 1, "revoked": True}

    async def isSessionActive(conn, sessionId, userId, state):
        return not state["revoked"]

    @contextlib.asynccontextmanager
    async def fakeConnection():
        yield None

    sid = "0b6f1c9e-4a5d-4f43-9a7e-2f1c3d4e5f60"
    monkeypatch.setattr(security, "verify_token", lambda token, kind: {"user_id": 1, "sub": "alice", "sid": sid})
    monkeypatch.setattr(auth_cache, "getCachedAuthState", noState)
    monkeypatch.setattr(sessions, "isSessionActive", isSessionActive)
    monkeypatch.setattr(connection, "getConnection", fakeConnection)
    monkeypatch.setattr(endpoint.webtransport_manager, "connect", connect)
    socket = Socket()
    await endpoint.webtransport_endpoint(socket)
    assert socket.closedWith == (1008, "Signed out") and connects == []
