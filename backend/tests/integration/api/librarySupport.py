"""Clients with chosen permissions, root folders on disk, and library rows for the library API tests."""

import os
import shutil
import tempfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import pytest


@asynccontextmanager
async def clientWith(adminUser, permissions):
    """An httpx client signed in as the admin user's row holding only the given permissions."""
    import httpx

    from app.api.v1.endpoints.auth import get_current_user
    from app.core.permissions import expandPermissions
    from app.main import app
    from app.schemas.user import UserWithPermissions

    now = datetime.now(timezone.utc)
    user = UserWithPermissions(
        id=adminUser.id,
        username="limited",
        is_active=True,
        permissions=sorted(expandPermissions(set(permissions))),
        created_at=now,
        updated_at=now,
    )

    async def currentUser():
        return user

    app.dependency_overrides[get_current_user] = currentUser
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://kinora.test/api/v1") as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture
async def viewerClient(adminUser):
    """A client holding only the view permission of every library, like the Viewer group."""
    async with clientWith(adminUser, ["movies.view", "shows.view", "anime.view", "music.view"]) as client:
        yield client


@pytest.fixture
async def adminInGroup(pool, adminUser):
    """The admin user row placed in the administrator group, for routes that read permissions from the database."""
    groupId = await pool.fetchval("SELECT id FROM permission_groups WHERE name = 'administrator'")
    await pool.execute(
        "INSERT INTO user_groups (user_id, group_id) VALUES ($1, $2) ON CONFLICT DO NOTHING", adminUser.id, groupId
    )
    yield adminUser
    await pool.execute("DELETE FROM user_groups WHERE user_id = $1 AND group_id = $2", adminUser.id, groupId)


@pytest.fixture
async def rootFolders(pool):
    """
    One root folder per library, each with a library and a download directory in a temporary
    folder. Yields {scope: {"id", "root", "downloads"}} and removes the rows and directories after.
    """
    base = tempfile.mkdtemp(prefix="kinora-roots-")
    folders = {}
    for scope in ("movies", "shows", "anime", "music"):
        root = os.path.join(base, scope)
        downloads = os.path.join(base, f"{scope}-downloads")
        os.makedirs(root)
        os.makedirs(downloads)
        folderId = await pool.fetchval(
            "INSERT INTO root_folders (media_type, name, root_path, download_path) VALUES ($1, $2, $3, $4) RETURNING id",
            scope,
            f"Test {scope}",
            root,
            downloads,
        )
        folders[scope] = {"id": folderId, "root": root, "downloads": downloads}
    yield folders
    ids = [folder["id"] for folder in folders.values()]
    for table in ("movies", "shows", "anime", "artists", "albums", "media_requests"):
        await pool.execute(f"UPDATE {table} SET root_folder_id = NULL WHERE root_folder_id = ANY($1)", ids)
    await pool.execute("DELETE FROM root_folders WHERE id = ANY($1)", ids)
    shutil.rmtree(base, ignore_errors=True)


def writeFile(path: str, content: bytes = b"media") -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(content)
    return path


async def insertRow(pool, table: str, **values) -> int:
    columns = list(values)
    placeholders = ", ".join(f"${i + 1}" for i in range(len(columns)))
    return await pool.fetchval(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders}) RETURNING id", *values.values()
    )
