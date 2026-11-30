"""History routes that a catch-all route used to shadow, the age filter on clearing, and the database export."""

from tests.integration.apiSupport import systemAdminClient  # noqa: F401


async def test_used_indexers_route_is_reachable(systemAdminClient):
    response = await systemAdminClient.get("/history/indexers")
    assert response.status_code == 200, response.text
    assert isinstance(response.json(), list)


async def test_clearing_history_older_than_some_days_runs(systemAdminClient):
    response = await systemAdminClient.delete("/history/", params={"older_than_days": 3650})
    assert response.status_code == 204, response.text


async def test_the_database_export_is_a_complete_dump(systemAdminClient):
    response = await systemAdminClient.get("/admin/export/database")
    assert response.status_code == 200, response.text
    body = response.text
    assert "PostgreSQL database dump" in body
    assert "PostgreSQL database dump complete" in body
    assert response.headers["content-disposition"].startswith('attachment; filename="kinora-db-')


async def test_the_full_export_is_a_zip_with_the_dump(systemAdminClient):
    import io
    import zipfile

    response = await systemAdminClient.get("/admin/export/full")
    assert response.status_code == 200, response.text
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    assert set(archive.namelist()) == {"database.sql", "settings.json", "manifest.json"}
    assert b"PostgreSQL database dump complete" in archive.read("database.sql")
