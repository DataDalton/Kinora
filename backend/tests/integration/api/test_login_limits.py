"""
Failed sign-ins lock a username from one address, the address itself and the second factor of an
account from one address for a window.
"""

from contextlib import asynccontextmanager

import httpx
import pyotp
import pytest

from app.core import login_limits
from app.core.cache import getCacheClient
from app.core.two_factor import LOGIN_SESSION_MAX_ATTEMPTS
from tests.integration.api.test_auth_security import PASSWORD, users  # noqa: F401


async def clearCounters():
    client = await getCacheClient()
    keys = [key async for key in client.scan_iter(f"{login_limits.KEY_PREFIX}:*")]
    if keys:
        await client.delete(*keys)


@pytest.fixture(autouse=True)
async def cleanCounters():
    await clearCounters()
    yield
    await clearCounters()


# The address Caddy connects from on the compose network, inside the default trusted proxy ranges.
CADDY_PEER = "172.18.0.3"
# An address outside every default trusted proxy range.
PUBLIC_PEER = "203.0.113.7"


@asynccontextmanager
async def clientFrom(peer):
    """An httpx client whose connections reach the app from the given peer address."""
    from app.main import app

    transport = httpx.ASGITransport(app=app, client=(peer, 40000))
    async with httpx.AsyncClient(transport=transport, base_url="http://kinora.test/api/v1") as client:
        yield client


async def passwordLogin(client, username, password, forwardedFor=None):
    headers = {"X-Forwarded-For": forwardedFor} if forwardedFor else {}
    return await client.post("/auth/login", data={"username": username, "password": password}, headers=headers)


async def test_a_username_locks_after_too_many_wrong_passwords(anonymousClient, users):
    await users("limit-user")
    for _ in range(login_limits.USERNAME_FAILURE_LIMIT - 1):
        assert (await passwordLogin(anonymousClient, "limit-user", "wrong")).status_code == 401
    locked = await passwordLogin(anonymousClient, "limit-user", "wrong")
    assert locked.status_code == 429
    assert "Too many failed sign-in attempts" in locked.json()["detail"]
    assert (await passwordLogin(anonymousClient, "limit-user", PASSWORD)).status_code == 429


async def test_a_successful_sign_in_clears_the_username_failures(anonymousClient, users):
    await users("limit-clear")
    for _ in range(3):
        await passwordLogin(anonymousClient, "limit-clear", "wrong")
    assert (await passwordLogin(anonymousClient, "limit-clear", PASSWORD)).status_code == 200
    client = await getCacheClient()
    assert await client.get(login_limits.usernameKey("limit-clear", "127.0.0.1")[0]) is None


async def test_an_address_locks_across_usernames(anonymousClient, monkeypatch):
    monkeypatch.setattr(login_limits, "ADDRESS_FAILURE_LIMIT", 3)
    for index in range(3):
        response = await passwordLogin(anonymousClient, f"limit-nobody-{index}", "wrong")
    assert response.status_code == 429
    assert (await passwordLogin(anonymousClient, "limit-nobody-other", "wrong")).status_code == 429


async def test_second_factor_failures_carry_across_fresh_password_logins(anonymousClient, users, pool):
    userId = await users("limit-totp")
    secret = pyotp.random_base32()
    await pool.execute(
        "INSERT INTO user_totp (user_id, secret, enabled, backup_codes) VALUES ($1, $2, TRUE, $3)", userId, secret, []
    )
    statuses = []
    while len(statuses) < login_limits.SECOND_FACTOR_FAILURE_LIMIT:
        body = (await passwordLogin(anonymousClient, "limit-totp", PASSWORD)).json()
        for _ in range(LOGIN_SESSION_MAX_ATTEMPTS):
            response = await anonymousClient.post(
                "/auth/verify-2fa",
                json={"username": "limit-totp", "login_token": body["login_token"], "code": "000000"},
            )
            statuses.append(response.status_code)
    assert statuses[-1] == 429, "the failure count is kept across fresh password logins"
    assert (await passwordLogin(anonymousClient, "limit-totp", PASSWORD)).status_code == 429


async def test_users_behind_caddy_are_counted_by_their_forwarded_address(pool, monkeypatch):
    monkeypatch.setattr(login_limits, "ADDRESS_FAILURE_LIMIT", 3)
    async with clientFrom(CADDY_PEER) as client:
        for index in range(3):
            response = await passwordLogin(client, f"limit-caddy-{index}", "wrong", forwardedFor="198.51.100.10")
        assert response.status_code == 429
        other = await passwordLogin(client, "limit-caddy-other", "wrong", forwardedFor="198.51.100.20")
        assert other.status_code == 401, "a second client behind the same proxy keeps its own counter"


async def test_a_forged_forwarded_address_from_an_untrusted_peer_is_ignored(pool, monkeypatch):
    monkeypatch.setattr(login_limits, "ADDRESS_FAILURE_LIMIT", 3)
    async with clientFrom(PUBLIC_PEER) as client:
        for index in range(3):
            response = await passwordLogin(
                client, f"limit-forged-{index}", "wrong", forwardedFor=f"198.51.100.{index}"
            )
        assert response.status_code == 429, "rotating the header does not escape the peer address counter"
    cache = await getCacheClient()
    assert await cache.get(login_limits.addressKey(PUBLIC_PEER)[0]) is not None
    assert await cache.get(login_limits.addressKey("198.51.100.0")[0]) is None


async def test_a_locked_address_does_not_lock_the_account_elsewhere(users, pool):
    await users("limit-victim")
    async with clientFrom(CADDY_PEER) as client:
        for _ in range(login_limits.USERNAME_FAILURE_LIMIT):
            await passwordLogin(client, "limit-victim", "wrong", forwardedFor="198.51.100.66")
        locked = await passwordLogin(client, "limit-victim", PASSWORD, forwardedFor="198.51.100.66")
        assert locked.status_code == 429
        signedIn = await passwordLogin(client, "limit-victim", PASSWORD, forwardedFor="198.51.100.77")
        assert signedIn.status_code == 200, "the real user signs in from their own address"


