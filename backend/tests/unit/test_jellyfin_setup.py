"""Linking status for the bundled Jellyfin when it never answers, and restarting the linking window."""

import asyncio

import pytest

from app.services import jellyfin_setup


@pytest.fixture
def statusStore(monkeypatch):
    """Keeps the recorded linking status in a dict in place of Dragonfly."""
    store = {}

    def record(state, message):
        store["status"] = {"state": state, "message": message}

    monkeypatch.setattr(jellyfin_setup, "_recordStatus", record)
    monkeypatch.setattr(jellyfin_setup, "readStatus", lambda: store.get("status"))
    monkeypatch.setattr(jellyfin_setup, "isBundled", lambda: True)
    monkeypatch.setattr(jellyfin_setup, "RETRY_LIMIT", 3)
    monkeypatch.setattr(jellyfin_setup, "RETRY_SECONDS", 0)
    monkeypatch.setattr(jellyfin_setup, "_linkTask", None)
    return store


async def test_a_jellyfin_that_never_answers_is_reported_unreachable(statusStore, monkeypatch):
    attempts = []

    async def silent():
        attempts.append(1)
        jellyfin_setup._recordStatus("waiting", jellyfin_setup.WAITING_MESSAGE)
        return False

    monkeypatch.setattr(jellyfin_setup, "linkBundledJellyfin", silent)
    await jellyfin_setup.linkBundledJellyfinWhenReady()
    assert len(attempts) == jellyfin_setup.RETRY_LIMIT
    assert statusStore["status"] == {"state": "unreachable", "message": jellyfin_setup.UNREACHABLE_MESSAGE}


async def test_a_linking_error_keeps_its_message_when_retries_run_out(statusStore, monkeypatch):
    async def failing():
        jellyfin_setup._recordStatus("error", "Linking Jellyfin failed. HTTP 500")
        return False

    monkeypatch.setattr(jellyfin_setup, "linkBundledJellyfin", failing)
    await jellyfin_setup.linkBundledJellyfinWhenReady()
    assert statusStore["status"]["state"] == "error"


async def test_starting_again_records_waiting_and_does_not_stack_windows(statusStore, monkeypatch):
    release = asyncio.Event()
    starts = []

    async def window():
        starts.append(1)
        await release.wait()

    monkeypatch.setattr(jellyfin_setup, "linkBundledJellyfinWhenReady", window)
    statusStore["status"] = {"state": "unreachable", "message": jellyfin_setup.UNREACHABLE_MESSAGE}

    first = jellyfin_setup.startLinking()
    assert statusStore["status"]["state"] == "waiting"
    assert jellyfin_setup.startLinking() is first
    await asyncio.sleep(0)
    assert len(starts) == 1

    release.set()
    await first
    second = jellyfin_setup.startLinking()
    assert second is not first
    await second


async def test_starting_does_nothing_without_a_bundled_jellyfin(statusStore, monkeypatch):
    monkeypatch.setattr(jellyfin_setup, "isBundled", lambda: False)
    assert jellyfin_setup.startLinking() is None
    assert "status" not in statusStore
