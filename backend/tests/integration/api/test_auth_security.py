"""Forward auth trust, admin rights guards, the sign-in session of the second factor, security key sign-in,
token refresh, password change refusals, the email on /auth/me, OIDC providers and linking, and who may read
notifications."""

import base64
import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone

import httpx
import pyotp
import pytest

from app.core.permissions import expandPermissions
from app.core.security import create_access_token, create_refresh_token, get_password_hash
from app.core.two_factor import LOGIN_SESSION_MAX_ATTEMPTS, loginSessionKey

PASSWORD = "correct horse battery"
ORIGIN = "http://kinora.test"


async def deleteUser(pool, username: str) -> None:
    userId = await pool.fetchval("SELECT id FROM users WHERE username = $1", username)
    if userId is None:
        return
    for table in ("user_totp", "user_webauthn_credentials", "user_groups", "user_auth_providers"):
        await pool.execute(f"DELETE FROM {table} WHERE user_id = $1", userId)
    await pool.execute("DELETE FROM app_settings WHERE key = $1", loginSessionKey(userId))
    await pool.execute("DELETE FROM users WHERE id = $1", userId)


async def makeUser(pool, username: str, groupNames=(), active: bool = True) -> int:
    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ($1, $2, $3) RETURNING id",
        username,
        get_password_hash(PASSWORD),
        active,
    )
    for name in groupNames:
        await pool.execute(
            "INSERT INTO user_groups (user_id, group_id) SELECT $1, id FROM permission_groups WHERE name = $2",
            userId,
            name,
        )
    return userId


@pytest.fixture
async def users(pool):
    """Factory for stored users, each deleted after the test."""
    made = []

    async def make(username: str, groupNames=(), active: bool = True) -> int:
        made.append(username)
        return await makeUser(pool, username, groupNames, active)

    yield make
    for username in made:
        await deleteUser(pool, username)


@pytest.fixture
async def clientFor(pool):
    """Factory for a client signed in as a stored user with the given permissions."""
    from app.api.v1.endpoints.auth import get_current_user
    from app.main import app
    from app.schemas.user import UserWithPermissions

    clients = []

    async def make(userId: int, permissions):
        row = await pool.fetchrow("SELECT username FROM users WHERE id = $1", userId)
        now = datetime.now(timezone.utc)
        user = UserWithPermissions(
            id=userId,
            username=row["username"],
            is_active=True,
            permissions=sorted(expandPermissions(set(permissions))),
            created_at=now,
            updated_at=now,
        )
        app.dependency_overrides[get_current_user] = lambda: user
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f"{ORIGIN}/api/v1")
        clients.append(client)
        return client

    yield make
    for client in clients:
        await client.aclose()
    app.dependency_overrides.pop(get_current_user, None)


def clientFrom(peer: str) -> httpx.AsyncClient:
    """A signed-out client whose connection comes from peer."""
    from app.main import app

    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(peer, 50000)), base_url=f"{ORIGIN}/api/v1")


@pytest.fixture
async def forwardAuthRows(pool):
    """Removes the forward auth settings rows before and after the test."""
    keys = ["forward_auth_enabled", "forward_auth_trusted_proxies"]
    await pool.execute("DELETE FROM app_settings WHERE key = ANY($1::text[])", keys)
    yield
    await pool.execute("DELETE FROM app_settings WHERE key = ANY($1::text[])", keys)
    await deleteUser(pool, "proxy-alice")


# Forward auth


async def test_forward_auth_is_off_by_default_even_from_a_private_address(forwardAuthRows):
    async with clientFrom("172.18.0.5") as client:
        response = await client.post("/auth/forward-auth", headers={"Remote-User": "proxy-alice"})
    assert response.status_code == 401


async def test_forward_auth_settings_save_without_an_existing_row_and_read_back(apiClient, pool, forwardAuthRows):
    before = await apiClient.get("/settings/forward_auth_trusted_proxies")
    assert before.status_code == 200 and json.loads(before.json()["value"]) == []
    saved = await apiClient.put("/settings/forward_auth_trusted_proxies", json={"value": '["172.18.0.2"]'})
    assert saved.status_code == 200, saved.text
    enabled = await apiClient.put("/settings/forward_auth_enabled", json={"value": "true"})
    assert enabled.status_code == 200, enabled.text
    after = await apiClient.get("/settings/forward_auth_trusted_proxies")
    assert json.loads(after.json()["value"]) == ["172.18.0.2"]
    refused = await apiClient.put("/settings/forward_auth_trusted_proxies", json={"value": '["not an ip"]'})
    assert refused.status_code == 400


