import json
from typing import Any, Dict, List, Optional
from ipaddress import ip_address, ip_network

import asyncpg
from fastapi import Request

from app.core.config import settings

# app_settings keys for forward auth. The enable switch holds "true" or "false" and the
# trusted proxy list holds a JSON array of addresses and CIDR ranges.
ENABLED_SETTING_KEY = "forward_auth_enabled"
TRUSTED_PROXIES_SETTING_KEY = "forward_auth_trusted_proxies"

# Row defaults for the forward auth settings, used to create a row the first time it is saved.
FORWARD_AUTH_SETTINGS: Dict[str, Dict[str, Any]] = {
    ENABLED_SETTING_KEY: {
        "value": "true" if settings.FORWARD_AUTH_ENABLED else "false",
        "value_type": "boolean",
        "category": "forward_auth",
        "description": "Sign users in from Authelia or Authentik headers sent by a trusted proxy",
    },
    TRUSTED_PROXIES_SETTING_KEY: {
        "value": json.dumps(settings.FORWARD_AUTH_DEFAULT_TRUSTED_RANGES),
        "value_type": "json",
        "category": "forward_auth",
        "description": "Proxy addresses and CIDR ranges allowed to send forward auth headers",
    },
}


def is_ip_in_trusted_range(ip: str, trusted_ranges: List[str]) -> bool:
    """
    Check if an IP address is within any of the trusted IP ranges
    """
    try:
        client_ip = ip_address(ip)
        for range_str in trusted_ranges:
            if "/" in range_str:
                if client_ip in ip_network(range_str, strict=False):
                    return True
            else:
                if client_ip == ip_address(range_str):
                    return True
        return False
    except ValueError:
        return False


def peerAddress(request: Request) -> Optional[str]:
    """The address of the host that opened the connection to the backend."""
    return request.client.host if request.client else None


def get_client_ip(request: Request, trusted_ranges: List[str]) -> Optional[str]:
    """
    The address of the client behind any trusted proxies. X-Forwarded-For is read only when the
    connecting peer is a trusted proxy, and then the rightmost hop outside the trusted ranges is
    the client, since each proxy appends the address it received the request from.
    """
    peer = peerAddress(request)
    if not peer or not is_ip_in_trusted_range(peer, trusted_ranges):
        return peer

    forwardedFor = request.headers.get("X-Forwarded-For") or ""
    hops = [hop.strip() for hop in forwardedFor.split(",") if hop.strip()]
    for hop in reversed(hops):
        if not is_ip_in_trusted_range(hop, trusted_ranges):
            return hop
    return hops[0] if hops else peer


async def loadForwardAuthConfig(conn: asyncpg.Connection) -> tuple[bool, List[str]]:
    """
    Whether forward auth is enabled and the trusted proxy list, from app_settings with the
    config defaults for rows that do not exist yet. An unreadable list trusts nothing.
    """
    rows = await conn.fetch(
        "SELECT key, value FROM app_settings WHERE key = ANY($1::text[])",
        [ENABLED_SETTING_KEY, TRUSTED_PROXIES_SETTING_KEY],
    )
    stored = {row["key"]: row["value"] for row in rows}

    enabledValue = stored.get(ENABLED_SETTING_KEY, FORWARD_AUTH_SETTINGS[ENABLED_SETTING_KEY]["value"])
    enabled = (enabledValue or "").strip().lower() == "true"

    proxiesValue = stored.get(TRUSTED_PROXIES_SETTING_KEY, FORWARD_AUTH_SETTINGS[TRUSTED_PROXIES_SETTING_KEY]["value"])
    try:
        parsed = json.loads(proxiesValue) if proxiesValue else []
    except json.JSONDecodeError:
        parsed = []
    trustedRanges = [str(entry).strip() for entry in parsed if str(entry).strip()] if isinstance(parsed, list) else []
    return enabled, trustedRanges


def validateForwardAuthSetting(key: str, value: str) -> None:
    """Raise ValueError when a value saved to a forward auth setting cannot be read back."""
    if key == ENABLED_SETTING_KEY:
        if value.strip().lower() not in ("true", "false"):
            raise ValueError("Forward auth must be set to true or false")
        return
    if key == TRUSTED_PROXIES_SETTING_KEY:
        try:
            parsed = json.loads(value) if value.strip() else []
        except json.JSONDecodeError:
            raise ValueError("The trusted proxy list must be a JSON array")
        if not isinstance(parsed, list):
            raise ValueError("The trusted proxy list must be a JSON array")
        for entry in parsed:
            try:
                ip_network(str(entry).strip(), strict=False)
            except ValueError:
                raise ValueError(f"'{entry}' is not an IP address or CIDR range")


def detect_authelia_headers(request: Request) -> Optional[Dict[str, str]]:
    """
    Detect and extract Authelia forward auth headers
    Returns dict with username and optional metadata, or None if not present
    """
    remote_user = request.headers.get("Remote-User")

    if not remote_user:
        return None

    return {
        "username": remote_user,
        "name": request.headers.get("Remote-Name", ""),
        "email": request.headers.get("Remote-Email", ""),
        "groups": request.headers.get("Remote-Groups", ""),
    }


def detect_authentik_headers(request: Request) -> Optional[Dict[str, str]]:
    """
    Detect and extract Authentik forward auth headers
    Returns dict with username and optional metadata, or None if not present
    """
    username = request.headers.get("X-authentik-username")

    if not username:
        return None

    return {
        "username": username,
        "name": request.headers.get("X-authentik-name", ""),
        "email": request.headers.get("X-authentik-email", ""),
        "groups": request.headers.get("X-authentik-groups", ""),
        "uid": request.headers.get("X-authentik-uid", ""),
    }


def detect_forward_auth(request: Request, trusted_ranges: List[str]) -> Optional[Dict[str, Any]]:
    """
    Detect forward authentication from Authelia or Authentik. The headers are accepted only
    when the connecting peer is in trusted_ranges, because the proxy that ran the forward auth
    check is the host that sets them. An empty list trusts no peer.

    Returns:
        Dict with keys: provider_type, provider_name, username, metadata
        None if no valid forward auth detected
    """
    peer = peerAddress(request)
    if not peer or not trusted_ranges or not is_ip_in_trusted_range(peer, trusted_ranges):
        return None

    authelia_data = detect_authelia_headers(request)
    if authelia_data:
        return {
            "provider_type": "forward_auth",
            "provider_name": "authelia",
            "username": authelia_data["username"],
            "metadata": authelia_data,
        }

    authentik_data = detect_authentik_headers(request)
    if authentik_data:
        return {
            "provider_type": "forward_auth",
            "provider_name": "authentik",
            "username": authentik_data["username"],
            "metadata": authentik_data,
        }

    return None
