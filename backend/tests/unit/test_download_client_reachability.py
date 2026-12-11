"""Retries of the shared HTTP client, and the qBittorrent and gluetun clients failing fast while unreachable."""

import pytest

from app.core import http_client
from app.services import gluetun
from app.services.download_clients import qbittorrent


class Response:
    def __init__(self, status: int, text: str = "", cookies=None):
        self.status_code = status
        self.text = text
        self.cookies = cookies or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return [{"hash": "a"}]


@pytest.fixture(autouse=True)
def noBackoff(monkeypatch):
    async def sleep(_seconds):
        return None

    monkeypatch.setattr(http_client.asyncio, "sleep", sleep)


def flaky(outcomes):
    """A request function that returns or raises each outcome in turn, counting its calls."""
    calls = []

    async def send(*args, **kwargs):
        calls.append(args)
        outcome = outcomes[min(len(calls), len(outcomes)) - 1]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    return send, calls


async def test_a_connection_error_is_tried_again_until_the_attempts_run_out():
    send, calls = flaky([ConnectionError("refused")])
    with pytest.raises(ConnectionError):
        await http_client.retryWithBackoff(send)()
    assert len(calls) == http_client.RETRY_MAX_ATTEMPTS


async def test_a_curl_error_naming_a_timeout_is_tried_again_and_other_errors_are_not():
    send, calls = flaky([RuntimeError("Operation timed out (timeout)"), Response(200)])
    assert (await http_client.retryWithBackoff(send)()).status_code == 200
    assert len(calls) == 2
    send, calls = flaky([ValueError("bad json")])
    with pytest.raises(ValueError):
        await http_client.retryWithBackoff(send)()
    assert len(calls) == 1


async def test_a_retryable_status_is_tried_again_and_the_last_one_is_returned():
    send, calls = flaky([Response(503)])
    assert (await http_client.retryWithBackoff(send)()).status_code == 503
    assert len(calls) == http_client.RETRY_MAX_ATTEMPTS
    send, calls = flaky([Response(404)])
    assert (await http_client.retryWithBackoff(send)()).status_code == 404
    assert len(calls) == 1


def client(monkeypatch, outcomes):
    send, calls = flaky(outcomes)
    monkeypatch.setattr(qbittorrent, "http_get", send)
    monkeypatch.setattr(qbittorrent, "http_post", send)
    instance = qbittorrent.QBittorrentClient("qbittorrent", 8080, "admin", "secret")
    instance._cookie = "session"
    return instance, calls


async def test_calls_after_one_that_could_not_reach_qbittorrent_fail_without_trying(monkeypatch):
    instance, calls = client(monkeypatch, [ConnectionError("Could not resolve host")])
    with pytest.raises(ConnectionError):
        await instance.get_torrents()
    with pytest.raises(ConnectionError, match="could not be reached moments ago"):
        await instance.get_torrents()
    assert len(calls) == 1
    assert await instance.test_connection() is False
    assert len(calls) == 1


async def test_qbittorrent_is_tried_again_once_the_hold_has_passed(monkeypatch):
    instance, calls = client(monkeypatch, [ConnectionError("refused"), Response(200, "v5.1.0")])
    with pytest.raises(ConnectionError):
        await instance.get_torrents()
    now = http_client.monotonic()
    monkeypatch.setattr(http_client, "monotonic", lambda: now + http_client.UNREACHABLE_HOLD_SECONDS + 1)
    assert await instance.test_connection() is True
    assert len(calls) == 2


async def test_an_error_qbittorrent_answered_with_does_not_hold_later_calls(monkeypatch):
    instance, calls = client(monkeypatch, [Response(500), Response(200, "v5.1.0")])
    with pytest.raises(RuntimeError):
        await instance._request("GET", "torrents/info")
    assert await instance.test_connection() is True
    assert len(calls) == 2


async def test_an_unreachable_gluetun_is_asked_once_and_reads_as_not_running(monkeypatch):
    send, calls = flaky([ConnectionError("Could not resolve host: gluetun")])
    monkeypatch.setattr(gluetun, "http_get", send)
    monkeypatch.setattr(gluetun, "http_put", send)
    client = gluetun.GluetunClient("http://gluetun:8000")
    assert await client.get_vpn_status() is None
    assert await client.get_forwarded_ports() == []
    assert await client.get_public_ip() is None
    assert await client.set_forwarded_ports([51413]) is False
    assert len(calls) == 1
