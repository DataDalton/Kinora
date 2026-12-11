"""
Watch parties end to end. A sample file is generated with ffmpeg in a temp folder, real
accounts sign in, guests join through the invite link, and the stream service runs in process
on the same Dragonfly index. Covers starting and joining, member and guest sync messages over
fake sockets, chat and stored reactions, guest play sessions under the party's item only,
everything a guest token must not reach, cutting guests off at once on removal, expiry, the
lock and closing to guests, the PIN and join limits, the join log, the ending rules and the sweep.
"""

import json
import shutil
import subprocess
import time
import uuid

import httpx
import pytest
from jose import jwt

from app.core.cache import getCacheClient
from app.core.security import get_password_hash
from app.core.webtransport import webtransport_manager
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.playback import records
from app.services.watch_party import activity, control, join_limits, parties, state
from app.services.watch_party.hub import partyHub
from app.services.watch_party.messages import handleGuestMessage, handleMemberMessage
from app.stream.main import buildAsgiApp
from app.stream.service import StreamService
from tests.integration.api.librarySupport import insertRow

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

PASSWORD = "correct horse battery"
ORIGIN = "http://kinora.test"
CHROME = {
    "videoCodecs": ["h264", "vp9", "av1"],
    "audioCodecs": ["aac", "mp3", "opus", "flac"],
    "containers": ["mp4", "webm"],
    "nativeHls": False,
    "mse": True,
    "hdr": {"hdr10": False, "hlg": False, "dolbyVision": False},
    "maxHeight": 1080,
    "maxAudioChannels": 2,
}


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


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    root = tmp_path_factory.mktemp("party-media")
    paths = {}
    for name in ("Feature", "Other"):
        folder = root / name
        folder.mkdir()
        path = str(folder / f"{name}.mp4")
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x240:rate=24",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=48000",
                "-ac",
                "2",
                "-t",
                "8",
                "-c:v",
                "libx264",
                "-g",
                "48",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                path,
            ],
            check=True,
            capture_output=True,
        )
        paths[name] = path
    yield paths
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="module")
async def movies(pool, media):
    ids = {}
    for name, path in media.items():
        ids[name] = await insertRow(
            pool,
            "movies",
            title=f"Party {name}",
            status="downloaded",
            monitored=True,
            has_file=True,
            file_path=path,
        )
    yield ids
    await pool.execute("DELETE FROM movies WHERE id = ANY($1::int[])", list(ids.values()))
    await pool.execute("DELETE FROM media_files WHERE file_path = ANY($1::text[])", list(media.values()))


@pytest.fixture
async def users(pool):
    made = []

    async def make(prefix: str, groupNames=("viewer",)) -> dict:
        username = f"{prefix}-{uuid.uuid4().hex[:8]}"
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
        return {"id": userId, "username": username}

    yield make
    for userId in made:
        await pool.execute("DELETE FROM watch_parties WHERE host_user_id = $1", userId)
        await pool.execute("DELETE FROM user_groups WHERE user_id = $1", userId)
        await pool.execute("DELETE FROM users WHERE id = $1", userId)


def clientAt(address: str):
    from app.main import app

    transport = httpx.ASGITransport(app=app, client=(address, 50000))
    return httpx.AsyncClient(transport=transport, base_url=f"{ORIGIN}/api/v1")


@pytest.fixture
async def client(pool):
    async with clientAt(f"10.31.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250 + 1}") as signedOut:
        yield signedOut


@pytest.fixture
def localDelivery(monkeypatch):
    """Delivers realtime and party messages straight to this process's sockets, as the Dragonfly listeners would."""

    async def publish(message, userId=None, permission=None, deviceId=None):
        envelope = {"userId": userId, "permission": permission, "message": message}
        if deviceId is not None:
            envelope["deviceId"] = deviceId
        await webtransport_manager.deliverLocal(envelope)

    async def publishParty(envelope):
        await partyHub.deliverLocal(envelope)

    monkeypatch.setattr(webtransport_manager, "publish", publish)
    monkeypatch.setattr(partyHub, "publish", publishParty)
    monkeypatch.setattr(partyHub, "ensureListener", lambda: None)


@pytest.fixture
def sockets():
    opened = []

    async def open_(userId: int, tokens: dict) -> tuple:
        socketId = f"party-{uuid.uuid4().hex[:8]}"
        socket = FakeSocket()
        assert await webtransport_manager.connect(socketId, userId, socket, sidOf(tokens))
        opened.append(socketId)
        return socketId, socket

    yield open_
    for socketId in opened:
        webtransport_manager.active_sessions.pop(socketId, None)
    for userId in list(webtransport_manager.user_sessions):
        webtransport_manager.user_sessions[userId] -= set(opened)
        if not webtransport_manager.user_sessions[userId]:
            del webtransport_manager.user_sessions[userId]
    partyHub.guests.clear()


