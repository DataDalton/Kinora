"""TV sign-in by phone approval: starting a link, approving or denying it from a signed-in phone,
picking up the tokens once, expiry, the rate limits, the kids profile refusal, and the TV session in
the signed-in devices list."""

import hashlib
import itertools

import httpx
import pytest
from jose import jwt

from app.core import device_links as links
from app.core import lan_tls
from app.core.cache import getCacheClient
from app.core.security import create_access_token, get_password_hash
from app.services import profiles

PASSWORD = "correct horse battery"
ORIGIN = "http://kinora.test"
PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile Safari/604.1"
SAMSUNG_TV = (
    "Mozilla/5.0 (SMART-TV; LINUX; Tizen 7.0) AppleWebKit/537.36 (KHTML, like Gecko) "
    "SamsungBrowser/5.0 Chrome/94.0.4606.31 TV Safari/537.36"
)

# Each client gets its own address, so the per-address limits of one test never reach another.
_addresses = itertools.count(1)


@pytest.fixture
async def users(pool):
    """Factory for stored users with a password and a default profile, deleted after the test."""
    made = []

    async def make(username: str) -> dict:
        userId = await pool.fetchval(
            "INSERT INTO users (username, hashed_password, is_active) VALUES ($1, $2, true) RETURNING id",
            username,
            get_password_hash(PASSWORD),
        )
        await pool.execute(
            "INSERT INTO user_groups (user_id, group_id) SELECT $1, id FROM permission_groups WHERE name = 'viewer'",
            userId,
        )
        async with pool.acquire() as conn:
            profileId = await profiles.createDefaultProfile(conn, userId, username)
        made.append(userId)
        return {"id": userId, "username": username, "profileId": profileId}

    yield make
    client = await getCacheClient()
    for userId in made:
        if client is not None:
            for key, _limit in links.wrongCodeCounters(userId, None):
                prefix = key.rsplit(":", 1)[0]
                for found in await client.keys(f"{prefix}:*"):
                    await client.delete(found)
            for key, _limit in profiles.pinCounters(userId, None):
                prefix = key.rsplit(":", 1)[0]
                for found in await client.keys(f"{prefix}:*"):
                    await client.delete(found)
        await pool.execute("DELETE FROM users WHERE id = $1", userId)


def clientFor(userAgent: str) -> httpx.AsyncClient:
    from app.main import app

    number = next(_addresses)
    address = f"10.40.{number // 250}.{number % 250 + 1}"
    transport = httpx.ASGITransport(app=app, client=(address, 50000))
    return httpx.AsyncClient(transport=transport, base_url=f"{ORIGIN}/api/v1", headers={"User-Agent": userAgent})


@pytest.fixture
async def tv(pool):
    async with clientFor(SAMSUNG_TV) as client:
        yield client


@pytest.fixture
async def phone(pool):
    async with clientFor(PHONE) as client:
        yield client


