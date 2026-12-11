"""The public identity names the server without secrets, and administrators set its name and public address."""

import uuid

import httpx
import pytest
from starlette.requests import Request

from app.core import lan_tls, login_limits
from app.services import caddy_site, server_identity

IDENTITY_KEYS = {
    "serverId",
    "name",
    "version",
    "localAddresses",
    "publicAddress",
    "localHost",
    "rootCertificate",
    "rootCertificateSha256",
}
ROOT = lan_tls.RootCertificate(pem="-----BEGIN CERTIFICATE-----\nTEST\n-----END CERTIFICATE-----\n", sha256="ab" * 32)


@pytest.fixture
def caddyRoot(monkeypatch):
    """Caddy's root certificate as the backend reads it."""

    async def current(now=None):
        return ROOT

    monkeypatch.setattr(lan_tls, "rootCertificate", current)
    return ROOT


@pytest.fixture(autouse=True)
async def cleanNetworkSettings(pool):
    keys = [
        server_identity.SERVER_NAME_KEY,
        server_identity.PUBLIC_ADDRESS_KEY,
        server_identity.LOCAL_NAME_KEY,
        caddy_site.CLOUDFLARE_TOKEN_KEY,
    ]
    async with pool.acquire() as conn:
        saved = await conn.fetch("SELECT key, value FROM app_settings WHERE key = ANY($1::text[])", keys)
        await conn.execute("DELETE FROM app_settings WHERE key = ANY($1::text[])", keys)
    yield
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM app_settings WHERE key = ANY($1::text[])", keys)
        for row in saved:
            await conn.execute(
                "INSERT INTO app_settings (key, value, value_type, is_encrypted, category) "
                "VALUES ($1, $2, 'string', FALSE, $3)",
                row["key"],
                row["value"],
                server_identity.NETWORK_CATEGORY,
            )


async def test_identity_is_public_stable_and_holds_only_its_fields(anonymousClient):
    first = await anonymousClient.get("/server/identity")
    second = await anonymousClient.get("/server/identity")
    assert first.status_code == 200
    body = first.json()
    assert set(body) == IDENTITY_KEYS
    assert str(uuid.UUID(body["serverId"])) == body["serverId"]
    assert second.json()["serverId"] == body["serverId"]
    assert body["name"] and isinstance(body["localAddresses"], list)
    assert first.headers["access-control-allow-origin"] == "*"


