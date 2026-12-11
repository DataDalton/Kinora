"""The LAN announcer reads the host's stable addresses and announces the identity, and the backend reads them back."""

import json
import sys
import time
import types

import pytest

from app.core import host_network
from app.services import server_identity
from app.services.lan import announcer

SERVER_ID = "0b6f3c1e-2a4d-4e5f-8a9b-1c2d3e4f5a6b"


@pytest.fixture
def sharedFolder(tmp_path, monkeypatch):
    monkeypatch.setenv("LAN_DISCOVERY_DIR", str(tmp_path))
    host_network._cache.update({"key": None, "info": None})
    yield tmp_path
    host_network._cache.update({"key": None, "info": None})


def ifInet6Line(hexAddress: str, prefix: int, flags: int, name: str) -> str:
    return f"{hexAddress} 02 {prefix:02x} 00 {flags:02x} {name}"


def test_if_inet6_keeps_stable_lan_addresses_only():
    text = "\n".join(
        [
            ifInet6Line("2a02810d4b3fa1000000000000000010", 64, 0x80, "eth0"),
            ifInet6Line("2a02810d4b3fa100aaaabbbbccccdddd", 64, announcer.IFA_F_TEMPORARY, "eth0"),
            ifInet6Line("fd12345678900000000000000000000a", 64, 0x00, "eth0"),
            ifInet6Line("fd12345678900000000000000000000b", 64, announcer.IFA_F_DEPRECATED, "eth0"),
            ifInet6Line("fd12345678900000000000000000000c", 64, announcer.IFA_F_TENTATIVE, "eth0"),
            ifInet6Line("fd4b696e6f7200010000000000000001", 64, 0x80, "br-1a2b3c"),
            ifInet6Line("00000000000000000000000000000001", 128, 0x80, "lo"),
            ifInet6Line("fd000000000000000000000000000001", 64, 0x80, "wg0"),
            "garbage line",
        ]
    )
    parsed = announcer.parseIfInet6(text)
    assert [(entry.address, entry.prefixLength, entry.interface) for entry in parsed] == [
        ("2a02:810d:4b3f:a100::10", 64, "eth0"),
        ("fd12:3456:7890::a", 64, "eth0"),
    ]


def test_virtual_machine_hosts_are_detected():
    assert announcer.runsOnVirtualMachineHost("6.18.58.1-microsoft-standard-WSL2")
    assert announcer.runsOnVirtualMachineHost("6.10.14-linuxkit")
    assert not announcer.runsOnVirtualMachineHost("6.12.0-1-amd64")
    assert not announcer.isSupported("auto", "6.10.14-linuxkit")
    assert announcer.isSupported("on", "6.10.14-linuxkit")
    assert not announcer.isSupported("off", "6.12.0-1-amd64")


def test_the_announcement_carries_the_txt_keys():
    addresses = [
        host_network.HostAddress("192.168.1.20", 24, "eth0"),
        host_network.HostAddress("fd12::20", 64, "eth0"),
    ]
    identity = {"serverId": SERVER_ID, "name": "Living Room", "version": "1.4.0", "path": "/", "rootSha256": "ab" * 32}
    built = announcer.buildAnnouncement(identity, "nas", 443, addresses)
    assert built.instance == "Living Room"
    assert dict(built.txt) == {
        "id": SERVER_ID,
        "name": "Living Room",
        "path": "/",
        "tls": "1",
        "version": "1.4.0",
        "rootsha256": "ab" * 32,
    }
    assert built.addresses == ("192.168.1.20", "fd12::20") and built.port == 443
    assert built.localName == "kinora"
    named = announcer.buildAnnouncement({**identity, "localName": "Den"}, "nas", 443, addresses)
    assert named.localName == "den"


def test_the_fingerprint_hint_is_left_out_until_it_is_known():
    addresses = [host_network.HostAddress("192.168.1.20", 24, "eth0")]
    built = announcer.buildAnnouncement({"serverId": SERVER_ID, "name": "nas"}, "nas", 443, addresses)
    assert "rootsha256" not in dict(built.txt) and dict(built.txt)["tls"] == "1"


def test_an_empty_name_falls_back_to_the_host_name_and_nothing_is_announced_without_an_id():
    addresses = [host_network.HostAddress("192.168.1.20", 24, "eth0")]
    built = announcer.buildAnnouncement({"serverId": SERVER_ID, "name": ""}, "nas.example.lan", 8080, addresses)
    assert built.instance == "nas" and dict(built.txt)["name"] == "nas"
    assert announcer.buildAnnouncement({"name": "x"}, "nas", 80, addresses) is None
    assert announcer.buildAnnouncement({"serverId": SERVER_ID}, "nas", 80, []) is None


