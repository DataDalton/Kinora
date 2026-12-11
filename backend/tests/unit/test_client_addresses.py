"""IPv4 and IPv6 client addresses are classified as local or remote, grouped for throttling and read from trusted proxies."""

import ipaddress

import pytest
from starlette.requests import Request

from app.core import client_addresses, forward_auth, login_limits
from app.services.playback import activity, quality

HOME_PREFIX = ipaddress.ip_network("2a02:810d:4b3f:a100::/64")


@pytest.fixture(autouse=True)
def hostPrefixes(monkeypatch):
    """The host's on-link prefixes as the announcer reports them, a delegated global IPv6 /64 and a LAN /24."""
    monkeypatch.setattr(
        client_addresses, "hostOnLinkNetworks", lambda: (HOME_PREFIX, ipaddress.ip_network("192.168.1.0/24"))
    )
    monkeypatch.setattr(login_limits, "defaultGateways", lambda: frozenset({"172.18.0.1", "fd4b:696e:6f72:1::1"}))


@pytest.mark.parametrize(
    "address",
    [
        "192.168.1.20",
        "10.0.0.5",
        "172.20.4.9",
        "127.0.0.1",
        "169.254.10.1",
        "::1",
        "fe80::1",
        "fe80::1%eth0",
        "fd12:3456:789a::5",
        "fc00::1",
        "::ffff:192.168.1.20",
        "[fd12:3456:789a::5]",
        "2a02:810d:4b3f:a100:1c2d:3e4f:5a6b:7c8d",
    ],
)
def test_local_network_addresses(address):
    assert client_addresses.isLocalNetworkAddress(address), address


@pytest.mark.parametrize(
    "address",
    [
        "8.8.8.8",
        "203.0.113.9",
        "2001:4860:4860::8888",
        "2a02:810d:4b3f:a101::1",
        "::ffff:8.8.8.8",
        "nonsense",
        None,
        "",
    ],
)
def test_remote_or_unknown_addresses_are_not_local(address):
    assert not client_addresses.isLocalNetworkAddress(address)


def test_without_host_prefixes_a_global_ipv6_address_is_remote():
    assert not client_addresses.isLocalNetworkAddress("2a02:810d:4b3f:a100::5", hostNetworks=())
    assert client_addresses.isLocalNetworkAddress("fd00::5", hostNetworks=())


def test_playback_quality_and_activity_agree():
    for address in ("192.168.1.20", "2a02:810d:4b3f:a100::7", "fd4b:696e:6f72:1::5", "172.18.0.7", "fe80::2"):
        assert quality.isLocalAddress(address), address
        assert activity.isRemoteAddress(address) is False, address
    for address in ("2001:db8:ffff::1", "8.8.8.8"):
        assert not quality.isLocalAddress(address), address
        assert activity.isRemoteAddress(address) is True, address
    assert quality.isLocalAddress(None) and activity.isRemoteAddress(None) is None


@pytest.mark.parametrize(
    "address",
    ["172.18.0.1", "fd4b:696e:6f72:1::1", "fd4b:696e:6f72:2::1", "fd4b:696e:6f72:1:0:0:0:1", "::ffff:172.18.0.1"],
)
def test_docker_gateways_never_count_as_local(address):
    """Docker's userland proxy hands every connection over from a gateway, wherever the client is."""
    assert client_addresses.isDockerGateway(address)
    assert not client_addresses.isLocalNetworkAddress(address)
    assert not quality.isLocalAddress(address)
    assert activity.isRemoteAddress(address) is None


def test_the_kinora_stream_gateway_is_known_without_a_route():
    """The stream network has no route out, so its gateway is only known from the compose subnet."""
    assert "fd4b:696e:6f72:2::1" in client_addresses.dockerGateways()
    assert not client_addresses.isDockerGateway("fd4b:696e:6f72:2::2")


def test_ipv6_throttling_groups_by_64():
    first = login_limits.addressPart("2001:db8:1:2:aaaa::1")
    second = login_limits.addressPart("2001:db8:1:2:bbbb:cccc:dddd:eeee")
    other = login_limits.addressPart("2001:db8:1:3::1")
    assert first == second == "2001:db8:1:2::/64"
    assert other != first
    assert login_limits.addressPart("203.0.113.5") == "203.0.113.5"
    assert login_limits.addressPart("::ffff:203.0.113.5") == "203.0.113.5"
    assert login_limits.addressPart(None) == "unknown"
    assert login_limits.usernameKey("Ann", "2001:db8:1:2::9")[0].endswith(":ann:2001:db8:1:2::/64")


def test_a_shared_ipv6_gateway_is_recognised_in_any_spelling():
    assert login_limits.isSharedAddress("fd4b:696e:6f72:1:0:0:0:1")
    assert not login_limits.isSharedAddress("fd4b:696e:6f72:1::2")


def requestFrom(peer: str, forwardedFor: str = "") -> Request:
    headers = [(b"x-forwarded-for", forwardedFor.encode())] if forwardedFor else []
    return Request({"type": "http", "method": "GET", "path": "/", "headers": headers, "client": (peer, 40000)})


TRUSTED = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"]


def test_forwarded_ipv6_client_from_an_ipv6_proxy():
    request = requestFrom("fd4b:696e:6f72:1::5", "2001:db8:42::7")
    assert forward_auth.get_client_ip(request, TRUSTED) == "2001:db8:42::7"


def test_a_mapped_ipv4_proxy_peer_is_trusted():
    request = requestFrom("::ffff:172.18.0.3", "198.51.100.4")
    assert forward_auth.get_client_ip(request, TRUSTED) == "198.51.100.4"


def test_forwarded_addresses_are_normalised():
    assert forward_auth.get_client_ip(requestFrom("172.18.0.3", "2001:DB8::0:1"), TRUSTED) == "2001:db8::1"
    assert forward_auth.get_client_ip(requestFrom("172.18.0.3", "::ffff:198.51.100.4"), TRUSTED) == "198.51.100.4"


def test_an_untrusted_ipv6_peer_is_the_client():
    request = requestFrom("2001:db8::9", "10.0.0.1")
    assert forward_auth.get_client_ip(request, TRUSTED) == "2001:db8::9"


def test_trusted_ranges_never_match_across_families():
    assert not client_addresses.addressInRanges("::1", ["127.0.0.0/8"])
    assert client_addresses.addressInRanges("::ffff:127.0.0.1", ["127.0.0.0/8"])
    assert client_addresses.addressInRanges("fd00::1", ["fd00::1"])
    assert not client_addresses.addressInRanges("fd00::1", ["not a range"])


def test_ipv6_default_gateway_is_read_from_the_route_table(tmp_path):
    table = tmp_path / "ipv6_route"
    table.write_text(
        "fd4b696e6f7200010000000000000000 40 00000000000000000000000000000000 00 "
        "00000000000000000000000000000000 00000100 00000001 00000000 00000001 eth0\n"
        "00000000000000000000000000000000 00 00000000000000000000000000000000 00 "
        "fd4b696e6f7200010000000000000001 00000400 00000002 00000000 00000003 eth0\n"
    )
    assert login_limits.ipv6DefaultGateways(str(table)) == {"fd4b:696e:6f72:1::1"}
    assert login_limits.ipv6DefaultGateways(str(tmp_path / "missing")) == set()
