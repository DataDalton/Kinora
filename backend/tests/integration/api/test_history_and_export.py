"""History routes that a catch-all route used to shadow, and the age filter on clearing."""

from tests.integration.apiSupport import systemAdminClient  # noqa: F401


async def test_used_indexers_route_is_reachable(systemAdminClient):
    response = await systemAdminClient.get("/history/indexers")
    assert response.status_code == 200, response.text
    assert isinstance(response.json(), list)


async def test_clearing_history_older_than_some_days_runs(systemAdminClient):
    response = await systemAdminClient.delete("/history/", params={"older_than_days": 3650})
    assert response.status_code == 204, response.text