@pytest.fixture
async def stream(tmp_path):
    service = StreamService(
        str(tmp_path / "cache"),
        1024**3,
        clientFactory=getCacheClient,
        hardwareInfo=HardwareInfo(kind="cpu", encoders={"libx264"}, decoders={"h264"}, filters={"scale", "format"}),
    )
    service.prepareCache()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=buildAsgiApp(service)), base_url="http://kinora.test", timeout=60
    ) as streamClient:
        yield streamClient
    await service.shutdown()


async def login(client, user: dict) -> dict:
    response = await client.post("/auth/login", data={"username": user["username"], "password": PASSWORD})
    assert response.status_code == 200, response.text
    return response.json()


def bearer(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def sidOf(tokens: dict) -> str:
    return jwt.get_unverified_claims(tokens["access_token"])["sid"]


def guestHeader(token: str) -> dict:
    return {"X-Party-Guest": token}


def inviteOf(snapshot: dict) -> str:
    return snapshot["party"]["inviteUrl"].rsplit("/party/", 1)[1]


async def startParty(client, tokens, movieId, **options) -> dict:
    response = await client.post(
        "/parties", json={"mediaType": "movie", "mediaId": movieId, **options}, headers=bearer(tokens)
    )
    assert response.status_code == 200, response.text
    return response.json()


async def joinAsGuest(client, invite: str, name: str = "Sam", pin=None) -> httpx.Response:
    body = {"invite": invite, "name": name}
    if pin is not None:
        body["pin"] = pin
    return await client.post("/parties/guest/join", json=body)


async def guestSessionFor(client, guestToken: str, **extra) -> dict:
    response = await client.post(
        "/parties/guest/sessions", json={"capabilities": CHROME, **extra}, headers=guestHeader(guestToken)
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_the_viewer_group_and_default_groups_can_host(pool):
    from app.core.permissions import DEFAULT_GROUPS

    for group in DEFAULT_GROUPS:
        if group["name"] != "administrator":
            assert "playback.party_host" in group["permissions"], group["name"]
    granted = await pool.fetchval(
        "SELECT COUNT(*) FROM permission_group_permissions pgp JOIN permission_groups pg ON pg.id = pgp.group_id "
        "WHERE pg.name = 'viewer' AND pgp.permission_name = 'playback.party_host'"
    )
    assert granted == 1


async def test_host_starts_member_joins_and_guest_joins_and_plays(
    client, users, movies, stream, sockets, localDelivery
):
    host = await users("party-host")
    member = await users("party-member")
    hostTokens = await login(client, host)
    memberTokens = await login(client, member)
    snapshot = await startParty(client, hostTokens, movies["Feature"], position=3.5, guestControl=False)
    partyId = snapshot["party"]["id"]
    assert snapshot["me"]["isHost"] is True
    assert snapshot["state"]["paused"] is True and snapshot["state"]["position"] == 3.5
    assert snapshot["party"]["inviteUrl"].startswith(f"{ORIGIN}/party/{partyId}.")

    listed = (await client.get("/parties", headers=bearer(memberTokens))).json()
    entry = next(item for item in listed["parties"] if item["id"] == partyId)
    assert entry["joined"] is False and entry["hostName"] == host["username"]
    assert listed["canHost"] is True

    hostSocketId, hostSocket = await sockets(host["id"], hostTokens)
    memberSocketId, memberSocket = await sockets(member["id"], memberTokens)
    joined = await client.post(f"/parties/{partyId}/join", json={}, headers=bearer(memberTokens))
    assert joined.status_code == 200, joined.text
    assert joined.json()["me"]["kind"] == "member"
    assert "inviteUrl" not in joined.json()["party"], "only the host sees the guest link"

    preview = await client.get(f"/parties/guest/invite/{inviteOf(snapshot)}")
    assert preview.status_code == 200
    assert preview.json()["party"]["title"].startswith("Party Feature")
    assert set(preview.json()["party"]) == {
        "id",
        "title",
        "mediaType",
        "mediaId",
        "hostName",
        "guestControl",
        "quality",
        "active",
    }

    guest = await joinAsGuest(client, inviteOf(snapshot), "Sam")
    assert guest.status_code == 200, guest.text
    guestToken = guest.json()["guestToken"]
    assert guest.json()["me"] == {
        "memberId": guest.json()["me"]["memberId"],
        "kind": "guest",
        "name": "Sam",
        "canControl": False,
        "isHost": False,
    }
    guestSocket = FakeSocket()
    partyHub.attach(partyId, guest.json()["me"]["memberId"], guestSocket)

    # The host's player is the clock. Its change reaches the member and the guest.
    await handleMemberMessage(
        webtransport_manager,
        hostSocketId,
        hostSocket,
        {"type": "party_state", "partyId": partyId, "paused": False, "position": 4.0, "rate": 1.0, "reason": "play"},
    )
    synced = memberSocket.messages("party_sync")[-1]
    assert synced["state"]["paused"] is False and synced["state"]["position"] == 4.0
    assert synced["state"]["seq"] == 1
    assert guestSocket.messages("party_sync")[-1]["state"]["seq"] == 1

    # A watch-only guest cannot steer, a member can.
    from app.db import get_pool

    async with (await get_pool()).acquire() as conn:
        refusedReplies = []

        async def reply(answer):
            refusedReplies.append(answer)

        await handleGuestMessage(
            conn,
            guestToken,
            {"type": "party_state", "paused": True, "position": 1.0, "reason": "pause"},
            reply,
            {},
        )
    assert refusedReplies and refusedReplies[0]["type"] == "party_refused"
    assert (await state.currentState(partyId))["seq"] == 1

    await handleMemberMessage(
        webtransport_manager,
        memberSocketId,
        memberSocket,
        {"type": "party_state", "partyId": partyId, "paused": True, "position": 5.0, "reason": "pause"},
    )
    assert hostSocket.messages("party_sync")[-1]["state"]["paused"] is True

    # A heartbeat counts only from the host.
    await handleMemberMessage(
        webtransport_manager,
        memberSocketId,
        memberSocket,
        {"type": "party_state", "partyId": partyId, "paused": False, "position": 9.0, "reason": "heartbeat"},
    )
    assert (await state.currentState(partyId))["position"] == 5.0

    # Clock answers carry the server time.
    await handleMemberMessage(
        webtransport_manager, memberSocketId, memberSocket, {"type": "party_clock", "clientTime": 123.5}
    )
    clock = memberSocket.messages("party_clock")[-1]
    assert clock["clientTime"] == 123.5 and abs(clock["serverTime"] - time.time()) < 5

    # The guest plays the party's item in a session of its own.
    session = await guestSessionFor(client, guestToken, startPosition=2)
    assert session["media"]["mediaId"] == movies["Feature"]
    assert session["startPosition"] == 2
    part = await stream.get(session["streamUrl"], headers={"Range": "bytes=0-99"})
    assert part.status_code == 206
    progress = await client.post(
        f"/parties/guest/sessions/{session['playSessionId']}/progress?t={session['streamUrl'].split('t=', 1)[1]}",
        content=json.dumps({"position": 3, "paused": False}),
    )
    assert progress.status_code == 204

    # A new session replaces the guest's last one.
    replacement = await guestSessionFor(client, guestToken)
    gone = await stream.get(session["streamUrl"], headers={"Range": "bytes=0-99"})
    assert gone.status_code == 410
    again = await stream.get(replacement["streamUrl"], headers={"Range": "bytes=0-99"})
    assert again.status_code == 206

    me = await client.get("/parties/guest/me", headers=guestHeader(guestToken))
    assert me.status_code == 200
    names = {entry["name"] for entry in me.json()["members"]}
    assert {host["username"], member["username"], "Sam"} <= names


async def test_chat_and_reactions_are_shared_and_reactions_replay_on_the_item(
    client, users, movies, sockets, localDelivery
):
    host = await users("party-chat-host")
    hostTokens = await login(client, host)
    snapshot = await startParty(client, hostTokens, movies["Feature"])
    partyId = snapshot["party"]["id"]
    hostSocketId, hostSocket = await sockets(host["id"], hostTokens)
    guest = (await joinAsGuest(client, inviteOf(snapshot), "Robin")).json()
    guestSocket = FakeSocket()
    partyHub.attach(partyId, guest["me"]["memberId"], guestSocket)

    from app.db import get_pool

    async with (await get_pool()).acquire() as conn:

        async def reply(answer):
            guestSocket.texts.append(json.dumps(answer))

        await handleGuestMessage(
            conn, guest["guestToken"], {"type": "party_chat", "text": "  hello\u0007 there "}, reply, {}
        )
        await handleGuestMessage(
            conn, guest["guestToken"], {"type": "party_reaction", "kind": "laugh", "position": 4.25}, reply, {}
        )
        await handleGuestMessage(
            conn, guest["guestToken"], {"type": "party_reaction", "kind": "<script>", "position": 4.0}, reply, {}
        )
    chat = hostSocket.messages("party_chat")[-1]["message"]
    assert chat["text"] == "hello there" and chat["author"] == "Robin" and chat["authorKind"] == "guest"
    reaction = hostSocket.messages("party_reaction")[-1]["reaction"]
    assert reaction == {"kind": "laugh", "position": 4.25, "by": "Robin"}

    await handleMemberMessage(
        webtransport_manager,
        hostSocketId,
        hostSocket,
        {"type": "party_reaction", "partyId": partyId, "kind": "heart", "position": 1.5},
    )
    replay = await client.get(f"/parties/reactions/movie/{movies['Feature']}", headers=bearer(hostTokens))
    assert replay.status_code == 200
    stored = replay.json()["reactions"]
    assert {"kind": "heart", "position": 1.5} in stored and {"kind": "laugh", "position": 4.25} in stored
    assert all(set(item) == {"kind", "position"} for item in stored), "replays name no one"
    assert [item["position"] for item in stored] == sorted(item["position"] for item in stored)

    history = await client.get("/parties/guest/me", headers=guestHeader(guest["guestToken"]))
    assert history.json()["chat"][-1]["text"] == "hello there"


async def test_chat_is_rate_limited(client, users, movies, sockets, localDelivery):
    host = await users("party-chatty")
    hostTokens = await login(client, host)
    snapshot = await startParty(client, hostTokens, movies["Feature"])
    partyId = snapshot["party"]["id"]
    socketId, socket = await sockets(host["id"], hostTokens)
    from app.services.watch_party.messages import CHAT_LIMIT

    for index in range(CHAT_LIMIT + 3):
        await handleMemberMessage(
            webtransport_manager, socketId, socket, {"type": "party_chat", "partyId": partyId, "text": f"line {index}"}
        )
    assert len(socket.messages("party_chat")) == CHAT_LIMIT
    assert socket.messages("party_refused")


async def test_a_guest_token_reaches_nothing_but_its_own_party(client, users, movies):
    host = await users("party-guard-host")
    otherHost = await users("party-guard-other")
    hostTokens = await login(client, host)
    otherTokens = await login(client, otherHost)
    snapshot = await startParty(client, hostTokens, movies["Feature"])
    other = await startParty(client, otherTokens, movies["Other"])
    guest = (await joinAsGuest(client, inviteOf(snapshot), "Kim")).json()
    guestToken = guest["guestToken"]
    session = await guestSessionFor(client, guestToken)
    streamToken = session["streamUrl"].split("t=", 1)[1]

    asBearer = {"Authorization": f"Bearer {guestToken}"}
    streamBearer = {"Authorization": f"Bearer {streamToken}"}
    for headers in (asBearer, streamBearer, guestHeader(guestToken)):
        for method, path, body in (
            ("get", "/movies/", None),
            ("get", f"/watch/item/movie/{movies['Other']}", None),
            ("get", "/auth/me", None),
            ("get", "/parties", None),
            ("get", f"/parties/{other['party']['id']}", None),
            ("get", f"/parties/{snapshot['party']['id']}", None),
            ("post", f"/parties/{other['party']['id']}/join", {}),
            ("get", f"/parties/reactions/movie/{movies['Other']}", None),
            ("post", "/playback/sessions", {"mediaType": "movie", "mediaId": movies["Other"], "capabilities": CHROME}),
            ("get", "/watch/home", None),
            ("get", "/users/", None),
        ):
            response = await client.request(method, path, json=body, headers=headers)
            assert response.status_code == 401, (method, path, headers.keys(), response.status_code)

    # The account progress and stop routes refuse a guest's session, even with its stream token.
    for action in ("progress", "stop"):
        response = await client.post(
            f"/playback/sessions/{session['playSessionId']}/{action}?t={streamToken}",
            content=json.dumps({"position": 1}),
        )
        assert response.status_code == 403, response.text

    # The guest session route takes no item from the request.
    sneaky = await client.post(
        "/parties/guest/sessions",
        json={"mediaType": "movie", "mediaId": movies["Other"], "capabilities": CHROME},
        headers=guestHeader(guestToken),
    )
    assert sneaky.status_code == 200
    assert sneaky.json()["media"]["mediaId"] == movies["Feature"]

    # The guest view of the party names nothing else, and a guest of one party is no guest of another.
    me = (await client.get("/parties/guest/me", headers=guestHeader(guestToken))).json()
    assert me["party"]["id"] == snapshot["party"]["id"]
    assert "rules" not in me["party"] and "inviteUrl" not in me["party"]
    assert (await client.get("/parties/guest/me", headers=guestHeader("x" * 43))).status_code == 401
    assert (await client.get("/parties/guest/me")).status_code == 401


async def test_removed_guests_are_cut_off_at_once_with_their_stream(
    client, users, movies, stream, localDelivery, sockets
):
    host = await users("party-remove-host")
    hostTokens = await login(client, host)
    snapshot = await startParty(client, hostTokens, movies["Feature"])
    partyId = snapshot["party"]["id"]
    guest = (await joinAsGuest(client, inviteOf(snapshot), "Lee")).json()
    session = await guestSessionFor(client, guest["guestToken"])
    assert (await stream.get(session["streamUrl"], headers={"Range": "bytes=0-9"})).status_code == 206
    guestSocket = FakeSocket()
    partyHub.attach(partyId, guest["me"]["memberId"], guestSocket)

    removed = await client.post(
        f"/parties/{partyId}/members/{guest['me']['memberId']}/remove", headers=bearer(hostTokens)
    )
    assert removed.status_code == 204
    assert (await stream.get(session["streamUrl"], headers={"Range": "bytes=0-9"})).status_code == 410
    assert guestSocket.closed is not None
    assert guestSocket.messages("party_removed")
    assert (await client.get("/parties/guest/me", headers=guestHeader(guest["guestToken"]))).status_code == 401
    assert (
        await client.post(
            "/parties/guest/sessions", json={"capabilities": CHROME}, headers=guestHeader(guest["guestToken"])
        )
    ).status_code == 401
    progress = await client.post(
        f"/parties/guest/sessions/{session['playSessionId']}/progress?t={session['streamUrl'].split('t=', 1)[1]}",
        content=json.dumps({"position": 3}),
    )
    assert progress.json()["stop"] is True

    # Removing again or someone who is not there answers 404, and the host cannot be removed.
    hostMember = (await client.get(f"/parties/{partyId}", headers=bearer(hostTokens))).json()["me"]["memberId"]
    assert (
        await client.post(f"/parties/{partyId}/members/{hostMember}/remove", headers=bearer(hostTokens))
    ).status_code == 404


async def test_a_removed_member_hears_nothing_and_cannot_rejoin(client, users, movies, sockets, localDelivery):
    host = await users("party-rm-host")
    member = await users("party-rm-member")
    hostTokens = await login(client, host)
    memberTokens = await login(client, member)
    snapshot = await startParty(client, hostTokens, movies["Feature"])
    partyId = snapshot["party"]["id"]
    joined = (await client.post(f"/parties/{partyId}/join", json={}, headers=bearer(memberTokens))).json()
    memberSocketId, memberSocket = await sockets(member["id"], memberTokens)
    hostSocketId, hostSocket = await sockets(host["id"], hostTokens)
    await client.post(f"/parties/{partyId}/members/{joined['me']['memberId']}/remove", headers=bearer(hostTokens))
    assert memberSocket.messages("party_removed")
    before = len(memberSocket.messages("party_sync"))
    await handleMemberMessage(
        webtransport_manager,
        hostSocketId,
        hostSocket,
        {"type": "party_state", "partyId": partyId, "paused": False, "position": 2, "reason": "play"},
    )
    assert len(memberSocket.messages("party_sync")) == before
    await handleMemberMessage(
        webtransport_manager,
        memberSocketId,
        memberSocket,
        {"type": "party_state", "partyId": partyId, "paused": True, "position": 0, "reason": "pause"},
    )
    assert (await state.currentState(partyId))["paused"] is False
    again = await client.post(f"/parties/{partyId}/join", json={}, headers=bearer(memberTokens))
    assert again.status_code == 403


async def sendAs(socketId, socket, message) -> None:
    await handleMemberMessage(webtransport_manager, socketId, socket, message)


async def test_a_finished_last_item_counts_down_and_queuing_something_stops_it(
    client, users, movies, stream, pool, localDelivery, sockets
):
    host = await users("party-finish-host")
    hostTokens = await login(client, host)
    snapshot = await startParty(client, hostTokens, movies["Feature"])
    partyId = snapshot["party"]["id"]
    assert snapshot["closing"] is None
    hostSocketId, hostSocket = await sockets(host["id"], hostTokens)
    guest = (await joinAsGuest(client, inviteOf(snapshot), "Ash")).json()
    session = await guestSessionFor(client, guest["guestToken"])
    guestSocket = FakeSocket()
    partyHub.attach(partyId, guest["me"]["memberId"], guestSocket)

    # A report naming another item changes nothing, the party's own item starts the countdown.
    finished = {"type": "party_finished", "partyId": partyId, "mediaType": "movie"}
    await sendAs(hostSocketId, hostSocket, {**finished, "mediaId": movies["Other"]})
    assert not hostSocket.messages("party_closing")
    await sendAs(hostSocketId, hostSocket, {**finished, "mediaId": movies["Feature"]})
    closing = hostSocket.messages("party_closing")[-1]["closing"]
    assert closing["reason"] == "finished"
    assert closing["endsAt"] - time.time() == pytest.approx(activity.FINISH_SECONDS, abs=5)
    assert guestSocket.messages("party_closing")[-1]["closing"]["reason"] == "finished"
    reopened = await client.get(f"/parties/{partyId}", headers=bearer(hostTokens))
    assert reopened.json()["closing"]["reason"] == "finished"

    # Queuing something to play next stops the countdown for everyone.
    queued = await client.post(
        f"/parties/{partyId}/queue",
        json={"items": [{"mediaType": "movie", "mediaId": movies["Other"]}]},
        headers=bearer(hostTokens),
    )
    assert queued.status_code == 201, queued.text
    assert hostSocket.messages("party_closing")[-1]["closing"] is None
    assert (await activity.closing(partyId)) is None

    # The next report moves the party on to the queued item instead of counting down.
    await sendAs(hostSocketId, hostSocket, {**finished, "mediaId": movies["Feature"]})
    assert hostSocket.messages("party_moved")[-1]["party"]["mediaId"] == movies["Other"]
    await sendAs(hostSocketId, hostSocket, {**finished, "mediaId": movies["Other"]})
    assert hostSocket.messages("party_closing")[-1]["closing"]["reason"] == "finished"

    # Once the countdown runs out the sweep ends the party and cuts the guest off.
    await activity.writeTimes(partyId, {activity.FIELD_FINISHING: time.time() - 1})
    async with pool.acquire() as conn:
        counts = await control.sweep(conn)
    assert counts[parties.END_FINISHED] >= 1
    assert guestSocket.closed is not None
    assert await records.loadRecord(await getCacheClient(), session["playSessionId"]) is None
    assert hostSocket.messages("party_ended")[-1]["reason"] == parties.END_MESSAGES[parties.END_FINISHED]
    row = await pool.fetchrow("SELECT end_reason FROM watch_parties WHERE id = $1", partyId)
    assert row["end_reason"] == "finished"


async def test_guests_join_only_while_the_host_or_a_member_is_there(client, users, movies, pool, sockets):
    host = await users("party-there-host")
    hostTokens = await login(client, host)
    snapshot = await startParty(client, hostTokens, movies["Feature"])
    partyId = snapshot["party"]["id"]
    client_ = await getCacheClient()
    await client_.delete(parties.presenceKey(partyId))
    refused = await joinAsGuest(client, inviteOf(snapshot), "Early")
    assert refused.status_code == 409
    assert "Nobody is in this watch party" in refused.json()["detail"]
    outcome = await pool.fetchval(
        "SELECT outcome FROM watch_party_joins WHERE party_id = $1 ORDER BY id DESC LIMIT 1", partyId
    )
    assert outcome == parties.OUTCOME_NOBODY_THERE

    # The host's player says hello and the same link lets the guest in.
    hostSocketId, hostSocket = await sockets(host["id"], hostTokens)
    await sendAs(hostSocketId, hostSocket, {"type": "party_hello", "partyId": partyId})
    assert (await joinAsGuest(client, inviteOf(snapshot), "Early")).status_code == 200


async def test_an_idle_party_asks_first_and_an_answer_keeps_it(client, users, movies, pool, localDelivery, sockets):
    host = await users("party-idle-host")
    hostTokens = await login(client, host)
    snapshot = await startParty(client, hostTokens, movies["Feature"], endWhenHostLeaves=False)
    partyId = snapshot["party"]["id"]
    assert snapshot["party"]["rules"]["endWhenHostLeaves"] is False
    hostSocketId, hostSocket = await sockets(host["id"], hostTokens)
    now = time.time()
    async with pool.acquire() as conn:
        party = await parties.loadParty(conn, partyId)
        # The heartbeat of a paused player is no activity, a pause on its own never asks.
        await activity.writeTimes(partyId, {activity.FIELD_ACTIVE: now - activity.IDLE_SECONDS})
        await sendAs(
            hostSocketId,
            hostSocket,
            {"type": "party_state", "partyId": partyId, "paused": True, "position": 3.0, "reason": "heartbeat"},
        )
        assert await activity.review(conn, party, now) is None
        closing = hostSocket.messages("party_closing")[-1]["closing"]
        assert closing == {"reason": "idle", "endsAt": now + activity.IDLE_ANSWER_SECONDS}

        # Anyone answering withdraws the question for everyone.
        await sendAs(hostSocketId, hostSocket, {"type": "party_here", "partyId": partyId})
        assert hostSocket.messages("party_closing")[-1]["closing"] is None
        assert await activity.closing(partyId) is None

        # Asked again and left unanswered, the party ends as idle.
        await activity.writeTimes(partyId, {activity.FIELD_ACTIVE: now - activity.IDLE_SECONDS})
        assert await activity.review(conn, party, now) is None
        later = now + activity.IDLE_ANSWER_SECONDS
        await activity.writeTimes(partyId, {activity.FIELD_PRESENT: later, activity.FIELD_HOST: later})
        assert await activity.review(conn, party, later) == parties.END_IDLE

        # A party nobody is in ends after the empty period, and a lost record starts counting over.
        await activity.forget(partyId)
        await activity.start(partyId, now)
        assert await activity.review(conn, party, now + activity.EMPTY_SECONDS - 1) is None
        assert await activity.review(conn, party, now + activity.EMPTY_SECONDS) == parties.END_EMPTY
        await activity.forget(partyId)
        assert await activity.review(conn, party, now + activity.EMPTY_SECONDS) is None

        # The host being gone ends only a party set to end when the host leaves.
        await activity.start(partyId, now)
        assert await activity.review(conn, party, now + activity.HOST_GONE_SECONDS) is None
        updated = await client.patch(
            f"/parties/{partyId}", json={"endWhenHostLeaves": True}, headers=bearer(hostTokens)
        )
        assert updated.json()["party"]["rules"]["endWhenHostLeaves"] is True
        party = await parties.loadParty(conn, partyId)
        assert await activity.review(conn, party, now + activity.HOST_GONE_SECONDS) == parties.END_HOST_LEFT


async def test_everyone_plays_at_most_the_quality_the_host_plays(client, users, movies):
    host = await users("party-quality-host")
    hostTokens = await login(client, host)
    snapshot = await startParty(client, hostTokens, movies["Feature"], quality="720")
    partyId = snapshot["party"]["id"]
    assert snapshot["party"]["rules"]["quality"] == "720" and snapshot["party"]["quality"] == "720"
    guest = (await joinAsGuest(client, inviteOf(snapshot), "Lee")).json()
    assert guest["party"]["quality"] == "720"
    # The host switching quality in the player changes it for everyone, null is the file's own.
    changed = await client.patch(f"/parties/{partyId}", json={"quality": None}, headers=bearer(hostTokens))
    assert changed.json()["party"]["quality"] is None


async def test_lock_and_closing_to_guests(client, users, movies, stream, localDelivery, sockets):
    host = await users("party-lock-host")
    member = await users("party-lock-member")
    invited = await users("party-lock-invited")
    hostTokens = await login(client, host)
    memberTokens = await login(client, member)
    invitedTokens = await login(client, invited)
    snapshot = await startParty(client, hostTokens, movies["Feature"])
    partyId = snapshot["party"]["id"]
    guest = (await joinAsGuest(client, inviteOf(snapshot), "Jo")).json()
    session = await guestSessionFor(client, guest["guestToken"])

    locked = await client.patch(f"/parties/{partyId}", json={"locked": True}, headers=bearer(hostTokens))
    assert locked.status_code == 200 and locked.json()["party"]["locked"] is True
    refused = await joinAsGuest(client, inviteOf(snapshot), "Late")
    assert refused.status_code == 403
    assert (await client.post(f"/parties/{partyId}/join", json={}, headers=bearer(memberTokens))).status_code == 403
    invitedSocketId, invitedSocket = await sockets(invited["id"], invitedTokens)
    sent = await client.post(
        f"/parties/{partyId}/invite", json={"userIds": [invited["id"]]}, headers=bearer(hostTokens)
    )
    assert sent.json()["invited"] == [invited["id"]]
    assert invitedSocket.messages("party_invite")[0]["party"]["id"] == partyId
    assert (await client.post(f"/parties/{partyId}/join", json={}, headers=bearer(invitedTokens))).status_code == 200

    # Closing the party to guests cuts the guest off at once, stream included.
    closed = await client.patch(f"/parties/{partyId}", json={"allowGuests": False}, headers=bearer(hostTokens))
    assert closed.status_code == 200
    assert (await stream.get(session["streamUrl"], headers={"Range": "bytes=0-9"})).status_code == 410
    assert (await client.get("/parties/guest/me", headers=guestHeader(guest["guestToken"]))).status_code == 401

    joins = (await client.get(f"/parties/{partyId}/joins", headers=bearer(hostTokens))).json()["joins"]
    outcomes = [entry["outcome"] for entry in joins]
    assert "locked" in outcomes and "joined" in outcomes
    assert (await client.get(f"/parties/{partyId}/joins", headers=bearer(invitedTokens))).status_code == 403


async def test_pin_and_join_limits(users, movies, pool):
    host = await users("party-pin-host")
    async with clientAt("10.41.0.1") as hostClient:
        hostTokens = await login(hostClient, host)
        snapshot = await startParty(hostClient, hostTokens, movies["Feature"], pin="4321", maxGuests=50)
    partyId = snapshot["party"]["id"]
    invite = inviteOf(snapshot)

    async with clientAt("10.41.0.2") as guesser:
        preview = (await guesser.get(f"/parties/guest/invite/{invite}")).json()
        assert preview["needsPin"] is True
        assert (await joinAsGuest(guesser, invite, "NoPin")).status_code == 403
        for _ in range(join_limits.PIN_ADDRESS_LIMIT - 1):
            assert (await joinAsGuest(guesser, invite, "Guess", pin="0000")).status_code == 403
        locked = await joinAsGuest(guesser, invite, "Guess", pin="4321")
        assert locked.status_code == 429, "the address is locked even with the right PIN"
        assert int(locked.headers["retry-after"]) > 0

    async with clientAt("10.41.0.3") as honest:
        ok = await joinAsGuest(honest, invite, "Right", pin="4321")
        assert ok.status_code == 200, "another address is not locked by the first one's guesses"

    # Many addresses together lock PIN entry for the whole party.
    for index in range(join_limits.PIN_PARTY_LIMIT):
        async with clientAt(f"10.42.{index}.9") as spread:
            await joinAsGuest(spread, invite, "Spread", pin="1111")
    async with clientAt("10.43.0.1") as fresh:
        assert (await joinAsGuest(fresh, invite, "Fresh", pin="4321")).status_code == 429

    outcomes = await pool.fetch(
        "SELECT outcome, COUNT(*) AS n FROM watch_party_joins WHERE party_id = $1 GROUP BY outcome", partyId
    )
    counted = {row["outcome"]: row["n"] for row in outcomes}
    assert counted["bad_pin"] >= join_limits.PIN_ADDRESS_LIMIT
    assert counted["joined"] == 1
    assert counted["rate_limited"] >= 2


async def test_join_attempts_and_unknown_links_are_limited_per_address(users, movies):
    host = await users("party-flood-host")
    async with clientAt("10.44.0.1") as hostClient:
        hostTokens = await login(hostClient, host)
        snapshot = await startParty(hostClient, hostTokens, movies["Feature"], maxGuests=50)
    invite = inviteOf(snapshot)
    async with clientAt("10.44.0.2") as flooder:
        statuses = [
            (await joinAsGuest(flooder, invite, f"Bot {index}")).status_code
            for index in range(join_limits.JOIN_ADDRESS_LIMIT + 2)
        ]
        assert statuses[: join_limits.JOIN_ADDRESS_LIMIT] == [200] * join_limits.JOIN_ADDRESS_LIMIT
        assert statuses[-1] == 429

    partyId = snapshot["party"]["id"]
    async with clientAt("10.44.0.3") as prober:
        for index in range(join_limits.BAD_INVITE_ADDRESS_LIMIT):
            response = await prober.get(f"/parties/guest/invite/{partyId}.{'A' * 31}{index % 10}")
            assert response.status_code == 404
        assert (await prober.get(f"/parties/guest/invite/{invite}")).status_code == 429

    # A new link replaces the old one. Guests already in stay.
    async with clientAt("10.44.0.4") as hostClient:
        rotated = await hostClient.post(f"/parties/{partyId}/invite-link", headers=bearer(hostTokens))
        assert rotated.status_code == 200 and rotated.json()["qrCode"].startswith("data:image/png")
        assert (await hostClient.get(f"/parties/guest/invite/{invite}")).status_code == 404
        newInvite = rotated.json()["inviteUrl"].rsplit("/party/", 1)[1]
        assert (await hostClient.get(f"/parties/guest/invite/{newInvite}")).status_code == 200


async def test_guest_limit_and_names(client, users, movies):
    host = await users("party-full-host")
    hostTokens = await login(client, host)
    snapshot = await startParty(client, hostTokens, movies["Feature"], maxGuests=2)
    invite = inviteOf(snapshot)
    first = await joinAsGuest(client, invite, "Alex")
    second = await joinAsGuest(client, invite, "alex")
    assert second.json()["me"]["name"] == "alex 2"
    assert (await joinAsGuest(client, invite, "Third")).status_code == 409
    assert (await joinAsGuest(client, invite, "\u0000\u0007 ")).status_code in (409, 422)
    assert first.status_code == 200


async def test_a_new_party_has_no_guest_limit_and_the_file_quality(client, users, movies):
    host = await users("party-open-host")
    hostTokens = await login(client, host)
    snapshot = await startParty(client, hostTokens, movies["Feature"])
    rules = snapshot["party"]["rules"]
    assert rules["maxGuests"] is None and rules["quality"] is None and rules["endWhenHostLeaves"] is True
    partyId = snapshot["party"]["id"]
    invite = inviteOf(snapshot)
    # More guests than any limit the old default allowed all get in.
    for number in range(10):
        assert (await joinAsGuest(client, invite, f"Guest {number}")).status_code == 200
    limited = await client.patch(f"/parties/{partyId}", json={"maxGuests": 10}, headers=bearer(hostTokens))
    assert limited.status_code == 200 and limited.json()["party"]["rules"]["maxGuests"] == 10
    assert (await joinAsGuest(client, invite, "Eleventh")).status_code == 409
    # A null limit removes it again, and a change to another rule leaves the limit alone.
    opened = await client.patch(f"/parties/{partyId}", json={"maxGuests": None}, headers=bearer(hostTokens))
    assert opened.json()["party"]["rules"]["maxGuests"] is None
    await client.patch(f"/parties/{partyId}", json={"guestControl": True}, headers=bearer(hostTokens))
    assert (await joinAsGuest(client, invite, "Eleventh")).status_code == 200


async def test_hosting_needs_the_permission_and_ending_tells_everyone(
    client, users, movies, sockets, localDelivery, pool
):
    host = await users("party-end-host")
    requester = await users("party-no-host", groupNames=())
    hostTokens = await login(client, host)
    noTokens = await login(client, requester)
    refused = await client.post(
        "/parties", json={"mediaType": "movie", "mediaId": movies["Feature"]}, headers=bearer(noTokens)
    )
    assert refused.status_code == 403
    snapshot = await startParty(client, hostTokens, movies["Feature"])
    partyId = snapshot["party"]["id"]
    hostSocketId, hostSocket = await sockets(host["id"], hostTokens)
    guest = (await joinAsGuest(client, inviteOf(snapshot), "Pat")).json()
    guestSocket = FakeSocket()
    partyHub.attach(partyId, guest["me"]["memberId"], guestSocket)
    assert (await client.post(f"/parties/{partyId}/end", headers=bearer(hostTokens))).status_code == 204
    assert hostSocket.messages("party_ended")
    assert guestSocket.closed is not None
    assert (await client.get("/parties/guest/me", headers=guestHeader(guest["guestToken"]))).status_code == 401
    assert (await client.get(f"/parties/guest/invite/{inviteOf(snapshot)}")).json()["ended"] is True


async def test_the_sweep_ends_parties_of_hosts_who_lost_access(client, users, movies, pool, localDelivery):
    host = await users("party-lost-host")
    hostTokens = await login(client, host)
    snapshot = await startParty(client, hostTokens, movies["Feature"])
    partyId = snapshot["party"]["id"]
    await pool.execute("UPDATE users SET is_active = false WHERE id = $1", host["id"])
    async with pool.acquire() as conn:
        counts = await control.sweep(conn)
    assert counts[parties.END_HOST_LOST_ACCESS] >= 1
    assert (await pool.fetchval("SELECT end_reason FROM watch_parties WHERE id = $1", partyId)) == "host_access"