async def test_forward_auth_trusts_only_a_listed_peer(apiClient, forwardAuthRows):
    await apiClient.put("/settings/forward_auth_trusted_proxies", json={"value": '["172.18.0.2"]'})
    await apiClient.put("/settings/forward_auth_enabled", json={"value": "true"})
    async with clientFrom("172.18.0.5") as other:
        spoofed = await other.post(
            "/auth/forward-auth", headers={"Remote-User": "proxy-alice", "X-Forwarded-For": "172.18.0.2"}
        )
    assert spoofed.status_code == 401, "a forwarded-for header does not make an untrusted peer trusted"
    async with clientFrom("172.18.0.2") as proxy:
        accepted = await proxy.post("/auth/forward-auth", headers={"Remote-User": "proxy-alice"})
    assert accepted.status_code == 200, accepted.text
    await apiClient.put("/settings/forward_auth_enabled", json={"value": "false"})
    async with clientFrom("172.18.0.2") as proxy:
        switchedOff = await proxy.post("/auth/forward-auth", headers={"Remote-User": "proxy-alice"})
    assert switchedOff.status_code == 401


# Admin rights


async def groupId(pool, name: str) -> int:
    return await pool.fetchval("SELECT id FROM permission_groups WHERE name = $1", name)


async def test_a_user_manager_cannot_give_anyone_the_admin_group(users, clientFor, pool):
    managerId = await users("sec-manager")
    client = await clientFor(managerId, {"system.users"})
    adminGroup = await groupId(pool, "administrator")
    toSelf = await client.put(f"/users/{managerId}/groups", json={"groupIds": [adminGroup]})
    assert toSelf.status_code == 403
    viaUpdate = await client.put(f"/users/{managerId}", json={"groupIds": [adminGroup]})
    assert viaUpdate.status_code == 403
    created = await client.post(
        "/users/", json={"username": "sec-created", "password": PASSWORD, "groupIds": [adminGroup]}
    )
    assert created.status_code == 403
    assert await pool.fetchval("SELECT COUNT(*) FROM users WHERE username = 'sec-created'") == 0
    assert await pool.fetchval("SELECT COUNT(*) FROM user_groups WHERE user_id = $1", managerId) == 0


async def test_a_user_manager_cannot_reset_or_edit_an_administrator(users, clientFor, pool):
    managerId = await users("sec-manager2")
    adminId = await users("sec-admin", ["administrator"])
    client = await clientFor(managerId, {"system.users", "users.password.reset"})
    before = await pool.fetchval("SELECT hashed_password FROM users WHERE id = $1", adminId)
    reset = await client.put(f"/users/{adminId}/password", json={"password": "another long password"})
    assert reset.status_code == 403
    renamed = await client.put(f"/users/{adminId}", json={"username": "sec-renamed"})
    assert renamed.status_code == 403
    toggled = await client.put(f"/users/{adminId}/toggle-active")
    assert toggled.status_code == 403
    assert await pool.fetchval("SELECT hashed_password FROM users WHERE id = $1", adminId) == before


async def test_user_create_and_edit_store_the_groups_sent(users, apiClient, pool):
    viewerGroup = await groupId(pool, "viewer")
    created = await apiClient.post(
        "/users/", json={"username": "sec-grouped", "password": PASSWORD, "groupIds": [viewerGroup]}
    )
    try:
        assert created.status_code == 201, created.text
        assert [g["id"] for g in created.json()["groups"]] == [viewerGroup]
        mediaGroup = await groupId(pool, "media_manager")
        edited = await apiClient.put(f"/users/{created.json()['id']}", json={"groupIds": [mediaGroup]})
        assert edited.status_code == 200, edited.text
        assert [g["id"] for g in edited.json()["groups"]] == [mediaGroup]
    finally:
        await deleteUser(pool, "sec-grouped")


@pytest.fixture
async def groupEditorGroup(pool):
    """A custom group holding system.groups only, deleted after the test."""
    editors = await pool.fetchval(
        "INSERT INTO permission_groups (name, display_name, is_system, priority) "
        "VALUES ('sec-group-editors', 'Sec group editors', FALSE, 0) RETURNING id"
    )
    await pool.execute(
        "INSERT INTO permission_group_permissions (group_id, permission_name) VALUES ($1, 'system.groups')", editors
    )
    yield "sec-group-editors"
    await pool.execute("DELETE FROM user_groups WHERE group_id = $1", editors)
    await pool.execute("DELETE FROM permission_groups WHERE id = $1", editors)
    await pool.execute("DELETE FROM permission_groups WHERE name = 'sec-admins'")


