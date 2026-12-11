"""Forwarded ports, with why gluetun refused to open them, whether they are reachable from outside, and the state shown beside each."""

import asyncio
import socket

from app.services import gluetun

REFUSAL = "setting port forwarded at runtime is not supported with internally running port forwarding code"


class Response:
    def __init__(self, status: int, body=None, text: str = ""):
        self.status_code = status
        self._body = body
        self.text = text

    def json(self):
        if self._body is None:
            raise ValueError("no JSON body")
        return self._body


class FakeGluetun:
    """A gluetun in manual mode whose forwarded ports change only when it accepts them."""

    def __init__(self, accept: bool):
        self.accept = accept
        self.ports = []
        self.portsRefusal = None

    async def get_port_forwarding_mode(self):
        return "manual"

    async def get_forwarded_ports(self):
        return self.ports

    async def set_forwarded_ports(self, ports):
        if self.accept:
            self.ports = list(ports)
            return True
        self.portsRefusal = f'The VPN refused to open it and said "{REFUSAL}"'
        return False


def storeIn(monkeypatch) -> dict:
    """Keep the refusal in a dict for the test, in place of the cache."""
    stored = {}

    async def note(reason):
        stored["reason"] = reason

    monkeypatch.setattr(gluetun, "notePortsError", note)
    return stored


def test_the_refusal_reason_comes_from_gluetuns_own_words():
    assert (
        gluetun.refusalReason(Response(500, {"error": REFUSAL})) == f'The VPN refused to open it and said "{REFUSAL}"'
    )
    assert (
        gluetun.refusalReason(Response(500, text=f"{REFUSAL}\n")) == f'The VPN refused to open it and said "{REFUSAL}"'
    )
    assert gluetun.refusalReason(Response(502)) == "The VPN refused to open it with HTTP status 502"


async def test_a_refusal_is_kept_and_an_opening_clears_it(monkeypatch):
    stored = storeIn(monkeypatch)
    automation = {"vpn_forwarded_port": 43533, "mesh_forwarded_port": 5078}

    assert await gluetun.applyConfiguredPorts(FakeGluetun(accept=False), automation) is None
    assert REFUSAL in stored["reason"]

    assert await gluetun.applyConfiguredPorts(FakeGluetun(accept=True), automation) == [43533, 5078]
    assert stored["reason"] is None


async def test_each_port_state_and_its_reason(monkeypatch):
    refusal = {"value": None}
    reached = {}

    async def portsError():
        return refusal["value"]

    async def reachability(port):
        return reached.get(port)

    monkeypatch.setattr(gluetun, "portsError", portsError)
    monkeypatch.setattr(gluetun, "reachability", reachability)
    vpn = object()

    assert await gluetun.portStatus(None, [], vpn, "manual") == {"state": None, "error": None}
    assert (await gluetun.portStatus(5078, [], None, None))["state"] == gluetun.PORT_BLOCKED
    assert await gluetun.portStatus(5078, [], vpn, "manual") == {"state": gluetun.PORT_CHECKING, "error": None}
    refusal["value"] = "The VPN refused to open it"
    assert await gluetun.portStatus(5078, [], vpn, "manual") == {
        "state": gluetun.PORT_BLOCKED,
        "error": "The VPN refused to open it",
    }
    assert (await gluetun.portStatus(5078, [], vpn, "automatic"))["state"] == gluetun.PORT_NOT_FORWARDED

    assert (await gluetun.portStatus(5078, [5078], vpn, "manual"))["state"] == gluetun.PORT_CHECKING
    reached[5078] = True
    assert await gluetun.portStatus(5078, [5078], vpn, "manual") == {"state": gluetun.PORT_REACHABLE, "error": None}
    reached[12345] = False
    status = await gluetun.portStatus(12345, [12345], vpn, "manual")
    assert status["state"] == gluetun.PORT_NOT_FORWARDED
    assert "port 12345" in status["error"]


class PublicAddress:
    """A gluetun whose public address is this machine, so the test reaches a local listener."""

    async def get_public_ip(self):
        return {"public_ip": "127.0.0.1"}


async def test_a_port_is_reachable_only_while_something_answers_on_it(monkeypatch):
    stored = {}

    class Cache:
        async def set(self, key, value, ex=None):
            stored[key] = value

    async def cacheClient():
        return Cache()

    monkeypatch.setattr("app.core.cache.getCacheClient", cacheClient)

    async def closeAtOnce(reader, writer):
        writer.close()

    # A socket bound without listening holds a port that refuses every connection.
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    closedPort = closed.getsockname()[1]
    server = await asyncio.start_server(closeAtOnce, host="127.0.0.1", port=0)
    openPort = server.sockets[0].getsockname()[1]
    try:
        results = await gluetun.testReachability(PublicAddress(), [openPort, closedPort])
    finally:
        server.close()
        await server.wait_closed()
        closed.close()

    assert results == {openPort: True, closedPort: False}
    assert stored == {gluetun.reachKey(openPort): "1", gluetun.reachKey(closedPort): "0"}
