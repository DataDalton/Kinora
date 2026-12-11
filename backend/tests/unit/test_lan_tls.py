"""Certificate names for the local network addresses, Caddy's on-demand question and the published root certificate."""

import datetime
import hashlib
import ipaddress
import json

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import NameOID

from app.core import host_network, lan_tls
from app.services.lan import announcer


def certificate(isCa: bool) -> x509.Certificate:
    """A self-signed certificate, a CA when isCa is set."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test Local Authority")])
    now = datetime.datetime.now(datetime.timezone.utc)
    return (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=isCa, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )


@pytest.fixture
def hostAddresses(tmp_path, monkeypatch):
    """A current host file listing the given addresses, written by the announcer's own code."""
    monkeypatch.setenv("LAN_DISCOVERY_DIR", str(tmp_path))

    def write(*addresses: str, supported: bool = True):
        entries = [
            host_network.HostAddress(address, 24 if ":" not in address else 64, "eth0") for address in addresses
        ]
        content = announcer.hostFileContent("nas", 443, supported, entries)
        (tmp_path / host_network.HOST_FILE).write_text(json.dumps(content))

    return write


@pytest.fixture
def noCache(monkeypatch):
    """Dragonfly out of reach, so the fallback limit never applies."""

    async def unreachable():
        return None

    monkeypatch.setattr("app.core.cache.getCacheClient", unreachable)


@pytest.mark.parametrize(
    "address, name",
    [
        ("192.168.1.20", "192-168-1-20.lan.kinora.internal"),
        ("fd12::20", "fd12-0000-0000-0000-0000-0000-0000-0020.lan.kinora.internal"),
        ("2a02:810d:4b3f:a100::7", "2a02-810d-4b3f-a100-0000-0000-0000-0007.lan.kinora.internal"),
    ],
)
def test_names_spell_the_address_and_read_back(address, name):
    assert lan_tls.lanName(address) == name
    assert lan_tls.addressOfName(name) == ipaddress.ip_address(address)
    assert lan_tls.addressOfName(name.upper() + ".") == ipaddress.ip_address(address)


@pytest.mark.parametrize(
    "name",
    [
        "fd12--20.lan.kinora.internal",
        "192-168-001-020.lan.kinora.internal",
        "192-168-1-256.lan.kinora.internal",
        "a.192-168-1-20.lan.kinora.internal",
        "lan.kinora.internal",
        "watch.example.com",
        "localhost",
        "",
        None,
        "::ffff:192.168.1.20",
    ],
)
def test_other_names_stand_for_no_address(name):
    assert lan_tls.addressOfName(name) is None


def test_a_bare_ip_address_stands_for_itself():
    assert lan_tls.addressOfName("192.168.1.20") == ipaddress.ip_address("192.168.1.20")
    assert lan_tls.addressOfName("[fd12::20]") == ipaddress.ip_address("fd12::20")


async def test_only_the_hosts_own_addresses_get_certificates(hostAddresses, noCache):
    hostAddresses("192.168.1.20", "fd12::20", "fe80::1")
    assert await lan_tls.isCertificateName("192-168-1-20.lan.kinora.internal")
    assert await lan_tls.isCertificateName(lan_tls.lanName("fd12::20"))
    assert await lan_tls.isCertificateName("192.168.1.20")
    assert not await lan_tls.isCertificateName("192-168-1-21.lan.kinora.internal")
    assert not await lan_tls.isCertificateName(lan_tls.lanName("fe80::1")), "link local needs a scope"
    assert not await lan_tls.isCertificateName("watch.example.com")
    assert not await lan_tls.isCertificateName("172.19.0.5"), "the container's own address is never one"


async def test_without_host_addresses_only_private_addresses_pass(hostAddresses, noCache):
    hostAddresses("192.168.1.20", supported=False)
    assert await lan_tls.isCertificateName("10-0-0-7.lan.kinora.internal")
    assert await lan_tls.isCertificateName(lan_tls.lanName("fd00::7"))
    assert not await lan_tls.isCertificateName("203-0-113-9.lan.kinora.internal")
    assert not await lan_tls.isCertificateName(lan_tls.lanName("2001:db8::7"))
    assert not await lan_tls.isCertificateName("127-0-0-1.lan.kinora.internal")


async def test_the_fallback_stops_after_its_limit(hostAddresses, monkeypatch):
    hostAddresses(supported=False)

    class FakeSet:
        def __init__(self):
            self.members, self.expiry = set(), -1

        async def sismember(self, key, member):
            return member in self.members

        async def scard(self, key):
            return len(self.members)

        async def sadd(self, key, member):
            self.members.add(member)

        async def ttl(self, key):
            return self.expiry

        async def expire(self, key, seconds):
            self.expiry = seconds

    fake = FakeSet()

    async def client():
        return fake

    monkeypatch.setattr("app.core.cache.getCacheClient", client)
    monkeypatch.setattr(lan_tls, "FALLBACK_NAME_LIMIT", 2)
    assert await lan_tls.isCertificateName("10-0-0-1.lan.kinora.internal")
    assert await lan_tls.isCertificateName("10-0-0-2.lan.kinora.internal")
    assert not await lan_tls.isCertificateName("10-0-0-3.lan.kinora.internal")
    assert await lan_tls.isCertificateName("10-0-0-1.lan.kinora.internal"), "an approved name stays approved"
    assert fake.expiry == lan_tls.FALLBACK_WINDOW_SECONDS


def test_the_root_certificate_and_its_fingerprint():
    root = certificate(isCa=True)
    parsed = lan_tls.parseRootCertificate(root.public_bytes(Encoding.PEM).decode())
    assert parsed is not None
    assert parsed.sha256 == hashlib.sha256(root.public_bytes(Encoding.DER)).hexdigest()
    assert parsed.pem.startswith("-----BEGIN CERTIFICATE-----")
    assert lan_tls.parseRootCertificate(certificate(isCa=False).public_bytes(Encoding.PEM).decode()) is None
    assert lan_tls.parseRootCertificate("not a certificate") is None


async def test_the_root_certificate_is_cached_and_kept_while_caddy_is_away(monkeypatch):
    first = lan_tls.parseRootCertificate(certificate(isCa=True).public_bytes(Encoding.PEM).decode())
    answers = [first, None]
    calls = []

    async def fetch():
        calls.append(1)
        return answers.pop(0) if answers else None

    monkeypatch.setattr(lan_tls, "fetchRootCertificate", fetch)
    monkeypatch.setattr(lan_tls, "_rootCache", {"root": None, "fetchedAt": 0.0})
    assert await lan_tls.rootCertificate(now=1000.0) == first
    assert await lan_tls.rootCertificate(now=1001.0) == first and len(calls) == 1
    later = 1000.0 + lan_tls.ROOT_REFRESH_SECONDS + 1
    assert await lan_tls.rootCertificate(now=later) == first and len(calls) == 2
    assert lan_tls.cachedRootCertificate() == first


def test_local_addresses_are_https_urls_without_the_default_port(hostAddresses):
    hostAddresses("192.168.1.20", "fd12::20")
    assert host_network.localAddressUrls() == ["https://192.168.1.20", "https://[fd12::20]"]
