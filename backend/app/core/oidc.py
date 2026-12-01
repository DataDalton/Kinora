from typing import Optional, Dict, Any, List
from urllib.parse import urlencode
from jose import jwt, JWTError
from datetime import datetime, timedelta
import json
import secrets

import asyncpg

from app.core.http_client import http_get, http_post
from app.core.clock import utcNow
from app.core.security import encrypt_value, getSecretSetting

# app_settings categories of provider configs and of pending authorization states.
OIDC_PROVIDER_CATEGORY = "oidc_provider"
OIDC_STATE_CATEGORY = "oidc_state"
# How long a sign-in started at the provider may take before its state is refused.
OIDC_STATE_TTL = timedelta(minutes=10)


class OIDCProvider:
    """
    OIDC provider configuration and token validation
    """

    def __init__(
        self,
        provider_url: str,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        scopes: str = "openid profile",
    ):
        self.provider_url = provider_url.rstrip("/")
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.scopes = scopes
        self._discovery_cache: Optional[Dict[str, Any]] = None
        self._jwks_cache: Optional[Dict[str, Any]] = None
        self._cache_time: Optional[datetime] = None

    async def get_discovery_document(self) -> Dict[str, Any]:
        """
        Fetch OIDC discovery document from provider
        Caches for 1 hour
        """
        if self._discovery_cache and self._cache_time:
            if utcNow() - self._cache_time < timedelta(hours=1):
                return self._discovery_cache

        discovery_url = f"{self.provider_url}/.well-known/openid-configuration"

        response = await http_get(discovery_url, timeout=10)
        response.raise_for_status()
        self._discovery_cache = response.json()
        self._cache_time = utcNow()
        return self._discovery_cache

    async def get_jwks(self) -> Dict[str, Any]:
        """
        Fetch JSON Web Key Set from provider
        Caches for 1 hour
        """
        if self._jwks_cache and self._cache_time:
            if utcNow() - self._cache_time < timedelta(hours=1):
                return self._jwks_cache

        discovery = await self.get_discovery_document()
        jwks_uri = discovery.get("jwks_uri")

        if not jwks_uri:
            raise ValueError("OIDC provider discovery document missing jwks_uri")

        response = await http_get(jwks_uri, timeout=10)
        response.raise_for_status()
        self._jwks_cache = response.json()
        return self._jwks_cache

    async def generate_authorization_url(self, state: Optional[str] = None) -> tuple[str, str]:
        """
        Generate OIDC authorization URL
        Returns tuple of (authorization_url, state)
        """
        if state is None:
            state = secrets.token_urlsafe(32)

        params = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": self.scopes,
            "state": state,
        }

        discovery = await self.get_discovery_document()
        authorization_endpoint = discovery.get("authorization_endpoint")

        if not authorization_endpoint:
            raise ValueError("OIDC provider discovery document missing authorization_endpoint")

        separator = "&" if "?" in authorization_endpoint else "?"
        authorization_url = f"{authorization_endpoint}{separator}{urlencode(params)}"

        return authorization_url, state

    async def exchange_code_for_tokens(self, code: str) -> Dict[str, Any]:
        """
        Exchange authorization code for tokens
        Returns dict with access_token, id_token, refresh_token, etc.
        """
        discovery = await self.get_discovery_document()
        token_endpoint = discovery.get("token_endpoint")

        if not token_endpoint:
            raise ValueError("OIDC provider discovery document missing token_endpoint")

        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.redirect_uri,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
        }

        response = await http_post(token_endpoint, data=data, timeout=10)
        response.raise_for_status()
        return response.json()

    async def verify_id_token(self, id_token: str) -> Optional[Dict[str, Any]]:
        """
        Verify and decode OIDC ID token
        Returns decoded token claims if valid, None otherwise
        """
        try:
            jwks = await self.get_jwks()
            discovery = await self.get_discovery_document()

            unverified_header = jwt.get_unverified_header(id_token)
            kid = unverified_header.get("kid")

            rsa_key = None
            for key in jwks.get("keys", []):
                if key.get("kid") == kid:
                    rsa_key = key
                    break

            if not rsa_key:
                return None

            payload = jwt.decode(
                id_token,
                rsa_key,
                algorithms=["RS256"],
                audience=self.client_id,
                issuer=discovery.get("issuer") or self.provider_url,
            )

            if payload.get("exp", 0) < utcNow().timestamp():
                return None

            return payload

        except JWTError:
            return None
        except Exception:
            return None

    async def get_userinfo(self, access_token: str) -> Optional[Dict[str, Any]]:
        """
        Fetch user info from OIDC provider using access token
        """
        try:
            discovery = await self.get_discovery_document()
            userinfo_endpoint = discovery.get("userinfo_endpoint")

            if not userinfo_endpoint:
                return None

            response = await http_get(
                userinfo_endpoint,
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=10,
            )
            response.raise_for_status()
            return response.json()

        except Exception:
            return None


