"""
Gluetun VPN control-server client and connection-safety checks.

When gluetun is configured, its control server gives an authoritative view of the
torrent client's real public IP and forwarded port (qBittorrent shares gluetun's
network namespace). Without gluetun, a heuristic falls back to qBittorrent's
interface binding.
"""

import asyncio
import logging
from typing import Dict, Any, List, Optional

from app.db import get_pool
from app.core.http_client import UnreachableHold, http_get, http_put, http_post

logger = logging.getLogger(__name__)

# Why gluetun last refused the forwarded ports Kinora asked it to open, kept where the API
# processes can read it and cleared once the ports open. The worker retries every minute, so
# the entry outlives a few missed retries before it expires.
PORTS_ERROR_KEY = "kinora:gluetun:ports_error"
PORTS_ERROR_TTL_SECONDS = 10 * 60

# Whether a forwarded port answered a connection made from outside the tunnel, per port. The
# worker tests every minute, so a result outlives a few missed tests before it expires.
REACH_KEY_PREFIX = "kinora:gluetun:reach"
REACH_TTL_SECONDS = 10 * 60
REACH_TIMEOUT_SECONDS = 5
# After a port is saved, the mesh node takes a few seconds to listen on it, so the first test
# waits this long.
REACH_AFTER_SAVE_SECONDS = 10


async def _load_gluetun_config(conn=None) -> Optional[Dict[str, Any]]:
    """
    Load gluetun url + decrypted api key from the enabled download client, or None without one.
    The row is read through conn when the caller holds one.
    """
    from app.services.automation_settings import enabledClientRow, mergeAutomation

    row = await enabledClientRow(conn if conn is not None else await get_pool())
    if not row:
        return None

    automation = mergeAutomation(row["automation_settings"])
    if not automation["gluetun_enabled"]:
        return None

    url = automation["gluetun_url"].rstrip("/")
    if not url:
        return None

    api_key = None
    encrypted = automation.get("gluetun_api_key")
    if encrypted:
        try:
            from app.core.security import decrypt_value

            api_key = decrypt_value(encrypted)
        except Exception as e:
            logger.debug(f"Could not decrypt gluetun api key: {e}")

    # Fall back to the auto-generated control-server key from the secrets volume
    # so the user never has to copy it manually.
    if not api_key:
        try:
            import os

            key_path = os.path.join(os.getenv("KINORA_SECRETS_DIR", "."), "gluetun_api_key")
            if os.path.exists(key_path):
                with open(key_path) as f:
                    api_key = f.read().strip() or None
        except Exception:
            pass

    return {"url": url, "api_key": api_key}


def _auth_headers(config: Dict[str, Any]) -> Dict[str, str]:
    # Gluetun's control-server apikey auth reads the key from the X-API-Key header.
    if config.get("api_key"):
        return {"X-API-Key": config["api_key"]}
    return {}


