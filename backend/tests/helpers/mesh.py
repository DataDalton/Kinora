"""Mesh identities and address settings shared by the mesh tests."""

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.services.mesh.identity import Identity, publicKeyHex


def makeIdentity(name: str = "Node") -> Identity:
    """A fresh Ed25519 identity that exists only in this process."""
    key = Ed25519PrivateKey.generate()
    return Identity(publicKeyHex(key.public_key()), key, name)
