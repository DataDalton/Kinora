"""
Signed tokens for stream links.

A token is base64url(JSON claims) and base64url(HMAC-SHA256 of that text) joined by a dot, with
the expiry time in the exp claim. The key is a random file in the secrets directory created on
first use, so the stream service can verify tokens with only that file, without the database or
the JWT secret.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any, Dict, Optional

STREAM_KEY_FILE = "stream_signing_key"
STREAM_KEY_BYTES = 32

_cachedKey: Dict[str, bytes] = {}


class StreamTokenError(Exception):
    """A stream token with a bad signature, a malformed body or a passed expiry."""


def streamKeyPath() -> str:
    """The path of the signing key file inside KINORA_SECRETS_DIR."""
    return os.path.join(os.getenv("KINORA_SECRETS_DIR", "."), STREAM_KEY_FILE)


def _readOrCreateKey(path: str) -> bytes:
    """
    The key stored at path, created with mode 0600 when absent. The key is written to a private
    temporary file first and then hard linked into place, which fails when the file exists. When
    two processes start together, one key wins and both read it.
    """
    try:
        with open(path, "rb") as keyFile:
            key = keyFile.read()
        if len(key) == STREAM_KEY_BYTES:
            return key
        raise StreamTokenError(f"The stream signing key at {path} has the wrong length")
    except FileNotFoundError:
        pass

    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    key = secrets.token_bytes(STREAM_KEY_BYTES)
    temporaryPath = f"{path}.{secrets.token_hex(8)}.tmp"
    descriptor = os.open(temporaryPath, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(descriptor, "wb") as keyFile:
            keyFile.write(key)
        try:
            os.link(temporaryPath, path)
        except FileExistsError:
            return _readOrCreateKey(path)
    finally:
        os.unlink(temporaryPath)
    return key


def streamSigningKey() -> bytes:
    """The signing key, read once per process and key path."""
    path = streamKeyPath()
    key = _cachedKey.get(path)
    if key is None:
        key = _readOrCreateKey(path)
        _cachedKey[path] = key
    return key


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _signature(body: str) -> str:
    return _encode(hmac.new(streamSigningKey(), body.encode("ascii"), hashlib.sha256).digest())


def signStreamToken(claims: Dict[str, Any], ttlSeconds: int) -> str:
    """A token carrying the claims, valid for ttlSeconds from now."""
    return signStreamTokenUntil(claims, int(time.time()) + int(ttlSeconds))


def signStreamTokenUntil(claims: Dict[str, Any], expiresAt: int) -> str:
    """A token carrying the claims, valid until the epoch second expiresAt. Equal claims and expiry give an equal token."""
    payload = dict(claims)
    payload["exp"] = int(expiresAt)
    body = _encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    return f"{body}.{_signature(body)}"


def verifyStreamToken(token: Optional[str], allowExpired: bool = False) -> Dict[str, Any]:
    """
    The claims of a valid token. Raises StreamTokenError on a bad signature, malformed input or
    expiry. allowExpired accepts a passed expiry, for tokens whose holder renews them.
    """
    if not isinstance(token, str) or token.count(".") != 1:
        raise StreamTokenError("Malformed stream token")
    body, signature = token.split(".")
    if not body or not signature:
        raise StreamTokenError("Malformed stream token")
    try:
        body.encode("ascii")
        signature.encode("ascii")
    except UnicodeEncodeError:
        raise StreamTokenError("Malformed stream token")

    if not hmac.compare_digest(_signature(body), signature):
        raise StreamTokenError("Bad stream token signature")

    try:
        claims = json.loads(_decode(body))
    except ValueError:
        raise StreamTokenError("Malformed stream token")
    if not isinstance(claims, dict) or not isinstance(claims.get("exp"), int):
        raise StreamTokenError("Malformed stream token")
    if claims["exp"] <= time.time() and not allowExpired:
        raise StreamTokenError("Expired stream token")
    return claims
