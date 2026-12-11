"""Sign-in sessions: creation at login, the devices list, revocation of access and refresh tokens, sign-out,
password changes, administrator revocation, playback cleanup and tokens issued without a session."""

import asyncio
import json
import uuid

import httpx
import pytest
from jose import jwt

from app.core.cache import getCacheClient
from app.core.security import create_access_token, create_refresh_token, get_password_hash
from app.core.sessions import SESSIONS_CHANNEL, playbackBySessionKey, playbackSessionKey

PASSWORD = "correct horse battery"
ORIGIN = "http://kinora.test"
FIREFOX_LINUX = "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0"
CHROME_WINDOWS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@pytest.fixture
async def users(pool):
    """Factory for stored users with a real password, each deleted (with its sessions) after the test."""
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
    """A signed-out client sending a Firefox on Linux User-Agent."""
    from app.main import app

    transport = httpx.ASGITransport(app=app, client=("10.20.0.7", 50000))
    async with httpx.AsyncClient(
        transport=transport, base_url=f"{ORIGIN}/api/v1", headers={"User-Agent": FIREFOX_LINUX}
    ) as signedOut:
        yield signedOut


async def login(client, username: str, userAgent: str = FIREFOX_LINUX) -> dict:
    response = await client.post(
        "/auth/login", data={"username": username, "password": PASSWORD}, headers={"User-Agent": userAgent}
    )
    assert response.status_code == 200, response.text
    return response.json()


