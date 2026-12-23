import asyncio
import base64
import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Optional, Union

import asyncpg
from cryptography.fernet import Fernet, InvalidToken
from jose import JWTError, jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import settings
from app.core.clock import utcNow

logger = logging.getLogger(__name__)

# Argon2id with the library's recommended parameters. Hashes record their own parameters,
# so hashes made with other settings still verify.
_passwordHasher = PasswordHasher()

# An Argon2 hash is slow and takes a lot of memory by design. A small pool of its own keeps it off
# the event loop and bounds how many run at once when many people sign in together.
_hashWorkers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="password-hash")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """True when the password matches the stored Argon2 hash."""
    try:
        return _passwordHasher.verify(hashed_password or "", plain_password)
    except VerifyMismatchError, VerificationError, InvalidHashError:
        return False


def get_password_hash(password: str) -> str:
    """An Argon2id hash of the password."""
    return _passwordHasher.hash(password)


async def checkPassword(plainPassword: str, hashedPassword: str) -> bool:
    """verify_password in a worker thread, for request handlers."""
    return await asyncio.get_running_loop().run_in_executor(
        _hashWorkers, verify_password, plainPassword, hashedPassword
    )


async def hashPassword(password: str) -> str:
    """get_password_hash in a worker thread, for request handlers."""
    return await asyncio.get_running_loop().run_in_executor(_hashWorkers, get_password_hash, password)


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """
    Create a JWT access token
    """
    to_encode = data.copy()

    if expires_delta:
        expire = utcNow() + expires_delta
    else:
        expire = utcNow() + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)

    to_encode.update({"exp": expire, "type": "access"})
    encoded_jwt = jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)

    return encoded_jwt


def create_refresh_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """
    Create a JWT refresh token
    """
    to_encode = data.copy()

    if expires_delta:
        expire = utcNow() + expires_delta
    else:
        expire = utcNow() + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)

    to_encode.update({"exp": expire, "type": "refresh"})
    encoded_jwt = jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)

    return encoded_jwt


def decode_token(token: str) -> Optional[dict]:
    """
    Decode and verify a JWT token
    """
    try:
        payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        return payload
    except JWTError:
        return None


def verify_token(token: str, token_type: str = "access") -> Union[dict, None]:
    """
    Verify a JWT token and check its type
    """
    payload = decode_token(token)

    if payload is None:
        return None

    if payload.get("type") != token_type:
        return None

    return payload


def cipherFor(secretKey: str) -> Fernet:
    """The Fernet cipher for secrets stored under a server's secret key, keyed by its SHA-256 digest."""
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secretKey.encode()).digest()))


def secretCipher() -> Fernet:
    """The cipher for this server's stored secrets."""
    return cipherFor(settings.SECRET_KEY)


def encrypt_value(value: str) -> str:
    """Encrypt a secret for storage."""
    return secretCipher().encrypt(value.encode()).decode()


def decrypt_value(encrypted_value: str) -> str:
    """Decrypt a stored secret. Raises InvalidToken when it was encrypted with another key."""
    return secretCipher().decrypt(encrypted_value.encode()).decode()


async def getSecretSetting(conn: asyncpg.Connection, key: str, envFallback: Optional[str] = None) -> Optional[str]:
    """
    A secret from app_settings, decrypted when stored encrypted, or envFallback when the
    setting is empty, missing or cannot be decrypted.
    """
    row = await conn.fetchrow("SELECT value, is_encrypted FROM app_settings WHERE key = $1", key)
    value = row["value"] if row else None
    if value and row["is_encrypted"]:
        try:
            value = decrypt_value(value)
        except InvalidToken, ValueError, TypeError:
            logger.warning(f"The stored {key} setting cannot be decrypted with the current SECRET_KEY")
            value = None
    return value or envFallback or None