async def test_a_group_manager_cannot_grant_or_remove_system_admin(users, clientFor, pool, groupEditorGroup):
    # The group routes read system.groups from the stored membership.
    managerId = await users("sec-groups", [groupEditorGroup])
    client = await clientFor(managerId, {"system.groups"})
    adminGroup = await groupId(pool, "administrator")
    stripped = await client.put(f"/permissions/groups/{adminGroup}", json={"permissionNames": ["movies.view"]})
    assert stripped.status_code == 403
    viewerGroup = await groupId(pool, "viewer")
    viewerBefore = await pool.fetch(
        "SELECT permission_name FROM permission_group_permissions WHERE group_id = $1", viewerGroup
    )
    granted = await client.put(
        f"/permissions/groups/{viewerGroup}",
        json={"permissionNames": [r["permission_name"] for r in viewerBefore] + ["system.admin"]},
    )
    assert granted.status_code == 403
    created = await client.post(
        "/permissions/groups", json={"name": "sec-admins", "displayName": "Sec", "permissionNames": ["system.admin"]}
    )
    assert created.status_code == 403
    assert await pool.fetchval(
        "SELECT EXISTS(SELECT 1 FROM permission_group_permissions WHERE group_id = $1 AND permission_name = 'system.admin')",
        adminGroup,
    )


@pytest.fixture
async def onlyAdmin(users, pool):
    """One active administrator, with every other active account switched off for the test."""
    adminId = await users("sec-only-admin", ["administrator"])
    others = await pool.fetch("UPDATE users SET is_active = FALSE WHERE is_active AND id <> $1 RETURNING id", adminId)
    yield adminId
    await pool.execute("UPDATE users SET is_active = TRUE WHERE id = ANY($1::int[])", [r["id"] for r in others])


async def test_the_last_administrator_keeps_admin_rights(onlyAdmin, users, clientFor, pool):
    client = await clientFor(onlyAdmin, {"system.admin"})
    adminGroup = await groupId(pool, "administrator")
    stripped = await client.put(f"/permissions/groups/{adminGroup}", json={"permissionNames": ["movies.view"]})
    assert stripped.status_code == 400
    otherAdmin = await users("sec-second-admin", ["administrator"], active=False)
    await pool.execute("UPDATE users SET is_active = TRUE WHERE id = $1", otherAdmin)
    viewerGroup = await groupId(pool, "viewer")
    demoted = await client.put(f"/users/{otherAdmin}/groups", json={"groupIds": [viewerGroup]})
    assert demoted.status_code == 200, "another administrator remains"
    selfDemoted = await client.put(f"/users/{onlyAdmin}/groups", json={"groupIds": [viewerGroup]})
    assert selfDemoted.status_code == 400
    assert await pool.fetchval(
        "SELECT EXISTS(SELECT 1 FROM permission_group_permissions WHERE group_id = $1 AND permission_name = 'system.admin')",
        adminGroup,
    )


async def test_set_user_groups_keeps_the_old_groups_when_an_insert_fails(users, pool):
    from app.core.permissions import setUserGroups

    userId = await users("sec-atomic", ["viewer"])
    async with pool.acquire() as conn:
        with pytest.raises(Exception):
            await setUserGroups(conn, userId, [await groupId(pool, "viewer"), 999999999])
    kept = await pool.fetch(
        "SELECT pg.name FROM user_groups ug JOIN permission_groups pg ON pg.id = ug.group_id WHERE ug.user_id = $1",
        userId,
    )
    assert [r["name"] for r in kept] == ["viewer"]


# The second sign-in step


@pytest.fixture
async def totpAccount(users, pool):
    userId = await users("sec-totp")
    secret = pyotp.random_base32()
    await pool.execute(
        "INSERT INTO user_totp (user_id, secret, enabled, backup_codes) VALUES ($1, $2, TRUE, $3)", userId, secret, []
    )
    return {"id": userId, "secret": secret}


