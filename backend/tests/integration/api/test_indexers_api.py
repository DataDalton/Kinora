"""Covers the user-defined indexer endpoints, with forms, validation, masked credentials, profile list sync and the test run.

The Torznab server is a fake HTTP session put in place of the indexer's own session, so no request leaves
the process. A test that installs no fake shows the refusal the network guard produces.
"""

import pytest

from app.services.indexers.custom import registry
from app.services.indexers.custom.common import CustomIndexer

API_KEY = "secret-api-key-123"
MASK = "********"

CAPS_XML = """<?xml version="1.0"?>
<caps><server title="Fake Torznab"/>
<searching><search available="yes" supportedParams="q"/><movie-search available="yes" supportedParams="q,imdbid"/></searching>
<categories><category id="2000" name="Movies"/></categories></caps>"""

FEED_XML = """<?xml version="1.0"?>
<rss xmlns:torznab="http://torznab.com/schemas/2015/feed"><channel>
<item><title>Example.Movie.2021.1080p.WEB-DL.x264-GRP</title>
<link>magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567</link>
<torznab:attr name="seeders" value="42"/><torznab:attr name="peers" value="50"/><torznab:attr name="size" value="1500000000"/>
</item></channel></rss>"""


class FakeResponse:
    def __init__(self, text, status=200):
        self.text = text
        self.status_code = status
        self.headers = {}
        self.content = text.encode()


class FakeTorznabSession:
    """Answers t=caps with CAPS_XML and every search with FEED_XML, recording each request."""

    def __init__(self):
        self.requests = []

    async def request(self, method, url, params=None, **kwargs):
        self.requests.append((method, url, dict(params or {})))
        return FakeResponse(CAPS_XML if (params or {}).get("t") == "caps" else FEED_XML)


@pytest.fixture
def fakeTorznab(monkeypatch):
    session = FakeTorznabSession()

    async def httpSession(self):
        return session

    monkeypatch.setattr(CustomIndexer, "httpSession", httpSession)
    return session


@pytest.fixture
async def cleanIndexers(pool):
    """Delete every custom indexer, seed rule and profile a test created."""
    profileMark = await pool.fetchval("SELECT coalesce(max(id), 0) FROM media_profiles")
    yield
    await pool.execute("DELETE FROM custom_indexers WHERE name LIKE 'Test %'")
    await pool.execute("DELETE FROM indexer_seed_rules WHERE indexer LIKE 'Test %'")
    await pool.execute("DELETE FROM media_profiles WHERE id > $1", profileMark)
    await registry.notifyChanged()


def torznabBody(**fields):
    body = {
        "name": "Test Torznab",
        "kind": "torznab",
        "base_url": "https://torznab.invalid/api/",
        "credentials": {"apiKey": API_KEY},
        "media_types": ["movies"],
        "min_interval_seconds": 0,
    }
    body.update(fields)
    return body


async def createIndexer(apiClient, **fields):
    response = await apiClient.post("/indexers/", json=torznabBody(**fields))
    assert response.status_code == 201, response.text
    return response.json()


async def test_kinds_list_every_adapter_with_its_form_fields(apiClient):
    response = await apiClient.get("/indexers/kinds")
    assert response.status_code == 200
    kinds = {entry["kind"]: entry for entry in response.json()}
    assert set(kinds) == set(registry.ADAPTERS)
    torznab = kinds["torznab"]
    assert torznab["supports_rss"] is True
    assert [field["key"] for field in torznab["credentials"]] == ["apiKey"]


async def test_templates_are_listed(apiClient):
    response = await apiClient.get("/indexers/templates")
    assert response.status_code == 200
    assert response.json()


async def test_a_definition_that_is_not_json_is_reported_invalid(apiClient):
    response = await apiClient.post("/indexers/validate-definition", json={"definition": "{not json"})
    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is False
    assert body["errors"]


async def test_create_masks_the_credential_and_stores_it_encrypted(apiClient, pool, cleanIndexers):
    body = await createIndexer(apiClient)
    assert body["credentials"] == {"apiKey": MASK}
    assert body["base_url"] == "https://torznab.invalid/api"
    assert body["health"]["status"] == "untested"
    stored = await pool.fetchval("SELECT credentials FROM custom_indexers WHERE id = $1", body["id"])
    assert API_KEY not in str(stored)
    assert registry.decryptCredentials(stored) == {"apiKey": API_KEY}


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"name": "1337x"}, "built-in indexer"),
        ({"media_types": []}, "at least one media type"),
        ({"base_url": "ftp://torznab.invalid"}, "Base URL"),
        ({"credentials": {}}, "API key is required"),
        ({"trust_tier": "sometimes"}, "Trust tier"),
    ],
)
async def test_invalid_indexers_are_refused_with_every_problem(apiClient, pool, cleanIndexers, fields, message):
    response = await apiClient.post("/indexers/", json=torznabBody(**fields))
    assert response.status_code == 422
    assert any(message in error for error in response.json()["detail"]["errors"])
    assert await pool.fetchval("SELECT count(*) FROM custom_indexers") == 0


async def test_an_unknown_kind_is_refused(apiClient, cleanIndexers):
    response = await apiClient.post("/indexers/", json=torznabBody(kind="gopher"))
    assert response.status_code == 422


