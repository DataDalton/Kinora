"""Deezer requests share one paced schedule, retry a quota answer with a growing pause, and list whole albums."""

import time

import pytest

from app.services.indexers.custom import pacing
from app.services.metadata import deezer


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self.data


@pytest.fixture
def offline(monkeypatch):
    """No cache and no network. Records each request and each pacing pause instead."""
    calls = {"requests": [], "sleeps": []}

    async def none(*args, **kwargs):
        return None

    async def sleep(seconds):
        calls["sleeps"].append(seconds)

    monkeypatch.setattr(deezer, "cacheGet", none)
    monkeypatch.setattr(deezer, "cacheSet", none)
    monkeypatch.setattr(deezer.metadata_cache, "getFresh", none)
    monkeypatch.setattr(deezer.metadata_cache, "getStale", none)
    monkeypatch.setattr(deezer.metadata_cache, "setCached", none)
    monkeypatch.setattr(pacing, "getCacheClient", none)
    monkeypatch.setattr(pacing.asyncio, "sleep", sleep)
    monkeypatch.setattr(pacing, "_localNext", {})
    return calls


def answering(monkeypatch, calls, answers):
    async def httpGet(url, params=None):
        calls["requests"].append((url, params))
        return FakeResponse(answers.pop(0))

    monkeypatch.setattr(deezer, "http_get", httpGet)


QUOTA = {"error": {"type": "Exception", "message": "Quota limit exceeded", "code": deezer.QUOTA_ERROR_CODE}}


async def test_a_quota_answer_is_retried_after_a_growing_pause(monkeypatch, offline):
    answering(monkeypatch, offline, [QUOTA, QUOTA, {"id": 7, "title": "Album"}])
    before = time.time()
    album = await deezer.DeezerService().get_album(7)
    assert album == {"id": 7, "title": "Album"}
    assert len(offline["requests"]) == 3
    # Each retry waited behind the pushed back schedule, the second pause longer than the first.
    pauses = [seconds for seconds in offline["sleeps"] if seconds >= deezer.QUOTA_BACKOFF_SECONDS / 2]
    assert len(pauses) == 2 and pauses[1] > pauses[0]
    assert pacing._localNext[deezer.PACE_KEY] >= before + deezer.QUOTA_BACKOFF_SECONDS


async def test_a_quota_answer_that_persists_raises(monkeypatch, offline):
    answering(monkeypatch, offline, [QUOTA] * (deezer.QUOTA_RETRIES + 1))
    with pytest.raises(ValueError, match="Quota"):
        await deezer.DeezerService().get_album(7)
    assert len(offline["requests"]) == deezer.QUOTA_RETRIES + 1


async def test_other_errors_are_not_retried(monkeypatch, offline):
    answering(monkeypatch, offline, [{"error": {"message": "no data", "code": 800}}])
    with pytest.raises(ValueError):
        await deezer.DeezerService().get_album(7)
    assert len(offline["requests"]) == 1


async def test_requests_are_spaced_through_one_schedule(monkeypatch, offline):
    answering(monkeypatch, offline, [{"id": 1}, {"id": 2}, {"id": 3}])
    service = deezer.DeezerService()
    for albumId in (1, 2, 3):
        await service.get_album(albumId)
    # The schedule reserves one slot per request, so it reaches past now by the spacing per request.
    assert pacing._localNext[deezer.PACE_KEY] - time.time() > deezer.REQUEST_SPACING_SECONDS
    assert offline["sleeps"] and all(seconds <= deezer.REQUEST_SPACING_SECONDS * 3 for seconds in offline["sleeps"])


async def test_album_tracks_follow_every_page(monkeypatch, offline):
    answering(
        monkeypatch,
        offline,
        [
            {"data": [{"id": 1}, {"id": 2}], "total": 3, "next": "https://api.deezer.com/album/9/tracks?index=2"},
            {"data": [{"id": 3}], "total": 3},
        ],
    )
    tracks = await deezer.DeezerService().get_album_tracks(9)
    assert [track["id"] for track in tracks] == [1, 2, 3]
    assert [params["index"] for _url, params in offline["requests"]] == [0, 2]
    assert offline["requests"][0][0].endswith("/album/9/tracks")
    assert offline["requests"][0][1]["limit"] == deezer.ALBUM_TRACK_PAGE_SIZE