class GluetunClient:
    def __init__(self, url: str, api_key: Optional[str] = None):
        self.url = url.rstrip("/")
        # Gluetun's control-server apikey auth reads the key from the X-API-Key header.
        self.headers = {"X-API-Key": api_key} if api_key else {}
        # Fails requests at once for a while after one could not reach gluetun.
        self._hold = UnreachableHold(f"gluetun at {self.url}")
        # Why the last set_forwarded_ports was refused, or None after one that was accepted.
        self.portsRefusal: Optional[str] = None

    async def _get(self, path: str) -> Optional[Any]:
        try:
            resp = await self._hold.send(http_get, f"{self.url}{path}", headers=self.headers)
            if resp.status_code == 200:
                return resp.json()
        except Exception as e:
            logger.debug(f"Gluetun GET {path} failed: {e}")
        return None

    async def get_public_ip(self) -> Optional[Dict[str, Any]]:
        return await self._get("/v1/publicip/ip")

    async def get_vpn_status(self) -> Optional[str]:
        data = await self._get("/v1/vpn/status")
        return data.get("status") if isinstance(data, dict) else None

    async def get_version(self) -> Optional[str]:
        data = await self._get("/v1/version")
        if isinstance(data, dict):
            return data.get("version") or data.get("current")
        return None

    async def get_forwarded_ports(self) -> List[int]:
        """Ports gluetun currently forwards and allows through its firewall, in order."""
        # Current gluetun serves /v1/portforward and redirects the older OpenVPN route to
        # it. Older releases only have the OpenVPN route, so it is the fallback.
        for path in ("/v1/portforward", "/v1/openvpn/portforwarded"):
            data = await self._get(path)
            if not isinstance(data, dict):
                continue
            ports = data.get("ports")
            if isinstance(ports, list):
                return [int(p) for p in ports if p]
            if data.get("port"):
                return [int(data["port"])]
            return []
        return []

    async def get_forwarded_port(self) -> Optional[int]:
        ports = await self.get_forwarded_ports()
        return ports[0] if ports else None

    async def get_port_forwarding_mode(self) -> Optional[str]:
        """
        "automatic" when gluetun requests the port from the provider itself (PIA, ProtonVPN),
        "manual" when the provider assigns static ports in its own dashboard (AirVPN), and
        None when gluetun cannot be reached.
        """
        data = await self._get("/v1/vpn/settings")
        if not isinstance(data, dict):
            return None
        forwarding = (data.get("provider") or {}).get("port_forwarding") or {}
        return "automatic" if forwarding.get("enabled") else "manual"

    async def set_forwarded_ports(self, ports: List[int]) -> bool:
        """
        Replace the ports gluetun forwards and opens in its firewall, without a restart. Only
        accepted in manual mode. Gluetun drops these ports when the tunnel reconnects, so the
        caller sends them again whenever they go missing.
        """
        self.portsRefusal = None
        try:
            resp = await self._hold.send(
                http_put, f"{self.url}/v1/portforward", json={"ports": ports}, headers=self.headers
            )
            if resp.status_code == 200:
                return True
            self.portsRefusal = refusalReason(resp)
            logger.warning(f"Gluetun refused the forwarded ports {ports} with status {resp.status_code}")
        except Exception as e:
            self.portsRefusal = "The VPN container could not be reached"
            logger.warning(f"Gluetun set_forwarded_ports failed: {e}")
        return False

    async def set_vpn_status(self, status: str) -> bool:
        """status: 'running' | 'stopped'."""
        try:
            resp = await self._hold.send(
                http_put,
                f"{self.url}/v1/vpn/status",
                json={"status": status},
                headers=self.headers,
            )
            return resp.status_code in (200, 202)
        except Exception as e:
            logger.warning(f"Gluetun set_vpn_status failed: {e}")
            return False


async def get_gluetun_client(conn=None) -> Optional[GluetunClient]:
    config = await _load_gluetun_config(conn)
    if not config:
        return None
    return GluetunClient(config["url"], config.get("api_key"))


def refusalReason(resp) -> str:
    """Gluetun's own words for a refused request, from its JSON error or its plain text body."""
    try:
        body = resp.json()
        detail = body.get("error") if isinstance(body, dict) else None
    except Exception:
        detail = None
    detail = (detail or getattr(resp, "text", "") or "").strip()
    if detail:
        return f'The VPN refused to open it and said "{detail}"'
    return f"The VPN refused to open it with HTTP status {resp.status_code}"


async def notePortsError(reason: Optional[str]) -> None:
    """Keep why the ports could not be opened, or clear it once they are."""
    from app.core.cache import getCacheClient

    client = await getCacheClient()
    if client is None:
        return
    if reason:
        await client.set(PORTS_ERROR_KEY, reason, ex=PORTS_ERROR_TTL_SECONDS)
    else:
        await client.delete(PORTS_ERROR_KEY)


async def portsError() -> Optional[str]:
    """Why the forwarded ports were last refused, or None while nothing is refused."""
    from app.core.cache import getCacheClient

    client = await getCacheClient()
    if client is None:
        return None
    value = await client.get(PORTS_ERROR_KEY)
    if isinstance(value, bytes):
        value = value.decode()
    return value or None


def reachKey(port: int) -> str:
    return f"{REACH_KEY_PREFIX}:{port}"


async def connects(host: str, port: int, timeout: float = REACH_TIMEOUT_SECONDS) -> bool:
    """Whether a TCP connection to host and port completes within the timeout."""
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except OSError, asyncio.TimeoutError:
        return False
    writer.close()
    return True


async def testReachability(gluetun: "GluetunClient", ports: List[int]) -> Dict[int, bool]:
    """
    Connect to each port at the VPN's public address from outside the tunnel. The connection
    goes out through the home network and comes back through the VPN provider, so it completes
    only when the provider forwards the port to this device and something listens on it.
    qBittorrent listens on its port, and the mesh node listens on the mesh port whenever one is
    set. Results are kept for the settings pages. Returns them, or nothing without an address.
    """
    from app.core.cache import getCacheClient

    if not ports:
        return {}
    publicIp = await gluetun.get_public_ip()
    host = publicIp.get("public_ip") if isinstance(publicIp, dict) else None
    if not host:
        return {}
    results = {}
    for port in ports:
        results[port] = await connects(host, port)
    client = await getCacheClient()
    if client is not None:
        for port, reached in results.items():
            await client.set(reachKey(port), "1" if reached else "0", ex=REACH_TTL_SECONDS)
    return results


