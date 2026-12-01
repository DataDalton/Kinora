"""Who may read mesh hints and download holds, invite revocation answers, and indexer names with a slash."""

from datetime import datetime, timezone

import httpx
import pytest

from app.core.permissions import expandPermissions
from tests.integration.api.test_mesh_api import meshState  # noqa: F401, the autouse fixture applies here too
from tests.integration.mesh.conftest import selfIdentity  # noqa: F401, the fixture is used by name


@pytest.fixture
async def clientWith(adminUser):
    """Factory for a client signed in with the given permissions only."""
    from app.api.v1.endpoints.auth import get_current_user
    from app.main import app
    from app.schemas.user import UserWithPermissions

    clients = []

    async def make(permissions):
        now = datetime.now(timezone.utc)
        user = UserWithPermissions(
            id=adminUser.id,
            username="mesh-reader",
            is_active=True,
            permissions=sorted(expandPermissions(set(permissions))),
            created_at=now,
            updated_at=now,
        )
        app.dependency_overrides[get_current_user] = lambda: user
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://kinora.test/api/v1")
        clients.append(client)
        return client

    yield make
    for client in clients:
        await client.aclose()
    app.dependency_overrides.pop(get_current_user, None)


async def test_holds_need_the_downloads_permission(clientWith):
    viewer = await clientWith({"movies.view"})
    assert (await viewer.get("/mesh/holds")).status_code == 403
    downloads = await clientWith({"system.downloads"})
    assert (await downloads.get("/mesh/holds")).status_code == 200


async def test_hints_keep_only_libraries_the_user_can_view(clientWith, monkeypatch):
    from app.services.mesh import hints

    async def found(conn, mediaType=None, mediaId=None):
        return [{"media_type": "movie", "media_id": 1, "gain": 2}, {"media_type": "show", "media_id": 2, "gain": 1}]

    monkeypatch.setattr(hints, "computeHints", found)
    client = await clientWith({"movies.view"})
    listed = await client.get("/mesh/hints")
    assert listed.status_code == 200
    assert [h["media_type"] for h in listed.json()] == ["movie"]
    assert (await client.get("/mesh/hints?media_type=show&media_id=2")).status_code == 403
    assert (await client.get("/mesh/hints?media_type=movie&media_id=1")).status_code == 200
    nobody = await clientWith(set())
    assert (await nobody.get("/mesh/hints")).json() == []


async def test_revoking_an_invite_reports_what_changed(apiClient, pool, selfIdentity):
    assert (await apiClient.delete("/mesh/meshes/999999/invites/1")).status_code == 404
    await pool.execute("UPDATE mesh_settings SET public_key = $1 WHERE id = 1", selfIdentity.publicKey)
    meshId = (await apiClient.post("/mesh/meshes", json={"name": "Invites"})).json()["id"]
    inviteId = await pool.fetchval(
        "INSERT INTO mesh_invites (mesh_id, token_hash, expires_at) "
        "VALUES ($1, md5(random()::text), NOW() + INTERVAL '1 hour') RETURNING id",
        meshId,
    )
    first = await apiClient.delete(f"/mesh/meshes/{meshId}/invites/{inviteId}")
    assert first.status_code == 200
    again = await apiClient.delete(f"/mesh/meshes/{meshId}/invites/{inviteId}")
    assert again.status_code == 404, "an invite revoked already is not revoked again"
    unknown = await apiClient.delete(f"/mesh/meshes/{meshId}/invites/{inviteId + 1000}")
    assert unknown.status_code == 404


async def test_a_custom_indexer_name_with_a_slash_can_be_shared(apiClient, pool):
    name = "Site/Mirror"
    await pool.execute(
        "INSERT INTO custom_indexers (name, kind, base_url, is_private) VALUES ($1, 'torznab', 'https://mirror.invalid', false)",
        name,
    )
    try:
        response = await apiClient.put("/mesh/indexers/Site%2FMirror", json={"share": True})
        assert response.status_code == 200, response.text
        assert await pool.fetchval("SELECT share FROM indexer_sharing WHERE indexer = $1", name) is True
    finally:
        await pool.execute("DELETE FROM indexer_sharing WHERE indexer = $1", name)
        await pool.execute("DELETE FROM custom_indexers WHERE name = $1", name)
