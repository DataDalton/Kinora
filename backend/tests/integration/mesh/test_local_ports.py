"""
A mesh port held by an outgoing connection. Connections of this process are shut down so the node
can listen, and connections of other programs are reported and left alone.
"""

import asyncio
import errno

import asyncpg
import pytest

from app.services.mesh import localports
from app.services.mesh.node import MeshNode
from tests.conftest import testDatabaseUrl
from tests.integration.mesh.nodeSupport import waitFor


async def listenOn(port: int):
    return await asyncio.start_server(lambda reader, writer: None, host="0.0.0.0", port=port, reuse_address=True)


def test_the_tables_list_connections_on_the_port_and_skip_listeners_and_time_wait(tmp_path):
    header = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
    ipv4 = tmp_path / "tcp"
    ipv4.write_text(
        header
        # A connection on port 0xB83E, which is 47166.
        + "   0: 0100007F:B83E 0100007F:1538 01 00000000:00000000 00:00000000 00000000  1000        0 5001\n"
        # A listener on the same port.
        + "   1: 00000000:B83E 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 5002\n"
        # A TIME_WAIT socket on the same port, which has no inode.
        + "   2: 0100007F:B83E 0100007F:1539 06 00000000:00000000 03:00000F8E 00000000     0        0 0\n"
        # A connection on another port.
        + "   3: 0100007F:B83F 0100007F:1538 01 00000000:00000000 00:00000000 00000000  1000        0 5003\n"
    )
    ipv6 = tmp_path / "tcp6"
    ipv6.write_text(
        header + "   0: 0000000000000000FFFF00000100007F:B83E 0000000000000000FFFF00000100007F:1538 01 "
        "00000000:00000000 00:00000000 00000000  1000        0 5004\n"
    )
    missing = str(tmp_path / "absent")
    assert localports.connectionInodes(47166, (str(ipv4), str(ipv6), missing)) == {5001, 5004}


async def test_a_pooled_connection_of_this_process_on_the_port_is_shut_down(pool):
    conn = await asyncpg.connect(testDatabaseUrl())
    try:
        port = conn._transport.get_extra_info("sockname")[1]
        with pytest.raises(OSError) as refused:
            await listenOn(port)
        assert refused.value.errno == errno.EADDRINUSE

        holders = localports.releaseOwnConnections(port)
        assert holders.own == 1 and holders.other == 0
        assert await waitFor(lambda: asyncio.sleep(0, conn.is_closed()), 5), "the connection never closed"

        server = await listenOn(port)
        server.close()
        await server.wait_closed()
    finally:
        conn.terminate()


async def test_a_port_held_by_another_program_is_reported_and_left_alone(monkeypatch):
    monkeypatch.setattr(localports, "connectionInodes", lambda port: {9_999_999})
    shutDown = []
    monkeypatch.setattr(localports, "shutDownDescriptor", lambda descriptor: shutDown.append(descriptor) or True)
    holders = localports.releaseOwnConnections(30150)
    assert holders.own == 0 and holders.other == 1 and shutDown == []


@pytest.mark.parametrize(
    "holders, expected",
    [
        (localports.PortHolders(own=1), "was held by an outgoing connection of this instance"),
        (localports.PortHolders(other=2), "usually qBittorrent behind the VPN"),
        (localports.PortHolders(), None),
    ],
)
async def test_the_node_reports_who_holds_its_port(monkeypatch, holders, expected):
    monkeypatch.setattr(localports, "releaseOwnConnections", lambda port: holders)
    message = await MeshNode(listenPort=30150)._releasePort(30150)
    if expected is None:
        assert message is None
    else:
        assert expected in message and "30150" in message
