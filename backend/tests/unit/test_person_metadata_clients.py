"""The TMDB and AniList clients fetch a person with their filmography through the shared cache, and the person pages use them."""

import pytest

from app.services.discovery import people
from app.services.metadata import anilist, tmdb


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self.data


@pytest.fixture
def cacheStore(monkeypatch):
    """An in-memory stand-in for Dragonfly and the metadata_cache table, shared by both clients."""
    store = {"fast": {}, "persisted": {}}

    async def cacheGet(key):
        return store["fast"].get(key)

    async def cacheSet(key, value, expire=None):
        store["fast"][key] = value

    async def getFresh(key):
        return store["persisted"].get(key)

    async def getStale(key):
        return None

    async def setCached(key, source, value, ttl):
        store["persisted"][key] = value

    for module in (tmdb, anilist):
        monkeypatch.setattr(module, "cacheGet", cacheGet)
        monkeypatch.setattr(module, "cacheSet", cacheSet)
        monkeypatch.setattr(module.metadata_cache, "getFresh", getFresh)
        monkeypatch.setattr(module.metadata_cache, "getStale", getStale)
        monkeypatch.setattr(module.metadata_cache, "setCached", setCached)
    return store


async def test_tmdb_person_comes_with_combined_credits_and_is_cached(monkeypatch, cacheStore):
    requests = []

    async def httpGet(url, params=None):
        requests.append((url, dict(params)))
        return FakeResponse({"id": 31, "name": "Person", "combined_credits": {"cast": [], "crew": []}})

    monkeypatch.setattr(tmdb, "http_get", httpGet)
    service = tmdb.TMDBService()
    service.api_key = "test-key"
    first = await service.getPerson(31)
    second = await service.getPerson("31")
    assert first == second and first["name"] == "Person"
    assert len(requests) == 1
    url, params = requests[0]
    assert url.endswith("/person/31")
    assert params["append_to_response"] == "combined_credits"
    assert any(key.startswith("tmdb:person/31:") for key in cacheStore["persisted"])


async def test_anilist_staff_returns_the_staff_entry_and_is_cached(monkeypatch, cacheStore):
    posts = []

    async def httpPost(url, json=None, headers=None):
        posts.append(json)
        return FakeResponse({"data": {"Staff": {"id": 95, "name": {"full": "Voice Actor"}}}})

    monkeypatch.setattr(anilist, "http_post", httpPost)
    service = anilist.AnilistService()
    staff = await service.getStaff(95)
    again = await service.getStaff(95)
    assert staff == again == {"id": 95, "name": {"full": "Voice Actor"}}
    assert len(posts) == 1
    assert posts[0]["variables"] == {"id": 95}
    assert "characterMedia" in posts[0]["query"] and "staffMedia" in posts[0]["query"]


async def test_anilist_staff_unknown_to_the_source_is_empty(monkeypatch, cacheStore):
    async def httpPost(url, json=None, headers=None):
        return FakeResponse({"data": {"Staff": None}})

    monkeypatch.setattr(anilist, "http_post", httpPost)
    assert await anilist.AnilistService().getStaff(96) == {}


async def test_person_pages_call_the_public_client_methods(monkeypatch):
    calls = []

    async def getPerson(personId):
        calls.append(("tmdb", personId))
        return {"name": "From TMDB"}

    async def getStaff(staffId):
        calls.append(("anilist", staffId))
        return {"name": {"full": "From AniList"}}

    monkeypatch.setattr(tmdb.tmdb_service, "getPerson", getPerson)
    monkeypatch.setattr(anilist.anilist_service, "getStaff", getStaff)
    assert (await people.fetchTmdbPerson(4))["name"] == "From TMDB"
    assert (await people.fetchAnilistStaff(5))["name"]["full"] == "From AniList"
    assert calls == [("tmdb", 4), ("anilist", 5)]