async def passwordStep(client, username):
    response = await client.post("/auth/login", data={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["requires_2fa"] is True and body["login_token"]
    return body


async def test_the_second_step_needs_the_login_token(anonymousClient, totpAccount):
    body = await passwordStep(anonymousClient, "sec-totp")
    code = pyotp.TOTP(totpAccount["secret"]).now()
    withoutToken = await anonymousClient.post("/auth/verify-2fa", json={"username": "sec-totp", "code": code})
    assert withoutToken.status_code == 422
    wrongToken = await anonymousClient.post(
        "/auth/verify-2fa", json={"username": "sec-totp", "login_token": "guess", "code": code}
    )
    assert wrongToken.status_code == 401
    accepted = await anonymousClient.post(
        "/auth/verify-2fa", json={"username": "sec-totp", "login_token": body["login_token"], "code": code}
    )
    assert accepted.status_code == 200, accepted.text
    reused = await anonymousClient.post(
        "/auth/verify-2fa", json={"username": "sec-totp", "login_token": body["login_token"], "code": code}
    )
    assert reused.status_code == 401, "a finished sign-in session is gone"


async def test_the_second_step_expires(anonymousClient, totpAccount, pool):
    body = await passwordStep(anonymousClient, "sec-totp")
    key = loginSessionKey(totpAccount["id"])
    stored = json.loads(await pool.fetchval("SELECT value FROM app_settings WHERE key = $1", key))
    stored["expiresAt"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    await pool.execute("UPDATE app_settings SET value = $2 WHERE key = $1", key, json.dumps(stored))
    late = await anonymousClient.post(
        "/auth/verify-2fa",
        json={
            "username": "sec-totp",
            "login_token": body["login_token"],
            "code": pyotp.TOTP(totpAccount["secret"]).now(),
        },
    )
    assert late.status_code == 401 and "expired" in late.json()["detail"]


async def test_the_second_step_closes_after_too_many_wrong_codes(anonymousClient, totpAccount):
    body = await passwordStep(anonymousClient, "sec-totp")
    wrong = {"username": "sec-totp", "login_token": body["login_token"], "code": "000000"}
    for _ in range(LOGIN_SESSION_MAX_ATTEMPTS):
        response = await anonymousClient.post("/auth/verify-2fa", json=wrong)
        assert response.status_code == 401
    right = await anonymousClient.post(
        "/auth/verify-2fa",
        json={**wrong, "code": pyotp.TOTP(totpAccount["secret"]).now()},
    )
    assert right.status_code == 401, "the right code no longer works once the attempts are spent"


# Security key sign-in, answered by a software authenticator


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class SoftKey:
    """A P-256 security key that signs assertions the way an authenticator does."""

    def __init__(self):
        from cryptography.hazmat.primitives.asymmetric import ec

        self.privateKey = ec.generate_private_key(ec.SECP256R1())
        self.credentialId = secrets.token_bytes(16)

    def coseKey(self) -> bytes:
        import cbor2

        numbers = self.privateKey.public_key().public_numbers()
        return cbor2.dumps({1: 2, 3: -7, -1: 1, -2: numbers.x.to_bytes(32, "big"), -3: numbers.y.to_bytes(32, "big")})

    def assertion(self, challenge: str, rpId: str, origin: str, signCount: int = 1) -> dict:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec

        clientData = json.dumps({"type": "webauthn.get", "challenge": challenge, "origin": origin}).encode()
        authData = hashlib.sha256(rpId.encode()).digest() + bytes([0x01]) + signCount.to_bytes(4, "big")
        signature = self.privateKey.sign(authData + hashlib.sha256(clientData).digest(), ec.ECDSA(hashes.SHA256()))
        return {
            "id": b64url(self.credentialId),
            "rawId": b64url(self.credentialId),
            "response": {
                "clientDataJSON": b64url(clientData),
                "authenticatorData": b64url(authData),
                "signature": b64url(signature),
                "userHandle": None,
            },
            "type": "public-key",
        }


async def test_a_security_key_signs_in(anonymousClient, users, pool):
    userId = await users("sec-key")
    key = SoftKey()
    await pool.execute(
        "INSERT INTO user_webauthn_credentials (user_id, credential_id, public_key, name, sign_count) "
        "VALUES ($1, $2, $3, 'Test key', 0)",
        userId,
        key.credentialId.hex(),
        key.coseKey().hex(),
    )
    body = await passwordStep(anonymousClient, "sec-key")
    options = body["webauthn_options"]
    assert options["rpId"] == "kinora.test"
    assert [c["id"] for c in options["allowCredentials"]] == [b64url(key.credentialId)]

    forged = key.assertion(b64url(b"not the challenge"), options["rpId"], ORIGIN)
    refused = await anonymousClient.post(
        "/auth/verify-2fa", json={"username": "sec-key", "login_token": body["login_token"], "credential": forged}
    )
    assert refused.status_code == 401

    answer = key.assertion(options["challenge"], options["rpId"], ORIGIN)
    accepted = await anonymousClient.post(
        "/auth/verify-2fa", json={"username": "sec-key", "login_token": body["login_token"], "credential": answer}
    )
    assert accepted.status_code == 200, accepted.text
    assert await pool.fetchval("SELECT sign_count FROM user_webauthn_credentials WHERE user_id = $1", userId) == 1


# Tokens and the account


async def test_a_refresh_token_gives_a_new_pair(anonymousClient, users, pool):
    userId = await users("sec-refresh")
    claims = {"sub": "sec-refresh", "user_id": userId}
    refreshed = await anonymousClient.post("/auth/refresh", json={"refresh_token": create_refresh_token(claims)})
    assert refreshed.status_code == 200, refreshed.text
    me = await anonymousClient.get("/auth/me", headers={"Authorization": f"Bearer {refreshed.json()['access_token']}"})
    assert me.status_code == 200 and me.json()["username"] == "sec-refresh"
    accessAsRefresh = await anonymousClient.post("/auth/refresh", json={"refresh_token": create_access_token(claims)})
    assert accessAsRefresh.status_code == 401
    await pool.execute("UPDATE users SET is_active = FALSE WHERE id = $1", userId)
    disabled = await anonymousClient.post("/auth/refresh", json={"refresh_token": create_refresh_token(claims)})
    assert disabled.status_code == 401


async def test_a_wrong_current_password_is_a_bad_request(users, clientFor):
    userId = await users("sec-password")
    client = await clientFor(userId, {"users.password.self"})
    response = await client.post(
        "/auth/change-password", json={"currentPassword": "not it", "newPassword": "a new long password"}
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Current password is incorrect"


async def test_me_returns_the_email_a_provider_reported(users, clientFor, pool):
    userId = await users("sec-email")
    client = await clientFor(userId, set())
    assert (await client.get("/auth/me")).json()["email"] is None
    await pool.execute(
        "INSERT INTO user_auth_providers (user_id, provider_type, provider_name, provider_subject, provider_metadata) "
        "VALUES ($1, 'oidc', 'Test', 'sub-1', $2)",
        userId,
        {"email": "sec@example.test"},
    )
    assert (await client.get("/auth/me")).json()["email"] == "sec@example.test"


# OIDC


PROVIDER = {
    "name": "SecTest",
    "provider_url": "https://idp.example.test",
    "client_id": "kinora",
    "client_secret": "very-secret-value",
    "redirect_uri": f"{ORIGIN}/auth/oidc/callback",
    "scopes": "openid profile",
    "enabled": True,
}


@pytest.fixture
async def oidcProvider(pool, monkeypatch):
    """A stored provider whose discovery, code exchange and token check are answered in process."""
    from app.core.oidc import OIDCProvider, listProviderIds, saveProviderConfig

    async def discovery(self):
        return {"authorization_endpoint": "https://idp.example.test/authorize", "issuer": self.provider_url}

    async def exchange(self, code):
        assert self.client_secret == PROVIDER["client_secret"]
        return {"id_token": f"token-for-{code}"}

    async def verify(self, idToken):
        return {"sub": idToken.removeprefix("token-for-"), "preferred_username": "sec-oidc-user"}

    monkeypatch.setattr(OIDCProvider, "get_discovery_document", discovery)
    monkeypatch.setattr(OIDCProvider, "exchange_code_for_tokens", exchange)
    monkeypatch.setattr(OIDCProvider, "verify_id_token", verify)
    async with pool.acquire() as conn:
        providerId = max(await listProviderIds(conn), default=0) + 1
        await saveProviderConfig(conn, providerId, PROVIDER)
    yield providerId
    await pool.execute("DELETE FROM app_settings WHERE key = $1", f"oidc_provider_{providerId}_config")
    await pool.execute("DELETE FROM app_settings WHERE category = 'oidc_state'")
    await deleteUser(pool, "sec-oidc-user")


async def test_oidc_config_is_stored_encrypted_and_listed_for_admins_without_the_secret(apiClient, pool, oidcProvider):
    row = await pool.fetchrow(
        "SELECT value, is_encrypted FROM app_settings WHERE key = $1", f"oidc_provider_{oidcProvider}_config"
    )
    assert row["is_encrypted"] and PROVIDER["client_secret"] not in row["value"]
    listed = await apiClient.get("/auth/oidc/providers/admin")
    assert listed.status_code == 200
    mine = next(p for p in listed.json() if p["id"] == oidcProvider)
    assert mine["provider_url"] == PROVIDER["provider_url"] and mine["has_client_secret"] is True
    assert "client_secret" not in mine
    edited = await apiClient.put(
        f"/auth/oidc/providers/{oidcProvider}", json={**PROVIDER, "client_secret": "", "enabled": False}
    )
    assert edited.status_code == 200, edited.text
    from app.core.oidc import loadProviderConfig

    async with pool.acquire() as conn:
        stored = await loadProviderConfig(conn, oidcProvider)
    assert stored["client_secret"] == PROVIDER["client_secret"] and stored["enabled"] is False


async def test_oidc_sign_in_completes_from_code_and_state(anonymousClient, oidcProvider):
    started = await anonymousClient.get(f"/auth/oidc/authorize/{oidcProvider}")
    assert started.status_code == 200, started.text
    state = started.json()["state"]
    assert started.json()["authorization_url"].startswith("https://idp.example.test/authorize?")
    signedIn = await anonymousClient.post("/auth/oidc/callback", json={"code": "subject-1", "state": state})
    assert signedIn.status_code == 200, signedIn.text
    assert signedIn.json()["access_token"] and signedIn.json()["linked"] is False
    replayed = await anonymousClient.post("/auth/oidc/callback", json={"code": "subject-1", "state": state})
    assert replayed.status_code == 400, "a state is used once"


async def test_linking_needs_a_completed_callback_from_the_same_account(users, oidcProvider, pool):
    from app.main import app

    userId = await users("sec-linker")
    token = create_access_token({"sub": "sec-linker", "user_id": userId})
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f"{ORIGIN}/api/v1") as client:
        freeForm = await client.post(
            "/auth/me/link-provider",
            headers=headers,
            json={"provider_type": "oidc", "provider_name": "SecTest", "provider_subject": "someone-else"},
        )
        assert freeForm.status_code in (404, 405)
        started = await client.post(f"/auth/me/link-provider/{oidcProvider}", headers=headers)
        assert started.status_code == 200, started.text
        state = started.json()["state"]
        signedOut = await client.post("/auth/oidc/callback", json={"code": "linked-subject", "state": state})
        assert signedOut.status_code == 403
        started = await client.post(f"/auth/me/link-provider/{oidcProvider}", headers=headers)
        linked = await client.post(
            "/auth/oidc/callback", headers=headers, json={"code": "linked-subject", "state": started.json()["state"]}
        )
        assert linked.status_code == 200, linked.text
        assert linked.json()["linked"] is True and linked.json()["access_token"] is None
    stored = await pool.fetchrow(
        "SELECT user_id, provider_subject FROM user_auth_providers WHERE user_id = $1", userId
    )
    assert stored["provider_subject"] == "linked-subject"


# Notifications


async def test_notifications_need_the_downloads_permission(users, clientFor):
    userId = await users("sec-notif")
    viewer = await clientFor(userId, {"movies.view"})
    for method, path in [
        ("get", "/notifications"),
        ("get", "/notifications/unread-count"),
        ("post", "/notifications/read-all"),
        ("delete", "/notifications"),
        ("delete", "/notifications/1"),
    ]:
        assert (await getattr(viewer, method)(path)).status_code == 403, path
    allowed = await clientFor(userId, {"system.downloads"})
    assert (await allowed.get("/notifications/unread-count")).status_code == 200


async def test_deleting_and_clearing_notifications_need_admin(users, clientFor, pool):
    userId = await users("sec-notif-clear")
    notificationId = await pool.fetchval(
        "INSERT INTO notifications (type, title, url) VALUES ('system', 'Shared alert', '/') RETURNING id"
    )
    try:
        downloads = await clientFor(userId, {"system.downloads"})
        assert (await downloads.post(f"/notifications/{notificationId}/read")).status_code == 200
        assert (await downloads.post("/notifications/read-all")).status_code == 200
        assert (await downloads.delete(f"/notifications/{notificationId}")).status_code == 403
        assert (await downloads.delete("/notifications", params={"read_only": False})).status_code == 403
        assert await pool.fetchval("SELECT COUNT(*) FROM notifications WHERE id = $1", notificationId) == 1

        admin = await clientFor(userId, {"system.admin"})
        assert (await admin.delete(f"/notifications/{notificationId}")).status_code == 200
        assert await pool.fetchval("SELECT COUNT(*) FROM notifications WHERE id = $1", notificationId) == 0
    finally:
        await pool.execute("DELETE FROM notifications WHERE id = $1", notificationId)
