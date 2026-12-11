"""Caddy's written configuration, the plain certificate failure reasons, the UPnP client's parsing and Cloudflare zones."""

import json

import pytest

from app.core import host_network
from app.services import caddy_site, cloudflare_dns, network_access
from app.services.lan import port_mapping

TOKEN = "a" * 40


def test_without_a_domain_only_the_global_options_and_bundled_sites_are_written():
    text = caddy_site.render("192.168.1.20", None, caddy_site.SCOPE_UNRESOLVED, None)
    assert "\tdefault_sni 192.168.1.20\n" in text
    assert f"ask {caddy_site.CERTIFICATE_CHECK_URL}" in text
    assert f"import {caddy_site.BUNDLED_SITES}" in text
    assert "import kinoraRoutes" not in text


def test_without_a_known_address_there_is_no_default_name():
    assert "default_sni" not in caddy_site.render(None, None, caddy_site.SCOPE_UNRESOLVED, None)


def test_a_domain_on_the_internet_tries_lets_encrypt_then_kinoras_own():
    text = caddy_site.render("192.168.1.20", "watch.example.com", caddy_site.SCOPE_INTERNET, None)
    site = text[text.index("watch.example.com {") :]
    assert "issuer acme" in site and site.index("issuer acme") < site.index("issuer internal")
    assert "import kinoraRoutes" in site


def test_a_domain_on_the_home_network_uses_kinoras_own():
    text = caddy_site.render("192.168.1.20", "watch.example.com", caddy_site.SCOPE_HOME, None)
    assert "\ttls internal\n" in text and "issuer acme" not in text


def test_a_cloudflare_token_proves_the_domain_through_dns_wherever_it_points():
    for scope in (caddy_site.SCOPE_HOME, caddy_site.SCOPE_INTERNET):
        text = caddy_site.render("192.168.1.20", "watch.example.com", scope, TOKEN)
        assert f"dns cloudflare {TOKEN}" in text and "tls internal" not in text


@pytest.mark.parametrize(
    "value, host",
    [
        ("https://watch.example.com", "watch.example.com"),
        ("https://Watch.Example.com:8443/kinora", "watch.example.com"),
        ("https://192.168.1.20", None),
        ("", None),
    ],
)
def test_the_domain_comes_from_the_public_address(value, host):
    assert caddy_site.domainHost(value) == host


async def test_where_a_domain_points_decides_its_scope(monkeypatch):
    async def resolving(addresses):
        async def resolve(host):
            return addresses

        monkeypatch.setattr(caddy_site, "resolveAddresses", resolve)

    await resolving(["203.0.113.9"])
    assert (await caddy_site.placeDomain("a.example")).scope == caddy_site.SCOPE_INTERNET
    await resolving(["192.168.1.20", "fd12::20"])
    assert (await caddy_site.placeDomain("a.example")).scope == caddy_site.SCOPE_HOME
    await resolving([])
    assert (await caddy_site.placeDomain("a.example")).scope == caddy_site.SCOPE_UNRESOLVED


def test_the_file_is_only_replaced_when_it_changes(tmp_path):
    target = tmp_path / caddy_site.SITE_FILE
    assert caddy_site.writeIfChanged(target, "one\n") is True
    assert caddy_site.writeIfChanged(target, "one\n") is False
    assert caddy_site.writeIfChanged(target, "two\n") is True and target.read_text() == "two\n"


async def test_applying_writes_the_file_and_asks_for_a_port_mapping(tmp_path, monkeypatch):
    site = tmp_path / "site"
    discovery = tmp_path / "discovery"
    site.mkdir()
    discovery.mkdir()
    monkeypatch.setattr(caddy_site.settings, "CADDY_SITE_DIR", str(site))
    monkeypatch.setenv("LAN_DISCOVERY_DIR", str(discovery))
    monkeypatch.setattr(caddy_site, "firstLanIpv4", lambda: "192.168.1.20")

    async def resolve(host):
        return ["203.0.113.9"]

    async def stored(conn):
        return {"public_address": "https://watch.example.com"}

    async def noToken(conn):
        return None

    monkeypatch.setattr(caddy_site, "resolveAddresses", resolve)
    monkeypatch.setattr("app.services.server_identity.storedNetworkSettings", stored)
    monkeypatch.setattr(caddy_site, "cloudflareToken", noToken)

    placement = await caddy_site.apply(None)
    assert placement.scope == caddy_site.SCOPE_INTERNET
    assert "watch.example.com {" in (site / caddy_site.SITE_FILE).read_text()
    assert host_network.readPortMappingFile() == {"enabled": True}


def logLine(**fields):
    return json.dumps(fields) + "\n"


def test_the_latest_certificate_failure_is_given_in_plain_words():
    lines = [
        logLine(level="info", msg="obtaining certificate", identifier="watch.example.com"),
        logLine(
            level="error",
            msg="could not get certificate from issuer",
            identifier="watch.example.com",
            error="HTTP 400 urn:ietf:params:acme:error:connection - Timeout during connect (likely firewall problem)",
        ),
        logLine(level="error", msg="other", identifier="other.example.com", error="rateLimited"),
    ]
    reason = network_access.latestFailure("watch.example.com", lines)
    assert reason is not None and "Forward port 443" in reason


