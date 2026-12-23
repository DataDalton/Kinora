"""Permissions come from app.core.permissions, self-registered accounts can watch and request, the account
and 2FA rules come from the backend, and both 2FA code forms work at login and when disabling."""

from datetime import datetime, timezone

import pyotp
import pytest

from app.core.permissions import DEFAULT_GROUPS, PERMISSIONS, impliedPermissions, syncSystemGroups
from app.core.security import get_password_hash
from app.core.two_factor import BACKUP_CODE_LENGTH, TOTP_CODE_LENGTH

PASSWORD = "correct horse battery"


async def deleteUser(pool, username: str) -> None:
    await pool.execute("DELETE FROM user_totp WHERE user_id IN (SELECT id FROM users WHERE username = $1)", username)
    await pool.execute("DELETE FROM user_groups WHERE user_id IN (SELECT id FROM users WHERE username = $1)", username)
    await pool.execute("DELETE FROM users WHERE username = $1", username)


@pytest.fixture
async def clientAs(pool):
    """Factory for a client signed in as a stored user holding the given permissions."""
    import httpx

    from app.api.v1.endpoints.auth import get_current_user
    from app.main import app
    from app.schemas.user import UserWithPermissions

    clients = []

    async def make(username: str, permissions: list[str]):
        userId = await pool.fetchval(
            "INSERT INTO users (username, hashed_password, is_active) VALUES ($1, $2, true) "
            "ON CONFLICT (username) DO UPDATE SET is_active = true RETURNING id",
            username,
            get_password_hash(PASSWORD),
        )
        now = datetime.now(timezone.utc)
        user = UserWithPermissions(
            id=userId, username=username, is_active=True, permissions=permissions, created_at=now, updated_at=now
        )

        async def currentUser():
            return user

        app.dependency_overrides[get_current_user] = currentUser
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://kinora.test/api/v1")
        clients.append((client, username))
        return client

    yield make
    for client, username in clients:
        await client.aclose()
        await deleteUser(pool, username)
    app.dependency_overrides.pop(get_current_user, None)


async def test_the_permissions_table_is_gone_and_media_manager_holds_system_downloads(pool):
    assert await pool.fetchval("SELECT to_regclass('public.permissions')") is None
    granted = await pool.fetch(
        "SELECT pgp.permission_name FROM permission_group_permissions pgp "
        "JOIN permission_groups pg ON pg.id = pgp.group_id WHERE pg.name = 'media_manager'"
    )
    assert "system.downloads" in {row["permission_name"] for row in granted}


async def test_permission_list_is_the_code_definitions_with_their_implications(clientAs):
    client = await clientAs("perm-reader", [])
    response = await client.get("/permissions/")
    assert response.status_code == 200, response.text
    served = {item["name"]: item for item in response.json()}
    assert set(served) == set(PERMISSIONS)
    assert served["system.downloads"]["displayName"] == PERMISSIONS["system.downloads"]["displayName"]
    assert served["movies.manage"]["implies"] == impliedPermissions("movies.manage")
    assert "movies.request" not in served["movies.manage"]["implies"]


async def test_a_group_can_be_given_system_downloads_and_unknown_names_are_refused(clientAs, pool):
    client = await clientAs("perm-editor", ["system.groups"])
    # The group endpoints read the permission from the stored group membership.
    await pool.execute(
        "INSERT INTO user_groups (user_id, group_id) SELECT u.id, g.id FROM users u, permission_groups g "
        "WHERE u.username = 'perm-editor' AND g.name = 'administrator'"
    )
    created = await client.post(
        "/permissions/groups",
        json={
            "name": "download-watchers",
            "displayName": "Download Watchers",
            "permissionNames": ["system.downloads"],
        },
    )
    try:
        assert created.status_code == 201, created.text
        assert created.json()["permissions"] == ["system.downloads"]
        refused = await client.put(
            f"/permissions/groups/{created.json()['id']}", json={"permissionNames": ["movies.approve", "made.up"]}
        )
        assert refused.status_code == 400
        assert "made.up" in refused.json()["detail"]
    finally:
        await pool.execute("DELETE FROM permission_groups WHERE name = 'download-watchers'")


