"""
The encrypted backup file an administrator downloads.

The file is a magic line, one JSON header line, and the backup zip encrypted in chunks with
AES-256-GCM under a key derived from the password with Argon2id. Each chunk's nonce holds its
position and whether it is the last one, and the header is authenticated with every chunk, so a
file that was changed, reordered or cut short is refused. Both directions work through the file
one chunk at a time, so its size never has to fit in memory.
"""

import base64
import json
import os
from typing import Any, BinaryIO, Dict

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from app.core.clock import utcNowIso

MAGIC = b"KINORA-BACKUP\n"
VERSION = 1
FILE_SUFFIX = ".kinora"

CHUNK_BYTES = 1024 * 1024
TAG_BYTES = 16
NONCE_PREFIX_BYTES = 7
# The longest header line read before a file is refused.
MAX_HEADER_BYTES = 4096

ARGON2_MEMORY_KIB = 64 * 1024
ARGON2_ITERATIONS = 3
ARGON2_LANES = 4

WRONG_PASSWORD = "The password is wrong or the backup file is damaged"
NOT_A_BACKUP = "That is not a Kinora backup file"


class BackupFileError(Exception):
    """The file cannot be read. The message is safe to show an administrator."""


def _deriveKey(password: str, salt: bytes) -> bytes:
    return Argon2id(
        salt=salt, length=32, iterations=ARGON2_ITERATIONS, lanes=ARGON2_LANES, memory_cost=ARGON2_MEMORY_KIB
    ).derive(password.encode("utf-8"))


def _nonce(prefix: bytes, index: int, last: bool) -> bytes:
    return prefix + index.to_bytes(4, "big") + (b"\x01" if last else b"\x00")


def encryptFile(sourcePath: str, targetPath: str, password: str) -> None:
    """Write the encrypted form of a file."""
    salt = os.urandom(16)
    prefix = os.urandom(NONCE_PREFIX_BYTES)
    header = {
        "version": VERSION,
        "made": utcNowIso(),
        "salt": base64.b64encode(salt).decode(),
        "nonce": base64.b64encode(prefix).decode(),
    }
    headerLine = json.dumps(header, sort_keys=True).encode("utf-8") + b"\n"
    cipher = AESGCM(_deriveKey(password, salt))
    with open(sourcePath, "rb") as source, open(targetPath, "wb") as target:
        target.write(MAGIC)
        target.write(headerLine)
        chunk = source.read(CHUNK_BYTES)
        index = 0
        while True:
            following = source.read(CHUNK_BYTES)
            last = not following
            target.write(cipher.encrypt(_nonce(prefix, index, last), chunk, headerLine))
            if last:
                return
            chunk = following
            index += 1


def _readHeader(source: BinaryIO) -> tuple[bytes, Dict[str, Any]]:
    if source.read(len(MAGIC)) != MAGIC:
        raise BackupFileError(NOT_A_BACKUP)
    headerLine = source.readline(MAX_HEADER_BYTES)
    try:
        header = json.loads(headerLine)
        version = header["version"]
        parts = {
            "salt": base64.b64decode(header["salt"], validate=True),
            "nonce": base64.b64decode(header["nonce"], validate=True),
        }
    except (ValueError, KeyError, TypeError) as e:
        raise BackupFileError(NOT_A_BACKUP) from e
    if version != VERSION:
        raise BackupFileError("The backup was made by a newer Kinora. Update this server first")
    if len(parts["salt"]) != 16 or len(parts["nonce"]) != NONCE_PREFIX_BYTES:
        raise BackupFileError(NOT_A_BACKUP)
    return headerLine, parts


def decryptFile(source: BinaryIO, targetPath: str, password: str) -> None:
    """Write the decrypted form of an encrypted backup. Raises BackupFileError when it cannot be opened."""
    headerLine, parts = _readHeader(source)
    cipher = AESGCM(_deriveKey(password, parts["salt"]))
    size = CHUNK_BYTES + TAG_BYTES
    with open(targetPath, "wb") as target:
        chunk = source.read(size)
        index = 0
        while True:
            following = source.read(size)
            last = not following
            try:
                target.write(cipher.decrypt(_nonce(parts["nonce"], index, last), chunk, headerLine))
            except (InvalidTag, ValueError) as e:
                raise BackupFileError(WRONG_PASSWORD) from e
            if last:
                return
            chunk = following
            index += 1