def buildProvider(config: Dict[str, Any]) -> OIDCProvider:
    """An OIDCProvider from a stored provider config."""
    return OIDCProvider(
        provider_url=config["provider_url"],
        client_id=config["client_id"],
        client_secret=config.get("client_secret") or "",
        redirect_uri=config["redirect_uri"],
        scopes=config.get("scopes") or "openid profile",
    )


def providerConfigKey(providerId: int) -> str:
    return f"oidc_provider_{providerId}_config"


async def listProviderIds(conn: asyncpg.Connection) -> List[int]:
    """Ids of every stored provider config, in ascending order."""
    rows = await conn.fetch(
        "SELECT SUBSTRING(key FROM '^oidc_provider_([0-9]+)_config$') AS id FROM app_settings "
        "WHERE category = $1 AND key ~ '^oidc_provider_[0-9]+_config$'",
        OIDC_PROVIDER_CATEGORY,
    )
    return sorted(int(row["id"]) for row in rows)


async def loadProviderConfig(conn: asyncpg.Connection, providerId: int) -> Optional[Dict[str, Any]]:
    """
    A provider config with its client secret, decrypted. None when there is no such provider or
    the stored config cannot be decrypted with the current SECRET_KEY.
    """
    value = await getSecretSetting(conn, providerConfigKey(providerId))
    if not value:
        return None
    try:
        config = json.loads(value)
    except json.JSONDecodeError:
        return None
    return config if isinstance(config, dict) else None


async def saveProviderConfig(conn: asyncpg.Connection, providerId: int, config: Dict[str, Any]) -> None:
    """Store a provider config encrypted, client secret included, creating or replacing the row."""
    await conn.execute(
        """
        INSERT INTO app_settings (key, value, value_type, is_encrypted, category)
        VALUES ($1, $2, 'json', TRUE, $3)
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, is_encrypted = TRUE, updated_at = NOW()
        """,
        providerConfigKey(providerId),
        encrypt_value(json.dumps({**config, "id": providerId})),
        OIDC_PROVIDER_CATEGORY,
    )


async def saveAuthorizationState(
    conn: asyncpg.Connection, state: str, providerId: int, linkUserId: Optional[int] = None
) -> None:
    """
    Remember which provider an authorization request went to, and the signed-in user it links
    to when it was started from an account. States older than OIDC_STATE_TTL are pruned here.
    """
    await conn.execute(
        "DELETE FROM app_settings WHERE category = $1 AND updated_at < NOW() - $2::interval",
        OIDC_STATE_CATEGORY,
        OIDC_STATE_TTL,
    )
    await conn.execute(
        """
        INSERT INTO app_settings (key, value, value_type, category, is_encrypted)
        VALUES ($1, $2, 'json', $3, FALSE)
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
        """,
        f"oidc_state_{state}",
        json.dumps({"providerId": providerId, "linkUserId": linkUserId}),
        OIDC_STATE_CATEGORY,
    )


async def takeAuthorizationState(conn: asyncpg.Connection, state: str) -> Optional[Dict[str, Any]]:
    """
    The provider id and link user of a pending state, removing it so it is used once. None when
    the state is unknown or older than OIDC_STATE_TTL.
    """
    row = await conn.fetchrow(
        "DELETE FROM app_settings WHERE key = $1 AND category = $2 "
        "RETURNING value, updated_at > NOW() - $3::interval AS fresh",
        f"oidc_state_{state}",
        OIDC_STATE_CATEGORY,
        OIDC_STATE_TTL,
    )
    if not row or not row["fresh"]:
        return None
    try:
        stored = json.loads(row["value"])
        return {"providerId": int(stored["providerId"]), "linkUserId": stored.get("linkUserId")}
    except json.JSONDecodeError, KeyError, TypeError, ValueError:
        return None