async def reachability(port: int) -> Optional[bool]:
    """Whether the port was reachable from outside when last tested, or None before a test."""
    from app.core.cache import getCacheClient

    client = await getCacheClient()
    if client is None:
        return None
    value = await client.get(reachKey(port))
    if isinstance(value, bytes):
        value = value.decode()
    return None if value is None else value == "1"


async def forgetReachability(ports: List[int]) -> None:
    """Drop the results for ports that changed, so the pages show them as being checked."""
    from app.core.cache import getCacheClient

    client = await getCacheClient()
    if client is not None and ports:
        await client.delete(*(reachKey(port) for port in ports))


PORT_REACHABLE = "reachable"
PORT_NOT_FORWARDED = "not_forwarded"
PORT_BLOCKED = "blocked"
PORT_CHECKING = "checking"


async def portStatus(
    port: Optional[int], openPorts: List[int], gluetun: Optional["GluetunClient"], mode: Optional[str]
) -> Dict[str, Optional[str]]:
    """
    Whether a forwarded port works, as one state with the reason when it does not.

        reachable      a connection from outside arrived on it
        not_forwarded  the VPN lets it in, but the provider does not forward it to this device
        blocked        the VPN cannot be reached or refused to open it
        checking       saved, and the VPN or the outside test has not answered yet
    """
    if not port:
        return {"state": None, "error": None}
    if gluetun is None or mode is None:
        return {"state": PORT_BLOCKED, "error": "The VPN container can't be reached, so the port can't be opened"}
    if port not in openPorts:
        if mode == "automatic":
            return {
                "state": PORT_NOT_FORWARDED,
                "error": "The VPN has not forwarded this port. Its provider assigns the forwarded ports",
            }
        refusal = await portsError()
        if refusal:
            return {"state": PORT_BLOCKED, "error": refusal}
        return {"state": PORT_CHECKING, "error": None}
    reached = await reachability(port)
    if reached is None:
        return {"state": PORT_CHECKING, "error": None}
    if reached:
        return {"state": PORT_REACHABLE, "error": None}
    return {
        "state": PORT_NOT_FORWARDED,
        "error": (
            f"Connections from the internet don't arrive on port {port}. Check that the VPN provider "
            "forwards this port to this device"
        ),
    }


def configuredPorts(automation: Dict[str, Any]) -> List[int]:
    """The static forwarded ports set in Kinora, with qBittorrent's port first and the mesh port after it."""
    ports: List[int] = []
    for key in ("vpn_forwarded_port", "mesh_forwarded_port"):
        port = automation[key]
        if port and int(port) not in ports:
            ports.append(int(port))
    return ports


async def applyConfiguredPorts(gluetun: GluetunClient, automation: Dict[str, Any]) -> Optional[List[int]]:
    """
    Open the ports set in Kinora in gluetun's firewall when the provider uses static ports.
    Sends them only when gluetun's list differs, which covers a first save, a changed or
    cleared port, and a tunnel reconnect that dropped them. Returns the ports gluetun now
    forwards, or None when nothing was applied.
    """
    if await gluetun.get_port_forwarding_mode() != "manual":
        return None
    wanted = configuredPorts(automation)
    current = await gluetun.get_forwarded_ports()
    # Gluetun sorts the ports it holds, so the order is not compared.
    if sorted(current) == sorted(wanted):
        await notePortsError(None)
        return current
    if await gluetun.set_forwarded_ports(wanted):
        logger.info(f"Opened forwarded ports {wanted} in gluetun's firewall")
        await notePortsError(None)
        return wanted
    await notePortsError(gluetun.portsRefusal)
    return None


def qbittorrentPort(openPorts: Optional[List[int]], automation: Dict[str, Any]) -> Optional[int]:
    """qBittorrent's port out of the ports applyConfiguredPorts opened, by role rather than position."""
    port = automation["vpn_forwarded_port"]
    return int(port) if openPorts and port and int(port) in openPorts else None


async def get_kinora_public_ip() -> Optional[str]:
    """Fetch Kinora's own public IP from a public echo service."""
    try:
        resp = await http_get("https://api.ipify.org?format=json")
        if resp.status_code == 200:
            return resp.json().get("ip")
    except Exception as e:
        logger.debug(f"Public IP lookup failed: {e}")
    return None