async def test_a_self_registered_account_can_watch_and_request_only(anonymousClient, pool):
    await pool.execute(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('existing-owner', NULL, true) "
        "ON CONFLICT (username) DO NOTHING"
    )
    try:
        registered = await anonymousClient.post("/auth/register", json={"username": "joiner", "password": PASSWORD})
        assert registered.status_code == 201, registered.text
        login = await anonymousClient.post("/auth/login", data={"username": "joiner", "password": PASSWORD})
        token = login.json()["access_token"]
        me = await anonymousClient.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200, me.text
        body = me.json()
        assert {"movies.play", "movies.request"} <= set(body["permissions"])
        assert "system.downloads" not in body["permissions"]
        assert body["canApproveRequests"] is False
        assert body["mediaPermissionPrefixes"]["movie"] == "movies"
    finally:
        await deleteUser(pool, "joiner")
        await deleteUser(pool, "existing-owner")


@pytest.mark.parametrize(
    "method, path",
    [
        ("GET", "/downloads/torrents"),
        ("GET", "/downloads/stats"),
        ("GET", "/downloads/sources"),
        ("GET", "/downloads/import"),
        ("GET", "/downloads/connection-safety"),
        ("GET", "/downloads/gluetun"),
        ("GET", "/system/status"),
        ("POST", "/root-folders/test"),
        ("POST", "/root-folders/1/test"),
        ("POST", "/root-folders/1/refresh-health"),
    ],
)
async def test_an_account_that_only_watches_cannot_reach_server_details(clientAs, method, path):
    requester = next(group for group in DEFAULT_GROUPS if group["name"] == "requester")
    client = await clientAs("only-watches", list(requester["permissions"]))
    body = {"root_path": "/etc", "download_path": "/etc"} if method == "POST" else None
    response = await client.request(method, path, json=body, follow_redirects=True)
    assert response.status_code == 403, response.text


async def test_registration_status_and_account_rules_are_public(anonymousClient, pool):
    status = await anonymousClient.get("/auth/registration-status")
    assert status.status_code == 200
    stored = await pool.fetchval("SELECT value FROM app_settings WHERE key = 'allow_user_registration'")
    accounts = await pool.fetchval("SELECT COUNT(*) FROM users")
    assert status.json() == {"enabled": stored == "true" or accounts == 0}
    rules = await anonymousClient.get("/auth/account-rules")
    assert rules.status_code == 200
    assert rules.json()["passwordMinLength"] > 0
    assert rules.json()["usernameMaxLength"] >= rules.json()["usernameMinLength"]


@pytest.fixture
async def totpUser(pool):
    """A user with TOTP enabled and one backup code, deleted after the test."""
    secret = pyotp.random_base32()
    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('totp-user', $1, true) RETURNING id",
        get_password_hash(PASSWORD),
    )
    backupCode = "AB12CD34"[:BACKUP_CODE_LENGTH]
    await pool.execute(
        "INSERT INTO user_totp (user_id, secret, enabled, backup_codes) VALUES ($1, $2, true, $3)",
        userId,
        secret,
        [backupCode],
    )
    yield {"id": userId, "secret": secret, "backupCode": backupCode}
    await deleteUser(pool, "totp-user")


async def storedBackupCodes(pool, userId: int) -> list:
    return await pool.fetchval("SELECT backup_codes FROM user_totp WHERE user_id = $1", userId)


