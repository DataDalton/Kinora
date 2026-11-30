"""Sign in with a real password and token, refusal without a user, and refusal without the permission."""

from datetime import datetime, timezone

import pytest

from app.core.security import get_password_hash

PASSWORD = "correct horse battery"


@pytest.fixture
async def signedUpUser(pool):
    """A user in the administrator group with a real password hash, deleted after the test."""
    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('auth-user', $1, true) RETURNING id",
        get_password_hash(PASSWORD),
    )
    groupId = await pool.fetchval("SELECT id FROM permission_groups WHERE name = 'administrator'")
    await pool.execute("INSERT INTO user_groups (user_id, group_id) VALUES ($1, $2)", userId, groupId)
    yield userId
    await pool.execute("DELETE FROM user_groups WHERE user_id = $1", userId)
    await pool.execute("DELETE FROM users WHERE id = $1", userId)


async def login(client, username, password):
    return await client.post("/auth/login", data={"username": username, "password": password})


async def test_login_returns_a_token_that_reads_the_user_and_permissions(anonymousClient, signedUpUser):
    response = await login(anonymousClient, "auth-user", PASSWORD)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["requires_2fa"] is False
    me = await anonymousClient.get("/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["username"] == "auth-user"
    assert "system.settings" in me.json()["permissions"]


async def test_a_wrong_password_and_an_unknown_user_are_refused_alike(anonymousClient, signedUpUser):
    wrong = await login(anonymousClient, "auth-user", "not the password")
    unknown = await login(anonymousClient, "nobody-here", PASSWORD)
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["detail"] == unknown.json()["detail"]


async def test_a_disabled_account_keeps_no_access_with_a_valid_token(anonymousClient, signedUpUser, pool):
    token = (await login(anonymousClient, "auth-user", PASSWORD)).json()["access_token"]
    await pool.execute("UPDATE users SET is_active = false WHERE id = $1", signedUpUser)
    from app.core.auth_cache import bumpAuthVersion

    await bumpAuthVersion()
    me = await anonymousClient.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 401


async def test_a_forged_token_is_refused(anonymousClient):
    response = await anonymousClient.get("/auth/me", headers={"Authorization": "Bearer not.a.token"})
    assert response.status_code == 401


@pytest.mark.parametrize(
    "method, path",
    [
        ("get", "/auth/me"),
        ("get", "/media-profiles/"),
        ("get", "/mesh"),
        ("get", "/indexers/"),
        ("get", "/downloads/torrents"),
        ("post", "/media-profiles/"),
        ("put", "/mesh/features"),
    ],
)
async def test_protected_endpoints_refuse_a_request_without_a_user(anonymousClient, method, path):
    response = await getattr(anonymousClient, method)(path, **({"json": {}} if method != "get" else {}))
    assert response.status_code == 401


@pytest.fixture
async def viewerClient(adminUser):
    """A client signed in as a user that holds no permissions."""
    import httpx

    from app.api.v1.endpoints.auth import get_current_user
    from app.main import app
    from app.schemas.user import UserWithPermissions

    now = datetime.now(timezone.utc)
    viewer = UserWithPermissions(
        id=adminUser.id, username="viewer", is_active=True, permissions=[], created_at=now, updated_at=now
    )

    async def currentUser():
        return viewer

    app.dependency_overrides[get_current_user] = currentUser
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://kinora.test/api/v1") as client:
        yield client
    app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("post", "/media-profiles/", {"name": "Not allowed"}),
        ("get", "/mesh", None),
        ("get", "/indexers/", None),
        ("post", "/downloads/torrents/" + "a" * 40 + "/pause", None),
    ],
)
async def test_endpoints_refuse_a_user_without_the_permission(viewerClient, pool, method, path, body):
    response = await getattr(viewerClient, method)(path, **({"json": body} if body is not None else {}))
    assert response.status_code == 403
    assert await pool.fetchval("SELECT count(*) FROM media_profiles WHERE name = 'Not allowed'") == 0


async def test_registration_after_the_first_user_joins_the_media_manager_group(anonymousClient, adminUser, pool):
    response = await anonymousClient.post("/auth/register", json={"username": "second-user", "password": PASSWORD})
    try:
        assert response.status_code == 201, response.text
        groups = await pool.fetch(
            "SELECT g.name FROM user_groups ug JOIN permission_groups g ON g.id = ug.group_id "
            "JOIN users u ON u.id = ug.user_id WHERE u.username = 'second-user'"
        )
        assert [row["name"] for row in groups] == ["media_manager"]
    finally:
        await pool.execute(
            "DELETE FROM user_groups WHERE user_id IN (SELECT id FROM users WHERE username = 'second-user')"
        )
        await pool.execute("DELETE FROM users WHERE username = 'second-user'")


async def test_registration_closes_when_the_setting_turns_it_off(anonymousClient, adminUser, pool):
    before = await pool.fetchrow("SELECT value FROM app_settings WHERE key = 'allow_user_registration'")
    await pool.execute(
        "INSERT INTO app_settings (key, value, value_type, category, is_encrypted) "
        "VALUES ('allow_user_registration', 'false', 'boolean', 'general', false) "
        "ON CONFLICT (key) DO UPDATE SET value = 'false'"
    )
    try:
        response = await anonymousClient.post(
            "/auth/register", json={"username": "blocked-user", "password": PASSWORD}
        )
        assert response.status_code == 403
        assert await pool.fetchval("SELECT count(*) FROM users WHERE username = 'blocked-user'") == 0
    finally:
        if before is None:
            await pool.execute("DELETE FROM app_settings WHERE key = 'allow_user_registration'")
        else:
            await pool.execute(
                "UPDATE app_settings SET value = $1 WHERE key = 'allow_user_registration'", before["value"]
            )