def test_instance_names_fit_one_label():
    assert announcer.instanceName("a.b  c") == "a b c"
    long = announcer.instanceName("é" * 40)
    assert len(long.encode("utf-8")) <= announcer.INSTANCE_NAME_MAX_BYTES and long


def test_host_file_round_trip_gives_urls_and_prefixes(sharedFolder):
    addresses = [
        host_network.HostAddress("fd12::20", 64, "eth0"),
        host_network.HostAddress("192.168.1.20", 24, "eth0"),
        host_network.HostAddress("fe80::1", 64, "eth0"),
    ]
    content = announcer.hostFileContent("nas", 8080, True, addresses)
    (sharedFolder / host_network.HOST_FILE).write_text(json.dumps(content))
    assert host_network.localAddressUrls() == ["https://192.168.1.20:8080", "https://[fd12::20]:8080"]
    assert {str(network) for network in host_network.onLinkNetworks()} == {
        "fd12::/64",
        "192.168.1.0/24",
        "fe80::/64",
    }


def test_an_unsupported_or_stale_host_file_gives_no_addresses(sharedFolder):
    addresses = [host_network.HostAddress("192.168.65.3", 24, "eth0")]
    (sharedFolder / host_network.HOST_FILE).write_text(
        json.dumps(announcer.hostFileContent("docker-desktop", 80, False, addresses))
    )
    assert host_network.localAddressUrls() == [] and host_network.onLinkNetworks() == ()

    stale = announcer.hostFileContent("nas", 80, True, addresses)
    stale["updatedAt"] = time.time() - host_network.HOST_FILE_MAX_AGE_SECONDS - 60
    (sharedFolder / host_network.HOST_FILE).write_text(json.dumps(stale))
    assert host_network.readHostInfo() is None


def test_identity_file_is_written_atomically_and_read_back(sharedFolder):
    assert host_network.writeIdentityFile({"serverId": SERVER_ID, "name": "", "version": "1", "path": "/"})
    assert host_network.readIdentityFile()["serverId"] == SERVER_ID
    assert [path.name for path in sharedFolder.iterdir()] == [host_network.IDENTITY_FILE]


def test_identity_file_is_skipped_without_the_shared_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("LAN_DISCOVERY_DIR", str(tmp_path / "missing"))
    assert host_network.writeIdentityFile({"serverId": SERVER_ID}) is False


class FakeAsyncZeroconf:
    instances = []

    def __init__(self, interfaces=None, ip_version=None):
        self.interfaces = interfaces
        self.calls = []
        FakeAsyncZeroconf.instances.append(self)

    async def async_register_service(self, info, allow_name_change=False):
        self.calls.append(("register", info))

    async def async_update_service(self, info):
        self.calls.append(("update", info))

    async def async_unregister_service(self, info):
        self.calls.append(("unregister", info))

    async def async_close(self):
        self.calls.append(("close", None))


class FakeServiceInfo:
    def __init__(self, type_, name, port, properties, server, parsed_addresses):
        self.type, self.name, self.port = type_, name, port
        self.properties, self.server, self.addresses = properties, server, parsed_addresses


@pytest.fixture
def fakeZeroconf(monkeypatch):
    FakeAsyncZeroconf.instances = []
    module = types.ModuleType("zeroconf")
    module.ServiceInfo = FakeServiceInfo
    module.IPVersion = types.SimpleNamespace(All="all")
    asyncioModule = types.ModuleType("zeroconf.asyncio")
    asyncioModule.AsyncZeroconf = FakeAsyncZeroconf
    monkeypatch.setitem(sys.modules, "zeroconf", module)
    monkeypatch.setitem(sys.modules, "zeroconf.asyncio", asyncioModule)
    return FakeAsyncZeroconf