async def test_admin_sets_the_name_and_public_address(apiClient, anonymousClient):
    saved = await apiClient.put(
        "/server/network", json={"name": " Living Room ", "publicAddress": "watch.example.com/"}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["name"] == "Living Room" and saved.json()["publicAddress"] == "https://watch.example.com"

    body = (await anonymousClient.get("/server/identity")).json()
    assert body["name"] == "Living Room" and body["publicAddress"] == "https://watch.example.com"

    cleared = await apiClient.put("/server/network", json={"name": "", "publicAddress": ""})
    assert cleared.json()["name"] == "" and cleared.json()["publicAddress"] == ""
    assert (await anonymousClient.get("/server/identity")).json()["publicAddress"] is None


async def test_bad_values_are_refused(apiClient):
    refused = await apiClient.put("/server/network", json={"publicAddress": "ftp://example.com"})
    assert refused.status_code == 400
    assert (await apiClient.put("/server/network", json={"name": "x" * 80})).status_code == 400


async def test_network_settings_need_an_administrator(anonymousClient):
    assert (await anonymousClient.get("/server/network")).status_code in (401, 403)
    assert (await anonymousClient.put("/server/network", json={"name": "x"})).status_code in (401, 403)
    assert (await anonymousClient.post("/server/network/check", json={})).status_code in (401, 403)


async def test_the_local_name_is_saved_as_one_label(apiClient):
    saved = await apiClient.put("/server/network", json={"localName": "Living-Room.local"})
    assert saved.status_code == 200 and saved.json()["localName"] == "living-room"
    assert saved.json()["defaultLocalName"] == "kinora"
    refused = await apiClient.put("/server/network", json={"localName": "two words"})
    assert refused.status_code == 400
    assert (await apiClient.put("/server/network", json={"localName": ""})).json()["localName"] == ""


async def test_a_malformed_cloudflare_token_is_refused(apiClient):
    refused = await apiClient.put("/server/network", json={"cloudflareToken": "not a token"})
    assert refused.status_code == 400
    assert (await apiClient.get("/server/network")).json()["cloudflareTokenSet"] is False


async def test_anyone_can_download_the_root_certificate(anonymousClient, caddyRoot):
    answer = await anonymousClient.get("/server/root-certificate")
    assert answer.status_code == 200 and answer.text == ROOT.pem
    assert "kinora-root.crt" in answer.headers["content-disposition"]


async def test_check_without_a_public_address(apiClient):
    checked = await apiClient.post("/server/network/check", json={})
    assert checked.status_code == 200
    assert checked.json()["resolves"] is False and checked.json()["detail"] == "No public address is set."


async def test_identity_carries_the_root_certificate_apps_pin(anonymousClient, caddyRoot):
    body = (await anonymousClient.get("/server/identity")).json()
    assert body["rootCertificate"] == caddyRoot.pem
    assert body["rootCertificateSha256"] == caddyRoot.sha256


async def test_identity_without_a_readable_root_certificate(anonymousClient, monkeypatch):
    async def missing(now=None):
        return None

    monkeypatch.setattr(lan_tls, "rootCertificate", missing)
    body = (await anonymousClient.get("/server/identity")).json()
    assert body["rootCertificate"] is None and body["rootCertificateSha256"] is None


async def test_network_settings_show_the_fingerprint(apiClient, caddyRoot):
    body = (await apiClient.get("/server/network")).json()
    assert body["rootCertificateSha256"] == caddyRoot.sha256
    assert isinstance(body["gatewayAddresses"], list) and isinstance(body["onlyGatewayAddresses"], bool)


async def test_caddy_may_only_issue_for_the_hosts_addresses(anonymousClient, monkeypatch):
    asked = []

    async def allowed(name):
        asked.append(name)
        return name == "192-168-1-20.lan.kinora.internal"

    monkeypatch.setattr(lan_tls, "isCertificateName", allowed)
    check = "/server/certificate-check"
    assert (await anonymousClient.get(check, params={"domain": "192-168-1-20.lan.kinora.internal"})).status_code == 200
    assert (await anonymousClient.get(check, params={"domain": "evil.example.com"})).status_code == 403
    assert (await anonymousClient.get(check)).status_code == 403
    proxied = await anonymousClient.get(
        check, params={"domain": "192-168-1-20.lan.kinora.internal"}, headers={"X-Forwarded-For": "203.0.113.9"}
    )
    assert proxied.status_code == 404, "a request through Caddy's proxy never reaches the question"
    assert asked == ["192-168-1-20.lan.kinora.internal", "evil.example.com", ""]


class SessionRows:
    """Stands in for a connection, answering the recent sign-in query with fixed addresses."""

    def __init__(self, addresses):
        self.addresses = addresses

    async def fetch(self, query, *args):
        return [{"ip_address": address} for address in self.addresses]


def requestFrom(peer: str, forwardedFor: str = "") -> Request:
    headers = [(b"x-forwarded-for", forwardedFor.encode())] if forwardedFor else []
    return Request({"type": "http", "method": "GET", "path": "/", "headers": headers, "client": (peer, 40000)})


async def test_a_server_that_only_sees_gateway_addresses_is_flagged(monkeypatch):
    monkeypatch.setattr(login_limits, "defaultGateways", lambda: frozenset({"172.19.0.1"}))
    behindProxy = requestFrom("172.19.0.5", "172.19.0.1")
    seen = await server_identity.clientAddressesSeen(SessionRows(["172.19.0.1", "fd4b:696e:6f72:1::1"]), behindProxy)
    assert seen == {"gatewayAddresses": ["172.19.0.1", "fd4b:696e:6f72:1::1"], "onlyGatewayAddresses": True}

    direct = requestFrom("172.19.0.5", "192.168.1.30")
    seen = await server_identity.clientAddressesSeen(SessionRows(["172.19.0.1"]), direct)
    assert seen == {"gatewayAddresses": ["172.19.0.1"], "onlyGatewayAddresses": False}

    seen = await server_identity.clientAddressesSeen(SessionRows([]), None)
    assert seen == {"gatewayAddresses": [], "onlyGatewayAddresses": False}