async def test_login_accepts_a_backup_code_as_typed_and_spends_it(anonymousClient, totpUser, pool):
    login = await anonymousClient.post("/auth/login", data={"username": "totp-user", "password": PASSWORD})
    body = login.json()
    assert body["requires_2fa"] is True
    assert body["totp_code_length"] == TOTP_CODE_LENGTH
    assert body["backup_code_length"] == BACKUP_CODE_LENGTH

    typed = totpUser["backupCode"].lower()[:4] + "-" + totpUser["backupCode"].lower()[4:]
    verified = await anonymousClient.post(
        "/auth/verify-2fa", json={"username": "totp-user", "login_token": body["login_token"], "code": typed}
    )
    assert verified.status_code == 200, verified.text
    assert await storedBackupCodes(pool, totpUser["id"]) == []

    again = await anonymousClient.post("/auth/login", data={"username": "totp-user", "password": PASSWORD})
    reused = await anonymousClient.post(
        "/auth/verify-2fa", json={"username": "totp-user", "login_token": again.json()["login_token"], "code": typed}
    )
    assert reused.status_code == 401


async def test_login_accepts_the_authenticator_code(anonymousClient, totpUser):
    login = await anonymousClient.post("/auth/login", data={"username": "totp-user", "password": PASSWORD})
    code = pyotp.TOTP(totpUser["secret"]).now()
    verified = await anonymousClient.post(
        "/auth/verify-2fa", json={"username": "totp-user", "login_token": login.json()["login_token"], "code": code}
    )
    assert verified.status_code == 200, verified.text


async def test_disabling_totp_accepts_a_backup_code(clientAs, totpUser, pool):
    from app.api.v1.endpoints.auth import get_current_user
    from app.main import app

    client = await clientAs("totp-disabler", [])
    current = await app.dependency_overrides[get_current_user]()
    app.dependency_overrides[get_current_user] = lambda: current.model_copy(
        update={"id": totpUser["id"], "username": "totp-user"}
    )
    status = await client.get("/2fa/status")
    assert status.json()["backup_code_length"] == BACKUP_CODE_LENGTH
    wrong = await client.post("/2fa/totp/disable", json={"code": "00000000"})
    assert wrong.status_code == 400
    disabled = await client.post("/2fa/totp/disable", json={"code": totpUser["backupCode"].lower()})
    assert disabled.status_code == 200, disabled.text
    assert await pool.fetchval("SELECT count(*) FROM user_totp WHERE user_id = $1", totpUser["id"]) == 0


async def test_sync_writes_group_attributes_from_the_code_and_keeps_permissions(pool):
    mediaManager = next(group for group in DEFAULT_GROUPS if group["name"] == "media_manager")
    groupId = await pool.fetchval("SELECT id FROM permission_groups WHERE name = 'media_manager'")
    await pool.execute("UPDATE permission_groups SET color = '#000000', description = 'stale' WHERE id = $1", groupId)
    await pool.execute(
        "INSERT INTO permission_group_permissions (group_id, permission_name) VALUES ($1, 'system.logs')", groupId
    )
    try:
        async with pool.acquire() as conn:
            await syncSystemGroups(conn)
        row = await pool.fetchrow(
            "SELECT display_name, description, color, priority FROM permission_groups WHERE id = $1", groupId
        )
        assert dict(row) == {
            "display_name": mediaManager["displayName"],
            "description": mediaManager["description"],
            "color": mediaManager["color"],
            "priority": mediaManager["priority"],
        }
        kept = await pool.fetchval(
            "SELECT count(*) FROM permission_group_permissions WHERE group_id = $1 AND permission_name = 'system.logs'",
            groupId,
        )
        assert kept == 1
    finally:
        await pool.execute(
            "DELETE FROM permission_group_permissions WHERE group_id = $1 AND permission_name = 'system.logs'", groupId
        )


async def test_sync_creates_a_missing_system_group_with_its_default_permissions(pool):
    viewer = next(group for group in DEFAULT_GROUPS if group["name"] == "viewer")
    await pool.execute("DELETE FROM permission_groups WHERE name = 'viewer'")
    async with pool.acquire() as conn:
        await syncSystemGroups(conn)
    stored = await pool.fetch(
        "SELECT pgp.permission_name FROM permission_group_permissions pgp "
        "JOIN permission_groups pg ON pg.id = pgp.group_id WHERE pg.name = 'viewer' AND pg.is_system"
    )
    assert sorted(row["permission_name"] for row in stored) == sorted(viewer["permissions"])
