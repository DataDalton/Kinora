"""Invite links that register while registration is closed, and password reset links."""

import pytest

from app.core import account_links
from app.core.security import verify_password
from tests.integration.apiSupport import systemAdminClient  # noqa: F401

REGISTRATION_KEY = "allow_user_registration"


@pytest.fixture
async def closedRegistration(pool):
    previous = await pool.fetchval("SELECT value FROM app_settings WHERE key = $1", REGISTRATION_KEY)
    await pool.execute(
        "INSERT INTO app_settings (key, value, value_type, is_encrypted, category) VALUES ($1, 'false', 'boolean', FALSE, 'system') "
        "ON CONFLICT (key) DO UPDATE SET value = 'false'",
        REGISTRATION_KEY,
    )
    yield
    if previous is None:
        await pool.execute("DELETE FROM app_settings WHERE key = $1", REGISTRATION_KEY)
    else:
        await pool.execute("UPDATE app_settings SET value = $2 WHERE key = $1", REGISTRATION_KEY, previous)
    await pool.execute("DELETE FROM users WHERE username LIKE 'invited-%' OR username = 'reset-target'")
    await pool.execute("DELETE FROM account_links")


def tokenOf(path: str) -> str:
    return path.split("=", 1)[1]


async def test_an_invite_registers_once_while_registration_is_closed(
    systemAdminClient, apiClient, pool, closedRegistration
):
    closed = await apiClient.post("/auth/register", json={"username": "invited-none", "password": "password123"})
    assert closed.status_code == 403

    groupId = await pool.fetchval("SELECT id FROM permission_groups WHERE name = 'media_manager'")
    created = await systemAdminClient.post("/users/invites", json={"groupIds": [groupId], "hours": 24, "note": "Sam"})
    assert created.status_code == 201, created.text
    path = created.json()["path"]
    assert path.startswith(account_links.INVITE_PATH)
    token = tokenOf(path)
    stored = await pool.fetchval("SELECT token_hash FROM account_links WHERE id = $1", created.json()["id"])
    assert stored == account_links.tokenHash(token) and token not in stored

    listed = (await systemAdminClient.get("/users/invites")).json()
    assert [i["note"] for i in listed["invites"]] == ["Sam"] and listed["invites"][0]["group_names"] == [
        "media_manager"
    ]

    assert (await apiClient.get(f"/auth/invite/{token}")).status_code == 200
    body = {"username": "invited-one", "password": "password123", "invite": token}
    response = await apiClient.post("/auth/register", json=body)
    assert response.status_code == 201, response.text
    userId = response.json()["id"]
    groups = await pool.fetch("SELECT group_id FROM user_groups WHERE user_id = $1", userId)
    assert [g["group_id"] for g in groups] == [groupId]

    reused = await apiClient.post("/auth/register", json={**body, "username": "invited-two"})
    assert reused.status_code == 400
    assert (await apiClient.get(f"/auth/invite/{token}")).status_code == 404
    assert (await systemAdminClient.get("/users/invites")).json()["invites"] == []


async def test_an_invite_can_be_withdrawn_and_expires(systemAdminClient, apiClient, pool, closedRegistration):
    created = (await systemAdminClient.post("/users/invites", json={})).json()
    assert (await systemAdminClient.delete(f"/users/invites/{created['id']}")).status_code == 204
    body = {"username": "invited-late", "password": "password123", "invite": tokenOf(created["path"])}
    assert (await apiClient.post("/auth/register", json=body)).status_code == 400

    expired = (await systemAdminClient.post("/users/invites", json={})).json()
    await pool.execute(
        "UPDATE account_links SET expires_at = NOW() - INTERVAL '1 minute' WHERE id = $1", expired["id"]
    )
    body["invite"] = tokenOf(expired["path"])
    assert (await apiClient.post("/auth/register", json=body)).status_code == 400

    assert (await systemAdminClient.post("/users/invites", json={"hours": 5})).status_code == 400


async def test_a_reset_link_sets_the_password_once(systemAdminClient, apiClient, pool, closedRegistration):
    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('reset-target', NULL, true) RETURNING id"
    )
    first = (await systemAdminClient.post(f"/users/{userId}/reset-link")).json()
    second = (await systemAdminClient.post(f"/users/{userId}/reset-link")).json()
    assert (await apiClient.get(f"/auth/reset-password/{tokenOf(first['path'])}")).status_code == 404, "replaced"
    token = tokenOf(second["path"])
    assert (await apiClient.get(f"/auth/reset-password/{token}")).json()["username"] == "reset-target"

    short = await apiClient.post("/auth/reset-password", json={"token": token, "password": "short"})
    assert short.status_code == 422
    done = await apiClient.post("/auth/reset-password", json={"token": token, "password": "a-new-password"})
    assert done.status_code == 200, done.text
    hashed = await pool.fetchval("SELECT hashed_password FROM users WHERE id = $1", userId)
    assert verify_password("a-new-password", hashed)
    again = await apiClient.post("/auth/reset-password", json={"token": token, "password": "another-one"})
    assert again.status_code == 400
    assert (await systemAdminClient.post("/users/999999999/reset-link")).status_code == 404