async def test_the_announcer_registers_updates_renames_and_withdraws(fakeZeroconf):
    addresses = [host_network.HostAddress("192.168.1.20", 24, "eth0")]
    first = announcer.buildAnnouncement({"serverId": SERVER_ID, "name": "Den", "version": "1"}, "nas", 80, addresses)
    service = announcer.Announcer()

    await service.apply(first, ["192.168.1.20"])
    zc = fakeZeroconf.instances[0]
    action, info = zc.calls[-1]
    assert action == "register" and info.name == "Den._kinora._tcp.local." and info.type == "_kinora._tcp.local."
    assert info.server == "kinora.local." and info.properties["host"] == "kinora.local"
    assert service.localHost == "kinora.local"
    assert info.properties["id"] == SERVER_ID and info.addresses == ["192.168.1.20"] and info.port == 80

    await service.apply(first, ["192.168.1.20"])
    assert len(zc.calls) == 1, "an unchanged announcement sends nothing"

    moved = announcer.buildAnnouncement(
        {"serverId": SERVER_ID, "name": "Den", "version": "1"},
        "nas",
        80,
        [host_network.HostAddress("192.168.1.30", 24, "eth0")],
    )
    await service.apply(moved, ["192.168.1.20"])
    assert zc.calls[-1][0] == "update" and zc.calls[-1][1].addresses == ["192.168.1.30"]

    renamed = announcer.buildAnnouncement({"serverId": SERVER_ID, "name": "Attic"}, "nas", 80, addresses)
    await service.apply(renamed, ["192.168.1.20"])
    assert [call[0] for call in zc.calls[-2:]] == ["unregister", "register"]

    await service.apply(renamed, ["192.168.1.40"])
    assert zc.calls[-1][0] == "close" and fakeZeroconf.instances[1].calls[-1][0] == "register"

    await service.apply(None, [])
    assert fakeZeroconf.instances[1].calls[-1][0] == "close" and service.zeroconf is None


async def test_a_pass_writes_the_host_file_and_announces(sharedFolder, fakeZeroconf, monkeypatch):
    monkeypatch.setattr(announcer, "lanAddresses", lambda: [host_network.HostAddress("192.168.1.20", 24, "eth0")])
    monkeypatch.setattr(announcer.socket, "gethostname", lambda: "nas")
    monkeypatch.setenv("HTTPS_PORT", "8443")
    host_network.writeIdentityFile({"serverId": SERVER_ID, "name": "", "version": "2", "path": "/"})
    service = announcer.Announcer()

    await announcer.runPass(service, "auto", "6.12.0-1-amd64")
    written = json.loads((sharedFolder / host_network.HOST_FILE).read_text())
    assert written["supported"] and written["httpsPort"] == 8443 and written["hostname"] == "nas"
    assert written["localHost"] == "kinora.local"
    assert host_network.readHostInfo().localHost == "kinora.local"
    assert fakeZeroconf.instances[0].calls[-1][1].properties["name"] == "nas"

    await announcer.runPass(service, "auto", "6.10.14-linuxkit")
    assert json.loads((sharedFolder / host_network.HOST_FILE).read_text())["supported"] is False
    assert service.zeroconf is None


async def test_a_name_another_server_answers_to_gets_a_number(fakeZeroconf):
    addresses = [host_network.HostAddress("192.168.1.20", 24, "eth0")]
    built = announcer.buildAnnouncement({"serverId": SERVER_ID, "name": "Den"}, "nas", 80, addresses)
    service = announcer.Announcer()
    taken = {"kinora"}

    async def nameTakenByOther(label, ownAddresses):
        return label in taken

    service.nameTakenByOther = nameTakenByOther
    await service.apply(built, ["192.168.1.20"])
    assert service.localHost == "kinora-2.local"


@pytest.mark.parametrize(
    "value, stored",
    [("Den", "den"), ("living-room.local", "living-room"), ("kinora.local.", "kinora"), ("", "")],
)
def test_local_names_are_one_label(value, stored):
    assert server_identity.validateLocalName(value) == stored


@pytest.mark.parametrize("value", ["two words", "-den", "den-", "den.home", "x" * 64, "dén"])
def test_bad_local_names_are_refused(value):
    with pytest.raises(ValueError):
        server_identity.validateLocalName(value)


@pytest.mark.parametrize(
    "value, stored",
    [
        ("watch.example.com", "https://watch.example.com"),
        ("https://watch.example.com/", "https://watch.example.com"),
        ("https://watch.example.com:8443/kinora/", "https://watch.example.com:8443/kinora"),
        ("https://[2001:db8::5]", "https://[2001:db8::5]"),
        ("", ""),
    ],
)
def test_public_addresses_are_stored_as_origins(value, stored):
    assert server_identity.validatePublicAddress(value) == stored


@pytest.mark.parametrize(
    "value",
    ["ftp://example.com", "https://", "https://user:pw@example.com", "https://a.com/?x=1", "https://a.com:99999"],
)
def test_bad_public_addresses_are_refused(value):
    with pytest.raises(ValueError):
        server_identity.validatePublicAddress(value)


def test_server_names_are_trimmed_and_limited():
    assert server_identity.validateServerName("  Living   Room ") == "Living Room"
    with pytest.raises(ValueError):
        server_identity.validateServerName("x" * 64)
    with pytest.raises(ValueError):
        server_identity.validateServerName("bad\x01name")
