"""
The instance's mesh identity.

One Ed25519 key per instance signs every record it writes and identifies it to peers. The
key is generated the first time the mesh needs it and stored Fernet-encrypted in
mesh_settings. The public half, as 64 hex characters, is the instance's mesh id.

Mesh connections use TLS with a self-signed certificate for a separate ECDSA P-256 key, see
tlsFiles. The node makes a new key and certificate whenever it starts listening, and again from
time to time and when its public address changes, so a port probe sees a self-signed
certificate like any container's, with random generic names and a key that says nothing about
the mesh key. Peers prove their mesh keys inside the connection by signing its channel
binding, see protocol.
"""

import datetime
import os
import secrets
import tempfile
from dataclasses import dataclass
from typing import Optional, Tuple

import asyncpg
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.x509.oid import NameOID

from app.db import get_pool
from app.core.clock import utcNow

_RAW = serialization.Encoding.Raw
_RAW_PUBLIC = serialization.PublicFormat.Raw
_RAW_PRIVATE = serialization.PrivateFormat.Raw


@dataclass(frozen=True)
class Identity:
    publicKey: str
    privateKey: Ed25519PrivateKey
    displayName: Optional[str]

    def sign(self, message: bytes) -> bytes:
        return self.privateKey.sign(message)


def publicKeyHex(key: Ed25519PublicKey) -> str:
    return key.public_bytes(_RAW, _RAW_PUBLIC).hex()


_IDENTITY_SQL = "SELECT public_key, private_key, display_name FROM mesh_settings WHERE id = 1"


def _identityFrom(row: Optional[asyncpg.Record]) -> Optional[Identity]:
    """The stored identity, or None when no key was made yet."""
    from app.core.security import decrypt_value

    if not row or not row["private_key"]:
        return None
    privateKey = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(decrypt_value(row["private_key"])))
    return Identity(publicKeyHex(privateKey.public_key()), privateKey, row["display_name"])


async def loadIdentity(create: bool = True, conn: Optional[asyncpg.Connection] = None) -> Optional[Identity]:
    """
    The instance identity, generated and stored on first use when create is true. A caller that
    holds a connection passes it, so loading never takes a second one from the pool.
    """
    if conn is None:
        pool = await get_pool()
        async with pool.acquire() as own:
            return await loadIdentity(create, own)
    identity = _identityFrom(await conn.fetchrow(_IDENTITY_SQL))
    if identity is not None or not create:
        return identity
    return await _createIdentity(conn)


async def _createIdentity(conn: asyncpg.Connection) -> Identity:
    """Generate and store the instance key, or return the one another caller stored first."""
    from app.core.security import encrypt_value

    async with conn.transaction():
        row = await conn.fetchrow(f"{_IDENTITY_SQL} FOR UPDATE")
        identity = _identityFrom(row)
        if identity is not None:
            return identity
        privateKey = Ed25519PrivateKey.generate()
        publicKey = publicKeyHex(privateKey.public_key())
        await conn.execute(
            "UPDATE mesh_settings SET public_key = $1, private_key = $2, updated_at = (NOW() AT TIME ZONE 'UTC') WHERE id = 1",
            publicKey,
            encrypt_value(privateKey.private_bytes(_RAW, _RAW_PRIVATE, serialization.NoEncryption()).hex()),
        )
        return Identity(publicKey, privateKey, row["display_name"] if row else None)


# Validity of each certificate, and the most it is backdated by, in days. A year matches
# common self-signed certificates.
CERTIFICATE_DAYS = 365
CERTIFICATE_MAX_BACKDATE_DAYS = 30


def randomSubject() -> str:
    """A generic certificate common name, twelve hex characters like a container hostname."""
    return secrets.token_hex(6)


def tlsFiles(directory: Optional[str] = None) -> Tuple[str, str, bytes]:
    """
    Make a new ECDSA P-256 key and a self-signed TLS certificate for it, write both and return
    the two paths with the certificate in DER form, which the server hashes for the channel
    binding. The key is never the mesh key and is not kept anywhere else. The common name is
    random and the start date backdated by a random amount, so two certificates share nothing.
    The ssl module loads certificates only from files, so they go in a private temporary
    directory that only this process can read, which the caller removes once they are loaded.
    """
    tlsKey = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, randomSubject())])
    start = utcNow() - datetime.timedelta(seconds=secrets.randbelow(CERTIFICATE_MAX_BACKDATE_DAYS * 86400))
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(tlsKey.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(start)
        .not_valid_after(start + datetime.timedelta(days=CERTIFICATE_DAYS))
        .sign(tlsKey, hashes.SHA256())
    )
    target = directory or tempfile.mkdtemp(prefix="kinora-mesh-")
    os.chmod(target, 0o700)
    certPath = os.path.join(target, "mesh.crt")
    keyPath = os.path.join(target, "mesh.key")
    with open(certPath, "wb") as f:
        f.write(certificate.public_bytes(serialization.Encoding.PEM))
    descriptor = os.open(keyPath, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as f:
        f.write(
            tlsKey.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )
    return certPath, keyPath, certificate.public_bytes(serialization.Encoding.DER)