def bearer(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def claimsOf(token: str) -> dict:
    return jwt.get_unverified_claims(token)


async def me(client, tokens: dict) -> int:
    return (await client.get("/auth/me", headers=bearer(tokens))).status_code


async def test_login_creates_a_session_named_after_the_device(client, users, pool):
    userId = await users("sess-login")
    tokens = await login(client, "sess-login")
    sessionId = claimsOf(tokens["access_token"])["sid"]
    assert claimsOf(tokens["refresh_token"])["sid"] == sessionId

    row = await pool.fetchrow("SELECT * FROM user_sessions WHERE id = $1", sessionId)
    assert row["user_id"] == userId and row["revoked_at"] is None
    assert row["device_name"] == "Linux computer" and row["ip_address"] == "10.20.0.7"
    assert row["kind"] == "browser"

    current = await client.get("/auth/me", headers=bearer(tokens))
    assert current.status_code == 200 and current.json()["sessionId"] == sessionId

    listed = await client.get("/auth/sessions", headers=bearer(tokens))
    assert listed.status_code == 200
    [session] = listed.json()
    assert session["id"] == sessionId and session["current"] is True
    assert session["browser"] == "Firefox" and session["os"] == "Linux"


async def test_revoking_a_session_refuses_its_access_token_at_once_and_its_refresh(client, users):
    await users("sess-revoke")
    laptop = await login(client, "sess-revoke")
    phone = await login(client, "sess-revoke", CHROME_WINDOWS)
    phoneSession = claimsOf(phone["access_token"])["sid"]
    # The phone's session state is cached as active before the revocation.
    assert await me(client, phone) == 200

    listed = (await client.get("/auth/sessions", headers=bearer(laptop))).json()
    assert {s["id"] for s in listed} == {claimsOf(laptop["access_token"])["sid"], phoneSession}
    assert [s["current"] for s in listed].count(True) == 1

    revoked = await client.delete(f"/auth/sessions/{phoneSession}", headers=bearer(laptop))
    assert revoked.status_code == 204
    assert await me(client, phone) == 401
    assert await me(client, laptop) == 200

    refreshed = await client.post("/auth/refresh", json={"refresh_token": phone["refresh_token"]})
    assert refreshed.status_code == 401

    stillListed = (await client.get("/auth/sessions", headers=bearer(laptop))).json()
    assert [s["id"] for s in stillListed] == [claimsOf(laptop["access_token"])["sid"]]


async def test_refresh_keeps_the_session_and_its_new_tokens_work(client, users):
    await users("sess-refresh")
    tokens = await login(client, "sess-refresh")
    sessionId = claimsOf(tokens["access_token"])["sid"]
    refreshed = await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert refreshed.status_code == 200
    assert claimsOf(refreshed.json()["access_token"])["sid"] == sessionId
    assert await me(client, refreshed.json()) == 200


async def test_a_session_of_another_account_cannot_be_revoked(client, users):
    await users("sess-owner")
    await users("sess-other")
    owner = await login(client, "sess-owner")
    other = await login(client, "sess-other")
    otherSession = claimsOf(other["access_token"])["sid"]
    refused = await client.delete(f"/auth/sessions/{otherSession}", headers=bearer(owner))
    assert refused.status_code == 404
    assert (await client.delete("/auth/sessions/not-a-uuid", headers=bearer(owner))).status_code == 404
    assert await me(client, other) == 200


async def test_revoke_others_keeps_only_the_current_device(client, users):
    await users("sess-others")
    current = await login(client, "sess-others")
    first = await login(client, "sess-others")
    second = await login(client, "sess-others")
    result = await client.post("/auth/sessions/revoke-others", headers=bearer(current))
    assert result.status_code == 200 and result.json() == {"revoked": 2}
    assert await me(client, current) == 200
    assert await me(client, first) == 401
    assert await me(client, second) == 401


async def test_logout_ends_the_session_of_the_access_token(client, users, pool):
    await users("sess-logout")
    tokens = await login(client, "sess-logout")
    sessionId = claimsOf(tokens["access_token"])["sid"]
    response = await client.post("/auth/logout", headers=bearer(tokens))
    assert response.status_code == 204
    assert await pool.fetchval("SELECT revoked_at IS NOT NULL FROM user_sessions WHERE id = $1", sessionId)
    assert await me(client, tokens) == 401
    refreshed = await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert refreshed.status_code == 401


async def test_logout_with_only_a_refresh_token_ends_its_session(client, users, pool):
    await users("sess-logout-refresh")
    tokens = await login(client, "sess-logout-refresh")
    sessionId = claimsOf(tokens["refresh_token"])["sid"]
    response = await client.post("/auth/logout", json={"refresh_token": tokens["refresh_token"]})
    assert response.status_code == 204
    assert await pool.fetchval("SELECT revoked_at IS NOT NULL FROM user_sessions WHERE id = $1", sessionId)
    assert await me(client, tokens) == 401


async def test_logout_without_credentials_still_answers(client):
    assert (await client.post("/auth/logout")).status_code == 204
    garbage = await client.post("/auth/logout", json={"refresh_token": "not.a.token"})
    assert garbage.status_code == 204


async def test_a_password_change_signs_out_every_other_device(client, users):
    await users("sess-password")
    current = await login(client, "sess-password")
    other = await login(client, "sess-password", CHROME_WINDOWS)
    changed = await client.post(
        "/auth/change-password",
        json={"currentPassword": PASSWORD, "newPassword": "a brand new password"},
        headers=bearer(current),
    )
    assert changed.status_code == 200, changed.text
    assert await me(client, current) == 200
    assert await me(client, other) == 401
    refreshed = await client.post("/auth/refresh", json={"refresh_token": current["refresh_token"]})
    assert refreshed.status_code == 200


async def test_an_administrator_lists_and_revokes_a_users_devices(client, users):
    await users("sess-admin", groupNames=("administrator",))
    targetId = await users("sess-target")
    admin = await login(client, "sess-admin")
    target = await login(client, "sess-target")
    targetSession = claimsOf(target["access_token"])["sid"]

    listed = await client.get(f"/users/{targetId}/sessions", headers=bearer(admin))
    assert listed.status_code == 200
    assert [s["id"] for s in listed.json()] == [targetSession]
    assert listed.json()[0]["current"] is False

    revoked = await client.delete(f"/users/{targetId}/sessions/{targetSession}", headers=bearer(admin))
    assert revoked.status_code == 204
    assert await me(client, target) == 401

    again = await login(client, "sess-target")
    everything = await client.post(f"/users/{targetId}/sessions/revoke-all", headers=bearer(admin))
    assert everything.status_code == 200 and everything.json() == {"revoked": 1}
    assert await me(client, again) == 401
    assert await me(client, admin) == 200


async def test_device_management_of_other_users_needs_the_users_permission(client, users):
    await users("sess-plain")
    adminId = await users("sess-plain-admin", groupNames=("administrator",))
    plain = await login(client, "sess-plain")
    assert (await client.get(f"/users/{adminId}/sessions", headers=bearer(plain))).status_code == 403
    assert (await client.post(f"/users/{adminId}/sessions/revoke-all", headers=bearer(plain))).status_code == 403


async def test_an_admin_password_reset_signs_the_user_out_everywhere(client, users):
    await users("sess-reset-admin", groupNames=("administrator",))
    targetId = await users("sess-reset-target")
    admin = await login(client, "sess-reset-admin")
    target = await login(client, "sess-reset-target")
    reset = await client.put(
        f"/users/{targetId}/password", json={"password": "another new password"}, headers=bearer(admin)
    )
    assert reset.status_code == 200, reset.text
    assert await me(client, target) == 401
    assert await me(client, admin) == 200


async def test_a_new_password_from_the_user_editor_signs_the_user_out_everywhere(client, users):
    await users("sess-edit-admin", groupNames=("administrator",))
    targetId = await users("sess-edit-target")
    admin = await login(client, "sess-edit-admin")
    target = await login(client, "sess-edit-target")
    renamed = await client.put(f"/users/{targetId}", json={"username": "sess-edit-target"}, headers=bearer(admin))
    assert renamed.status_code == 200, renamed.text
    assert await me(client, target) == 200, "an edit without a password keeps the user signed in"
    changed = await client.put(f"/users/{targetId}", json={"password": "another new password"}, headers=bearer(admin))
    assert changed.status_code == 200, changed.text
    assert await me(client, target) == 401
    assert await me(client, admin) == 200


async def test_a_token_without_a_session_works_and_its_refresh_starts_one(client, users, pool):
    userId = await users("sess-legacy")
    claims = {"sub": "sess-legacy", "user_id": userId}
    legacy = {"access_token": create_access_token(claims)}
    assert await me(client, legacy) == 200
    current = await client.get("/auth/me", headers=bearer(legacy))
    assert current.json()["sessionId"] is None

    refreshed = await client.post("/auth/refresh", json={"refresh_token": create_refresh_token(claims)})
    assert refreshed.status_code == 200
    sessionId = claimsOf(refreshed.json()["access_token"])["sid"]
    assert await pool.fetchval("SELECT user_id FROM user_sessions WHERE id = $1", sessionId) == userId
    assert await me(client, refreshed.json()) == 200


async def test_a_token_naming_a_missing_or_malformed_session_is_refused(client, users):
    userId = await users("sess-forged")
    for sid in (str(uuid.uuid4()), "not-a-uuid", 12):
        claims = {"sub": "sess-forged", "user_id": userId, "sid": sid}
        assert await me(client, {"access_token": create_access_token(claims)}) == 401
        refreshed = await client.post("/auth/refresh", json={"refresh_token": create_refresh_token(claims)})
        assert refreshed.status_code == 401


async def test_a_session_borrowed_by_another_account_is_refused(client, users):
    await users("sess-lender")
    borrowerId = await users("sess-borrower")
    lender = await login(client, "sess-lender")
    lenderSession = claimsOf(lender["access_token"])["sid"]
    claims = {"sub": "sess-borrower", "user_id": borrowerId, "sid": lenderSession}
    assert await me(client, {"access_token": create_access_token(claims)}) == 401


async def test_revocation_deletes_playback_and_announces_the_session(client, users):
    await users("sess-playback")
    tokens = await login(client, "sess-playback")
    sessionId = claimsOf(tokens["access_token"])["sid"]
    cache = await getCacheClient()
    playIds = ["play-a", "play-b"]
    for playId in playIds:
        await cache.set(playbackSessionKey(playId), "{}", ex=300)
    await cache.sadd(playbackBySessionKey(sessionId), *playIds)

    pubsub = cache.pubsub()
    await pubsub.subscribe(SESSIONS_CHANNEL)
    try:
        await pubsub.get_message(ignore_subscribe_messages=True, timeout=1)
        assert (await client.post("/auth/logout", headers=bearer(tokens))).status_code == 204
        message = None
        for _ in range(50):
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.1)
            if message and sessionId in json.loads(message["data"]).get("sessionIds", []):
                break
            message = None
            await asyncio.sleep(0)
    finally:
        await pubsub.unsubscribe(SESSIONS_CHANNEL)
        await pubsub.aclose()

    assert message is not None
    assert json.loads(message["data"]) == {"type": "session_revoked", "sessionIds": [sessionId]}
    for playId in playIds:
        assert not await cache.exists(playbackSessionKey(playId))
    assert not await cache.exists(playbackBySessionKey(sessionId))


async def test_activity_moves_last_seen_forward_at_most_once_a_minute(client, users, pool):
    await users("sess-touch")
    tokens = await login(client, "sess-touch")
    sessionId = claimsOf(tokens["access_token"])["sid"]
    await pool.execute("UPDATE user_sessions SET last_seen_at = NOW() - INTERVAL '1 hour' WHERE id = $1", sessionId)
    assert await me(client, tokens) == 200
    firstSeen = await pool.fetchval("SELECT last_seen_at FROM user_sessions WHERE id = $1", sessionId)
    assert firstSeen > await pool.fetchval("SELECT NOW() - INTERVAL '1 minute'")

    await pool.execute("UPDATE user_sessions SET last_seen_at = NOW() - INTERVAL '1 hour' WHERE id = $1", sessionId)
    assert await me(client, tokens) == 200
    secondSeen = await pool.fetchval("SELECT last_seen_at FROM user_sessions WHERE id = $1", sessionId)
    assert secondSeen < firstSeen, "a second request inside the minute does not write the row again"