async def test_second_factor_failures_from_one_address_do_not_lock_another(users, pool):
    userId = await users("limit-totp-split")
    secret = pyotp.random_base32()
    await pool.execute(
        "INSERT INTO user_totp (user_id, secret, enabled, backup_codes) VALUES ($1, $2, TRUE, $3)", userId, secret, []
    )
    attacker = "198.51.100.88"
    async with clientFrom(CADDY_PEER) as client:
        failures = 0
        while failures < login_limits.SECOND_FACTOR_FAILURE_LIMIT:
            body = (await passwordLogin(client, "limit-totp-split", PASSWORD, forwardedFor=attacker)).json()
            for _ in range(LOGIN_SESSION_MAX_ATTEMPTS):
                await client.post(
                    "/auth/verify-2fa",
                    json={"username": "limit-totp-split", "login_token": body["login_token"], "code": "000000"},
                    headers={"X-Forwarded-For": attacker},
                )
                failures += 1
        assert (await passwordLogin(client, "limit-totp-split", PASSWORD, forwardedFor=attacker)).status_code == 429

        realUser = {"X-Forwarded-For": "198.51.100.99"}
        body = (await passwordLogin(client, "limit-totp-split", PASSWORD, forwardedFor="198.51.100.99")).json()
        assert body["requires_2fa"] is True
        verified = await client.post(
            "/auth/verify-2fa",
            json={
                "username": "limit-totp-split",
                "login_token": body["login_token"],
                "code": pyotp.TOTP(secret).now(),
            },
            headers=realUser,
        )
        assert verified.status_code == 200


@pytest.fixture
def sharedLocalAddress(monkeypatch):
    """Treat the test client's address as the shared gateway every visitor arrives from."""
    monkeypatch.setattr(login_limits, "defaultGateways", lambda: frozenset({"127.0.0.1"}))


async def test_a_shared_address_is_never_locked_for_every_account(
    anonymousClient, users, sharedLocalAddress, monkeypatch
):
    monkeypatch.setattr(login_limits, "ADDRESS_FAILURE_LIMIT", 3)
    await users("limit-shared-family")
    for index in range(5):
        assert (await passwordLogin(anonymousClient, f"limit-shared-guess-{index}", "wrong")).status_code == 401
    signedIn = await passwordLogin(anonymousClient, "limit-shared-family", PASSWORD)
    assert signedIn.status_code == 200, "failures on other usernames do not lock this account"


async def test_an_account_still_locks_from_a_shared_address(anonymousClient, users, sharedLocalAddress):
    await users("limit-shared-target")
    await users("limit-shared-other")
    for _ in range(login_limits.USERNAME_FAILURE_LIMIT):
        await passwordLogin(anonymousClient, "limit-shared-target", "wrong")
    assert (await passwordLogin(anonymousClient, "limit-shared-target", PASSWORD)).status_code == 429
    assert (await passwordLogin(anonymousClient, "limit-shared-other", PASSWORD)).status_code == 200


async def test_many_failures_from_a_shared_address_space_out_sign_ins(
    anonymousClient, users, sharedLocalAddress, monkeypatch
):
    monkeypatch.setattr(login_limits, "SHARED_ADDRESS_THROTTLE_START", 3)
    await users("limit-shared-wait")
    for index in range(3):
        await passwordLogin(anonymousClient, f"limit-shared-spray-{index}", "wrong")

    first = await passwordLogin(anonymousClient, "limit-shared-spray-next", "wrong")
    assert first.status_code == 401, "the first sign-in after the wait takes the turn"
    waiting = await passwordLogin(anonymousClient, "limit-shared-wait", PASSWORD)
    assert waiting.status_code == 429
    assert "seconds" in waiting.json()["detail"] and int(waiting.headers["Retry-After"]) >= 1

    cache = await getCacheClient()
    await cache.delete(login_limits.sharedTurnKey("127.0.0.1"))
    assert (await passwordLogin(anonymousClient, "limit-shared-wait", PASSWORD)).status_code == 200


def test_the_wait_doubles_with_further_failures_up_to_the_cap():
    start, step = login_limits.SHARED_ADDRESS_THROTTLE_START, login_limits.SHARED_ADDRESS_WAIT_STEP
    assert login_limits.sharedAddressWaitSeconds(start - 1) == 0
    assert login_limits.sharedAddressWaitSeconds(start) == 1
    assert login_limits.sharedAddressWaitSeconds(start + step) == 2
    assert login_limits.sharedAddressWaitSeconds(start + 100 * step) == login_limits.SHARED_ADDRESS_MAX_WAIT_SECONDS


def test_the_default_gateway_is_read_from_the_route_table(tmp_path, monkeypatch):
    table = tmp_path / "route"
    table.write_text(
        "Iface\tDestination\tGateway\tFlags\n" "eth0\t00000000\t010013AC\t0003\n" "eth0\t000013AC\t00000000\t0001\n"
    )
    monkeypatch.setattr(login_limits, "ROUTE_TABLE_PATH", str(table))
    monkeypatch.setattr(login_limits, "IPV6_ROUTE_TABLE_PATH", str(tmp_path / "missing"))
    login_limits.defaultGateways.cache_clear()
    try:
        assert login_limits.defaultGateways() == frozenset({"172.19.0.1"})
        assert login_limits.isSharedAddress("172.19.0.1") and not login_limits.isSharedAddress("172.19.0.5")
    finally:
        login_limits.defaultGateways.cache_clear()