async def test_a_second_indexer_with_the_same_name_is_refused(apiClient, cleanIndexers):
    await createIndexer(apiClient)
    response = await apiClient.post("/indexers/", json=torznabBody(name="test torznab"))
    assert response.status_code == 422
    assert any("already named" in error for error in response.json()["detail"]["errors"])


async def test_update_keeps_a_masked_credential_and_clears_an_empty_one(apiClient, pool, cleanIndexers):
    created = await createIndexer(apiClient)
    kept = await apiClient.put(f"/indexers/{created['id']}", json=torznabBody(credentials={"apiKey": MASK}))
    assert kept.status_code == 200
    stored = await pool.fetchval("SELECT credentials FROM custom_indexers WHERE id = $1", created["id"])
    assert registry.decryptCredentials(stored) == {"apiKey": API_KEY}
    cleared = await apiClient.put(f"/indexers/{created['id']}", json=torznabBody(credentials={"apiKey": ""}))
    assert cleared.status_code == 422


async def test_seeding_minimum_is_written_to_the_seed_rules(apiClient, pool, cleanIndexers):
    await createIndexer(apiClient, min_ratio=1.5, min_seed_minutes=120)
    rule = await pool.fetchrow("SELECT * FROM indexer_seed_rules WHERE indexer = 'Test Torznab'")
    assert (rule["min_ratio"], rule["min_seed_minutes"], rule["enabled"]) == (1.5, 120, True)


async def test_profile_indexer_lists_follow_rename_new_scope_and_delete(apiClient, pool, cleanIndexers):
    profile = await apiClient.post(
        "/media-profiles/", json={"name": "Test indexer lists", "movie_indexers": ["YTS"], "show_indexers": ["1337x"]}
    )
    profileId = profile.json()["id"]
    created = await createIndexer(apiClient)

    async def lists():
        row = await pool.fetchrow("SELECT movie_indexers, show_indexers FROM media_profiles WHERE id = $1", profileId)
        return list(row["movie_indexers"]), list(row["show_indexers"])

    assert await lists() == (["YTS", "Test Torznab"], ["1337x"])
    renamed = await apiClient.put(
        f"/indexers/{created['id']}",
        json=torznabBody(name="Test Renamed", media_types=["movies", "shows"], credentials={"apiKey": MASK}),
    )
    assert renamed.status_code == 200
    assert await lists() == (["YTS", "Test Renamed"], ["1337x", "Test Renamed"])
    assert (await apiClient.delete(f"/indexers/{created['id']}")).status_code == 200
    assert await lists() == (["YTS"], ["1337x"])
    assert (await apiClient.get(f"/indexers/{created['id']}")).status_code == 404


async def test_toggles_switch_search_and_rss(apiClient, cleanIndexers):
    created = await createIndexer(apiClient)
    response = await apiClient.patch(f"/indexers/{created['id']}/toggles", json={"enable_rss": True})
    assert response.status_code == 200
    assert (response.json()["enable_search"], response.json()["enable_rss"]) == (True, True)
    response = await apiClient.patch(f"/indexers/{created['id']}/toggles", json={"enable_search": False})
    assert response.json()["enable_search"] is False
    assert response.json()["enable_rss"] is True


async def test_names_list_the_enabled_indexer_for_its_media_type(apiClient, cleanIndexers):
    await createIndexer(apiClient)
    names = (await apiClient.get("/indexers/names?media_type=movie")).json()
    assert "Test Torznab" in [entry["name"] for entry in names]
    shows = (await apiClient.get("/indexers/names?media_type=show")).json()
    assert "Test Torznab" not in [entry["name"] for entry in shows]


async def test_saved_indexer_test_runs_caps_and_a_search_and_records_the_outcome(
    apiClient, pool, cleanIndexers, fakeTorznab
):
    created = await createIndexer(apiClient)
    response = await apiClient.post(f"/indexers/{created['id']}/test", json={"query": "Example Movie"})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["ok"] is True
    assert result["steps"][0]["name"] == "Capabilities"
    assert "Fake Torznab" in result["steps"][0]["detail"]
    assert result["results"][0]["title"] == "Example.Movie.2021.1080p.WEB-DL.x264-GRP"
    assert result["results"][0]["seeders"] == 42
    assert result["results"][0]["has_download"] is True
    assert all(params.get("apikey") == API_KEY for _method, _url, params in fakeTorznab.requests)
    assert [params["t"] for _method, _url, params in fakeTorznab.requests] == ["caps", "search"]
    row = await pool.fetchrow(
        "SELECT last_test_ok, last_test_message FROM custom_indexers WHERE id = $1", created["id"]
    )
    assert (row["last_test_ok"], row["last_test_message"]) == (True, None)


async def test_unsaved_indexer_test_reports_a_connect_failure_without_the_key(apiClient, cleanIndexers):
    response = await apiClient.post("/indexers/test", json=torznabBody(name="Test Unsaved"))
    assert response.status_code == 200
    result = response.json()
    assert result["ok"] is False
    assert result["error"]["stage"] == "connect"
    assert API_KEY not in str(result)