def test_a_later_success_clears_the_failure():
    lines = [
        logLine(level="error", identifier="watch.example.com", error="Timeout during connect"),
        logLine(level="info", msg="certificate obtained successfully", identifier="watch.example.com"),
    ]
    assert network_access.latestFailure("watch.example.com", lines) is None


def test_an_unknown_error_is_shown_as_it_is():
    assert network_access.plainReason("something odd happened") == "something odd happened"


DESCRIPTION = b"""<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0">
  <device>
    <deviceList><device><deviceList><device>
      <serviceList>
        <service>
          <serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType>
          <controlURL>/ctl/IPConn</controlURL>
        </service>
      </serviceList>
    </device></deviceList></device></deviceList>
  </device>
</root>"""


def test_the_routers_connection_service_is_found_in_its_description():
    gateway = port_mapping.findService(DESCRIPTION, "http://192.168.1.1:5000/rootDesc.xml")
    assert gateway == port_mapping.Gateway(
        "http://192.168.1.1:5000/ctl/IPConn", "urn:schemas-upnp-org:service:WANIPConnection:1", "192.168.1.1"
    )


def test_an_ssdp_answer_gives_the_description_url():
    answer = b"HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=120\r\nLocation: http://192.168.1.1:5000/rootDesc.xml\r\n\r\n"
    assert port_mapping.parseLocation(answer) == "http://192.168.1.1:5000/rootDesc.xml"


def test_a_soap_fault_keeps_the_igd_error_code():
    fault = b"""<?xml version="1.0"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><s:Fault>
<detail><UPnPError xmlns="urn:schemas-upnp-org:control-1-0">
<errorCode>718</errorCode><errorDescription>ConflictInMappingEntry</errorDescription>
</UPnPError></detail></s:Fault></s:Body></s:Envelope>"""
    error = port_mapping.parseFault(fault)
    assert error.code == port_mapping.ERROR_CONFLICT and "Conflict" in str(error)


def test_the_mapping_points_at_the_address_on_the_routers_subnet():
    addresses = [
        host_network.HostAddress("10.0.0.5", 24, "eth1"),
        host_network.HostAddress("192.168.1.20", 24, "eth0"),
    ]
    assert port_mapping.addressFacing("192.168.1.1", addresses) == "192.168.1.20"
    assert port_mapping.addressFacing("not-an-ip", addresses) == "10.0.0.5"


class FakeIgd:
    def __init__(self, permanentOnly=False, conflict=False):
        self.gateway = port_mapping.Gateway("http://r/ctl", "svc", "192.168.1.1")
        self.permanentOnly, self.conflict = permanentOnly, conflict
        self.added, self.deleted = [], []

    async def addMapping(self, protocol, internalPort, internalClient, lease):
        if self.conflict:
            raise port_mapping.UpnpError("ConflictInMappingEntry", port_mapping.ERROR_CONFLICT)
        if self.permanentOnly and lease:
            raise port_mapping.UpnpError("OnlyPermanentLeasesSupported", port_mapping.ERROR_ONLY_PERMANENT_LEASES)
        self.added.append((protocol, internalPort, internalClient, lease))

    async def deleteMapping(self, protocol):
        self.deleted.append(protocol)

    async def externalAddress(self):
        return "203.0.113.9"


async def test_the_mapper_maps_both_protocols_renews_and_removes():
    mapper = port_mapping.PortMapper()
    mapper.client = FakeIgd()
    addresses = [host_network.HostAddress("192.168.1.20", 24, "eth0")]

    await mapper.keep(True, 443, addresses, now=0)
    assert [entry[0] for entry in mapper.client.added] == ["TCP", "UDP"]
    assert mapper.status["state"] == port_mapping.STATE_MAPPED and mapper.status["externalAddress"] == "203.0.113.9"

    await mapper.keep(True, 443, addresses, now=10)
    assert len(mapper.client.added) == 2, "nothing is sent before the renewal is due"
    await mapper.keep(True, 443, addresses, now=port_mapping.RENEW_AFTER_SECONDS + 1)
    assert len(mapper.client.added) == 4

    await mapper.keep(False, 443, addresses)
    assert mapper.client.deleted == ["TCP", "UDP"] and mapper.status["state"] == port_mapping.STATE_OFF


async def test_a_router_with_only_permanent_mappings_gets_one():
    mapper = port_mapping.PortMapper()
    mapper.client = FakeIgd(permanentOnly=True)
    await mapper.keep(True, 443, [host_network.HostAddress("192.168.1.20", 24, "eth0")], now=0)
    assert mapper.status["state"] == port_mapping.STATE_MAPPED and mapper.client.added[0][3] == 0


async def test_a_port_another_device_holds_is_reported():
    mapper = port_mapping.PortMapper()
    mapper.client = FakeIgd(conflict=True)
    await mapper.keep(True, 443, [host_network.HostAddress("192.168.1.20", 24, "eth0")], now=0)
    assert mapper.status["state"] == port_mapping.STATE_TAKEN


def test_zone_names_are_tried_from_the_longest():
    assert cloudflare_dns.zoneCandidates("watch.home.example.com") == [
        "watch.home.example.com",
        "home.example.com",
        "example.com",
    ]
