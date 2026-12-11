"""The user directory: any signed-in user lists the active accounts that may share playlists, with
the id, username and display name only."""

import httpx
import pytest

from app.core.security import create_access_token, get_password_hash
from app.core.sessions import createSession

PREFIX = "wtud-"


@pytest.fixture
async def people(pool):
    """Groups with and without the music library, and accounts in them, removed after the test."""
    listen = await pool.fetchval(
        "INSERT INTO permission_groups (name, display_name, is_system, priority) "
        "VALUES ('wtud-listen', 'Wtud listen', false, 1) RETURNING id"
    )
    manage = await pool.fetchval(
        "INSERT INTO permission_groups (name, display_name, is_system, priority) "
        "VALUES ('wtud-manage', 'Wtud manage', false, 1) RETURNING id"
    )
    movies = await pool.fetchval(
        "INSERT INTO permission_groups (name, display_name, is_system, priority) "
        "VALUES ('wtud-movies', 'Wtud movies', false, 1) RETURNING id"
    )
    await pool.execute(
        "INSERT INTO permission_group_permissions (group_id, permission_name) VALUES "
        "($1, 'music.view'), ($2, 'music.manage'), ($3, 'movies.play')",
        listen,
        manage,
        movies,
    )
    made = {}

    async def make(name: str, groupId: int, active: bool = True) -> int:
        userId = await pool.fetchval(
            "INSERT INTO users (username, hashed_password, is_active) VALUES ($1, $2, $3) RETURNING id",
            PREFIX + name,
            get_password_hash("unused password"),
            active,
        )
        await pool.execute("INSERT INTO user_groups (user_id, group_id) VALUES ($1, $2)", userId, groupId)
        made[name] = userId
        return userId

    await make("bea", listen)
    await make("ada", manage)
    await make("cyd", movies)
    await make("dee", listen, active=False)
    yield made
    await pool.execute("DELETE FROM users WHERE username LIKE 'wtud-%'")
    await pool.execute("DELETE FROM permission_groups WHERE name LIKE 'wtud-%'")


@pytest.fixture
async def client(pool):
    from app.main import app

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://kinora.test/api/v1"
    ) as signedOut:
        yield signedOut


async def bearerFor(pool, userId: int, username: str) -> dict:
    async with pool.acquire() as conn:
        sessionId = await createSession(conn, userId, "Mozilla/5.0 Firefox/133.0", "127.0.0.1")
    token = create_access_token({"sub": username, "user_id": userId, "sid": sessionId})
    return {"Authorization": f"Bearer {token}"}


async def test_directory_lists_people_who_may_share_playlists(pool, people, client):
    # A user without the music library still reads the directory.
    headers = await bearerFor(pool, people["cyd"], PREFIX + "cyd")
    response = await client.get("/users/directory", headers=headers)
    assert response.status_code == 200, response.text
    ours = [user for user in response.json()["users"] if user["username"].startswith(PREFIX)]
    assert ours == [
        {"id": people["ada"], "username": PREFIX + "ada", "displayName": PREFIX + "ada"},
        {"id": people["bea"], "username": PREFIX + "bea", "displayName": PREFIX + "bea"},
    ]


async def test_directory_returns_only_public_fields(pool, people, client):
    headers = await bearerFor(pool, people["bea"], PREFIX + "bea")
    response = await client.get("/users/directory", headers=headers)
    assert response.status_code == 200
    for user in response.json()["users"]:
        assert set(user) == {"id", "username", "displayName"}


async def test_directory_needs_sign_in(people, client):
    response = await client.get("/users/directory")
    assert response.status_code == 401