async def login(client, username: str) -> dict:
    response = await client.post("/auth/login", data={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return response.json()


def bearer(tokens: dict) -> dict:
    token = tokens.get("access_token") or tokens.get("accessToken")
    return {"Authorization": f"Bearer {token}"}


async def start(tv, **body) -> dict:
    response = await tv.post("/auth/device/start", json=body or None)
    assert response.status_code == 200, response.text
    return response.json()


async def poll(tv, deviceCode: str) -> dict:
    """Poll once, clearing the poll slot first so tests do not wait for the interval."""
    client = await getCacheClient()
    await client.delete(links.pollCodeKey(links.hashDeviceCode(deviceCode)))
    response = await tv.post("/auth/device/poll", json={"deviceCode": deviceCode})
    assert response.status_code == 200, response.text
    return response.json()


async def addProfile(pool, userId, name, **columns):
    names = ["user_id", "name", *columns]
    values = [userId, name, *columns.values()]
    placeholders = ", ".join(f"${index + 1}" for index in range(len(values)))
    return await pool.fetchval(
        f"INSERT INTO viewer_profiles ({', '.join(names)}) VALUES ({placeholders}) RETURNING id", *values
    )


async def test_start_stores_only_the_hash_and_points_at_the_link_page(tv, pool):
    started = await start(tv)
    assert set(started["userCode"]) <= set(links.USER_CODE_ALPHABET)
    assert len(started["userCode"]) == links.USER_CODE_LENGTH
    assert started["deviceName"] == "Samsung TV"
    assert started["verificationUrl"] == f"{ORIGIN}/link"
    assert started["verificationUrlComplete"] == f"{ORIGIN}/link?code={started['userCode']}"
    assert started["qrCode"].startswith("data:image/png;base64,")
    assert started["expiresIn"] == 600 and started["interval"] == links.POLL_INTERVAL_SECONDS

    row = await pool.fetchrow("SELECT * FROM device_links WHERE user_code = $1", started["userCode"])
    assert row["code_hash"] == hashlib.sha256(started["deviceCode"].encode()).hexdigest()
    assert row["status"] == "pending" and row["user_id"] is None
    stored = " ".join(str(value) for value in dict(row).values())
    assert started["deviceCode"] not in stored

    assert (await poll(tv, started["deviceCode"]))["status"] == "pending"


async def test_approval_signs_the_tv_in_once_with_a_tv_session_and_the_chosen_profile(tv, phone, users, pool):
    owner = await users("link-owner")
    kidsId = await addProfile(pool, owner["id"], "Little one", is_kids=True, max_age=10)
    phoneTokens = await login(phone, "link-owner")
    started = await start(tv)

    typed = f"{started['userCode'][:4].lower()}-{started['userCode'][4:].lower()}"
    shown = await phone.get(f"/auth/device/{typed}", headers=bearer(phoneTokens))
    assert shown.status_code == 200, shown.text
    assert shown.json()["deviceName"] == "Samsung TV"
    assert shown.json()["approvalBlockedReason"] is None

    approved = await phone.post(
        f"/auth/device/{started['userCode']}/approve", json={"profileId": kidsId}, headers=bearer(phoneTokens)
    )
    assert approved.status_code == 200, approved.text
    assert approved.json() == {"status": "approved", "deviceName": "Samsung TV", "profileId": kidsId}

    # The approval shows in the devices list before the TV picks it up.
    listed = (await phone.get("/auth/sessions", headers=bearer(phoneTokens))).json()
    [tvSession] = [session for session in listed if session["kind"] == "tv"]
    assert tvSession["deviceName"] == "Samsung TV" and tvSession["current"] is False

    picked = await poll(tv, started["deviceCode"])
    assert picked["status"] == "approved"
    claims = jwt.get_unverified_claims(picked["accessToken"])
    assert claims["sid"] == tvSession["id"] and claims["user_id"] == owner["id"]
    assert jwt.get_unverified_claims(picked["refreshToken"])["sid"] == tvSession["id"]

    active = await tv.get("/profiles/active", headers=bearer(picked))
    assert active.status_code == 200, active.text
    assert active.json()["id"] == kidsId and active.json()["chosen"] is True

    row = await pool.fetchrow("SELECT * FROM user_sessions WHERE id = $1::uuid", tvSession["id"])
    assert row["kind"] == "tv" and row["profile_id"] == kidsId and row["user_id"] == owner["id"]
    assert row["user_agent"] == SAMSUNG_TV

    # Single use. The tokens come once and the code can not be approved again.
    assert (await poll(tv, started["deviceCode"]))["status"] == "expired"
    again = await phone.post(f"/auth/device/{started['userCode']}/approve", headers=bearer(phoneTokens))
    assert again.status_code == 409
    assert (await pool.fetchval("SELECT status FROM device_links WHERE user_code = $1", started["userCode"])) == "used"


async def test_approval_without_a_profile_leaves_the_choice_to_the_tv(tv, phone, users):
    await users("link-noprofile")
    phoneTokens = await login(phone, "link-noprofile")
    started = await start(tv, deviceName="Bedroom TV")
    assert started["deviceName"] == "Bedroom TV"
    approved = await phone.post(f"/auth/device/{started['userCode']}/approve", headers=bearer(phoneTokens))
    assert approved.status_code == 200 and approved.json()["profileId"] is None
    picked = await poll(tv, started["deviceCode"])
    active = (await tv.get("/profiles/active", headers=bearer(picked))).json()
    assert active["chosen"] is False
    listed = (await tv.get("/auth/sessions", headers=bearer(picked))).json()
    assert [s["deviceName"] for s in listed if s["current"]] == ["Bedroom TV"]


async def test_a_profile_with_a_pin_needs_the_pin(tv, phone, users, pool):
    owner = await users("link-pin")
    lockedId = await addProfile(pool, owner["id"], "Locked", pin_hash=await profiles.hashPin("4321"))
    phoneTokens = await login(phone, "link-pin")
    started = await start(tv)
    url = f"/auth/device/{started['userCode']}/approve"

    wrong = await phone.post(url, json={"profileId": lockedId, "pin": "1111"}, headers=bearer(phoneTokens))
    assert wrong.status_code == 403
    assert (await poll(tv, started["deviceCode"]))["status"] == "pending"

    right = await phone.post(url, json={"profileId": lockedId, "pin": "4321"}, headers=bearer(phoneTokens))
    assert right.status_code == 200, right.text


async def test_a_profile_of_another_account_is_refused(tv, phone, users):
    await users("link-mine")
    other = await users("link-theirs")
    phoneTokens = await login(phone, "link-mine")
    started = await start(tv)
    refused = await phone.post(
        f"/auth/device/{started['userCode']}/approve",
        json={"profileId": other["profileId"]},
        headers=bearer(phoneTokens),
    )
    assert refused.status_code == 404
    assert (await poll(tv, started["deviceCode"]))["status"] == "pending"


async def test_denial_stops_the_tv_and_closes_the_code(tv, phone, users):
    await users("link-deny")
    phoneTokens = await login(phone, "link-deny")
    started = await start(tv)
    denied = await phone.post(f"/auth/device/{started['userCode']}/deny", headers=bearer(phoneTokens))
    assert denied.status_code == 200 and denied.json()["status"] == "denied"
    assert (await poll(tv, started["deviceCode"]))["status"] == "denied"
    late = await phone.post(f"/auth/device/{started['userCode']}/approve", headers=bearer(phoneTokens))
    assert late.status_code == 409
    listed = (await phone.get("/auth/sessions", headers=bearer(phoneTokens))).json()
    assert [s for s in listed if s["kind"] == "tv"] == []


async def test_expired_codes_can_not_be_opened_or_picked_up(tv, phone, users, pool):
    await users("link-expired")
    phoneTokens = await login(phone, "link-expired")
    started = await start(tv)
    await pool.execute(
        "UPDATE device_links SET expires_at = NOW() - interval '1 second' WHERE user_code = $1", started["userCode"]
    )
    assert (await poll(tv, started["deviceCode"]))["status"] == "expired"
    shown = await phone.get(f"/auth/device/{started['userCode']}", headers=bearer(phoneTokens))
    assert shown.status_code == 404
    approved = await phone.post(f"/auth/device/{started['userCode']}/approve", headers=bearer(phoneTokens))
    assert approved.status_code == 404


async def test_an_approval_never_picked_up_is_signed_out_when_it_expires(tv, phone, users, pool):
    await users("link-stale")
    phoneTokens = await login(phone, "link-stale")
    started = await start(tv)
    approved = await phone.post(f"/auth/device/{started['userCode']}/approve", headers=bearer(phoneTokens))
    assert approved.status_code == 200
    await pool.execute(
        "UPDATE device_links SET expires_at = NOW() - interval '1 second' WHERE user_code = $1", started["userCode"]
    )
    # The next start prunes expired links and revokes the unused session.
    await start(tv)
    listed = (await phone.get("/auth/sessions", headers=bearer(phoneTokens))).json()
    assert [s for s in listed if s["kind"] == "tv"] == []
    assert await pool.fetchval("SELECT count(*) FROM device_links WHERE user_code = $1", started["userCode"]) == 0


async def test_wrong_codes_are_rate_limited_per_account_and_address(tv, phone, users):
    await users("link-guess")
    phoneTokens = await login(phone, "link-guess")
    started = await start(tv)
    statuses = []
    for index in range(links.WRONG_CODE_LIMIT):
        wrong = "".join(links.USER_CODE_ALPHABET[(index + offset) % 7] for offset in range(links.USER_CODE_LENGTH))
        statuses.append((await phone.get(f"/auth/device/{wrong}", headers=bearer(phoneTokens))).status_code)
    assert statuses[:-1] == [404] * (links.WRONG_CODE_LIMIT - 1)
    assert statuses[-1] == 429
    # The lock covers the right code as well.
    locked = await phone.get(f"/auth/device/{started['userCode']}", headers=bearer(phoneTokens))
    assert locked.status_code == 429 and int(locked.headers["Retry-After"]) > 0


async def test_polling_faster_than_the_interval_answers_slow_down(tv):
    started = await start(tv)
    first = await poll(tv, started["deviceCode"])
    assert first["status"] == "pending"
    second = await tv.post("/auth/device/poll", json={"deviceCode": started["deviceCode"]})
    assert second.json() == {
        "status": "slow_down",
        "interval": links.POLL_INTERVAL_SECONDS,
        "accessToken": None,
        "refreshToken": None,
        "serverId": None,
        "localAddresses": None,
        "publicAddress": None,
        "rootCertificate": None,
        "rootCertificateSha256": None,
    }


async def test_starting_and_polling_are_limited_per_address(tv, monkeypatch):
    monkeypatch.setattr(links, "START_LIMIT", 2)
    monkeypatch.setattr(links, "POLL_ADDRESS_LIMIT", 2)
    started = await start(tv)
    await start(tv)
    third = await tv.post("/auth/device/start")
    assert third.status_code == 429 and int(third.headers["Retry-After"]) > 0

    await poll(tv, started["deviceCode"])
    await poll(tv, started["deviceCode"])
    client = await getCacheClient()
    await client.delete(links.pollCodeKey(links.hashDeviceCode(started["deviceCode"])))
    limited = await tv.post("/auth/device/poll", json={"deviceCode": started["deviceCode"]})
    assert limited.status_code == 429


async def test_an_unknown_device_code_reads_as_expired(tv):
    assert (await poll(tv, "not-a-real-device-code"))["status"] == "expired"


async def test_a_kids_profile_session_can_not_approve(tv, phone, users, pool):
    owner = await users("link-kids")
    kidsId = await addProfile(pool, owner["id"], "Kid", is_kids=True, max_age=8)
    phoneTokens = await login(phone, "link-kids")
    sessionId = jwt.get_unverified_claims(phoneTokens["access_token"])["sid"]
    await pool.execute("UPDATE user_sessions SET profile_id = $2 WHERE id = $1::uuid", sessionId, kidsId)
    started = await start(tv)

    shown = await phone.get(f"/auth/device/{started['userCode']}", headers=bearer(phoneTokens))
    assert shown.status_code == 200
    assert "kids profile" in shown.json()["approvalBlockedReason"]

    refused = await phone.post(
        f"/auth/device/{started['userCode']}/approve",
        json={"profileId": owner["profileId"]},
        headers=bearer(phoneTokens),
    )
    assert refused.status_code == 403
    assert (await poll(tv, started["deviceCode"]))["status"] == "pending"


async def test_a_token_without_a_session_can_not_approve(tv, phone, users):
    owner = await users("link-nosid")
    token = create_access_token(data={"sub": owner["username"], "user_id": owner["id"]})
    started = await start(tv)
    refused = await phone.post(
        f"/auth/device/{started['userCode']}/approve", headers={"Authorization": f"Bearer {token}"}
    )
    assert refused.status_code == 403


async def test_signing_out_the_tv_from_the_devices_list_ends_its_tokens(tv, phone, users):
    await users("link-revoke")
    phoneTokens = await login(phone, "link-revoke")
    started = await start(tv)
    await phone.post(f"/auth/device/{started['userCode']}/approve", headers=bearer(phoneTokens))
    picked = await poll(tv, started["deviceCode"])
    assert (await tv.get("/auth/me", headers=bearer(picked))).status_code == 200

    tvSessionId = jwt.get_unverified_claims(picked["accessToken"])["sid"]
    revoked = await phone.delete(f"/auth/sessions/{tvSessionId}", headers=bearer(phoneTokens))
    assert revoked.status_code == 204
    assert (await tv.get("/auth/me", headers=bearer(picked))).status_code == 401
    refreshed = await tv.post("/auth/refresh", json={"refresh_token": picked["refreshToken"]})
    assert refreshed.status_code == 401
    assert (await phone.get("/auth/me", headers=bearer(phoneTokens))).status_code == 200


async def test_signing_out_the_tv_before_it_picks_up_denies_it(tv, phone, users):
    await users("link-early")
    phoneTokens = await login(phone, "link-early")
    started = await start(tv)
    await phone.post(f"/auth/device/{started['userCode']}/approve", headers=bearer(phoneTokens))
    listed = (await phone.get("/auth/sessions", headers=bearer(phoneTokens))).json()
    [tvSession] = [s for s in listed if s["kind"] == "tv"]
    await phone.delete(f"/auth/sessions/{tvSession['id']}", headers=bearer(phoneTokens))
    assert (await poll(tv, started["deviceCode"]))["status"] == "denied"


# The root certificate check for a TV on the local network

SERVER_ROOT = lan_tls.RootCertificate(
    pem="-----BEGIN CERTIFICATE-----\nROOT\n-----END CERTIFICATE-----\n", sha256="c3" * 32
)


@pytest.fixture
def serverRoot(monkeypatch):
    """The server's own root certificate, as Caddy serves it to the backend."""

    async def current(now=None):
        return SERVER_ROOT

    monkeypatch.setattr(lan_tls, "rootCertificate", current)
    return SERVER_ROOT


async def test_a_matching_certificate_signs_in_and_hands_over_the_root(tv, phone, users, pool, serverRoot):
    await users("link-cert-match")
    phoneTokens = await login(phone, "link-cert-match")
    colons = ":".join(serverRoot.sha256[index : index + 2].upper() for index in range(0, 64, 2))
    started = await start(tv, tlsRootSha256=colons)
    stored = await pool.fetchval("SELECT tls_root_sha256 FROM device_links WHERE user_code = $1", started["userCode"])
    assert stored == serverRoot.sha256

    shown = (await phone.get(f"/auth/device/{started['userCode']}", headers=bearer(phoneTokens))).json()
    assert shown["approvalBlockedReason"] is None
    approved = await phone.post(f"/auth/device/{started['userCode']}/approve", headers=bearer(phoneTokens))
    assert approved.status_code == 200, approved.text

    picked = await poll(tv, started["deviceCode"])
    assert picked["status"] == "approved" and picked["accessToken"]
    assert picked["rootCertificate"] == serverRoot.pem
    assert picked["rootCertificateSha256"] == serverRoot.sha256
    assert picked["serverId"] and isinstance(picked["localAddresses"], list)
    assert "publicAddress" in picked


async def test_another_certificate_blocks_approval_and_pickup(tv, phone, users, serverRoot):
    """The TV reached something that answered with another root certificate, a sign of interception."""
    await users("link-cert-mismatch")
    phoneTokens = await login(phone, "link-cert-mismatch")
    started = await start(tv, tlsRootSha256="d4" * 32)

    shown = (await phone.get(f"/auth/device/{started['userCode']}", headers=bearer(phoneTokens))).json()
    assert shown["approvalBlockedReason"] == links.CERTIFICATE_REFUSAL
    refused = await phone.post(f"/auth/device/{started['userCode']}/approve", headers=bearer(phoneTokens))
    assert refused.status_code == 409 and refused.json()["detail"] == links.CERTIFICATE_REFUSAL

    answer = await poll(tv, started["deviceCode"])
    assert answer["status"] == links.STATUS_CERTIFICATE_MISMATCH and answer["accessToken"] is None


async def test_a_reported_certificate_is_refused_while_the_server_cannot_read_its_own(tv, phone, users, monkeypatch):
    async def missing(now=None):
        return None

    monkeypatch.setattr(lan_tls, "rootCertificate", missing)
    await users("link-cert-unknown")
    phoneTokens = await login(phone, "link-cert-unknown")
    started = await start(tv, tlsRootSha256="c3" * 32)
    refused = await phone.post(f"/auth/device/{started['userCode']}/approve", headers=bearer(phoneTokens))
    assert refused.status_code == 409
    assert (await poll(tv, started["deviceCode"]))["status"] == links.STATUS_CERTIFICATE_MISMATCH


async def test_a_link_started_over_the_public_address_needs_no_certificate(tv, phone, users, monkeypatch):
    async def missing(now=None):
        return None

    monkeypatch.setattr(lan_tls, "rootCertificate", missing)
    await users("link-cert-none")
    phoneTokens = await login(phone, "link-cert-none")
    started = await start(tv)
    approved = await phone.post(f"/auth/device/{started['userCode']}/approve", headers=bearer(phoneTokens))
    assert approved.status_code == 200, approved.text
    picked = await poll(tv, started["deviceCode"])
    assert picked["status"] == "approved" and picked["rootCertificate"] is None


async def test_a_malformed_fingerprint_is_refused(tv):
    response = await tv.post("/auth/device/start", json={"tlsRootSha256": "not hex"})
    assert response.status_code == 400
