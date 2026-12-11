"""Stream link tokens: round trip, tampering, expiry, malformed input and the key file."""

import base64
import json
import os
import stat
import sys

import pytest

from app.core import stream_tokens
from app.core.stream_tokens import StreamTokenError, signStreamToken, streamKeyPath, verifyStreamToken


@pytest.fixture(autouse=True)
def secretsDir(tmp_path, monkeypatch):
    """Each test signs with a fresh key file in its own secrets directory."""
    monkeypatch.setenv("KINORA_SECRETS_DIR", str(tmp_path))
    stream_tokens._cachedKey.clear()
    yield tmp_path
    stream_tokens._cachedKey.clear()


def encodePart(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def test_a_signed_token_verifies_with_its_claims_and_expiry():
    token = signStreamToken({"uid": 7, "psid": "abc", "fid": 12}, ttlSeconds=60)
    claims = verifyStreamToken(token)
    assert claims["uid"] == 7 and claims["psid"] == "abc" and claims["fid"] == 12
    assert isinstance(claims["exp"], int)


def test_the_key_file_is_created_once_with_owner_only_access(secretsDir):
    signStreamToken({"a": 1}, 60)
    path = streamKeyPath()
    assert os.path.dirname(path) == str(secretsDir)
    with open(path, "rb") as keyFile:
        firstKey = keyFile.read()
    assert len(firstKey) == stream_tokens.STREAM_KEY_BYTES
    if sys.platform != "win32":
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    stream_tokens._cachedKey.clear()
    signStreamToken({"a": 1}, 60)
    with open(path, "rb") as keyFile:
        assert keyFile.read() == firstKey
    assert [name for name in os.listdir(secretsDir) if name.endswith(".tmp")] == []


def test_a_changed_payload_is_refused():
    token = signStreamToken({"uid": 7}, 60)
    body, signature = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    claims["uid"] = 8
    forged = encodePart(json.dumps(claims).encode()) + "." + signature
    with pytest.raises(StreamTokenError):
        verifyStreamToken(forged)


def test_a_changed_signature_is_refused():
    token = signStreamToken({"uid": 7}, 60)
    body, signature = token.split(".")
    flipped = ("A" if signature[0] != "A" else "B") + signature[1:]
    with pytest.raises(StreamTokenError):
        verifyStreamToken(f"{body}.{flipped}")


def test_a_token_signed_with_another_key_is_refused(tmp_path, monkeypatch):
    token = signStreamToken({"uid": 7}, 60)
    otherDir = tmp_path / "other"
    monkeypatch.setenv("KINORA_SECRETS_DIR", str(otherDir))
    with pytest.raises(StreamTokenError):
        verifyStreamToken(token)


def test_an_expired_token_is_refused():
    token = signStreamToken({"uid": 7}, ttlSeconds=-1)
    with pytest.raises(StreamTokenError, match="Expired"):
        verifyStreamToken(token)


@pytest.mark.parametrize(
    "token",
    [None, "", "no-dot", "a.b.c", ".sig", "body.", "bödy.sig", "!!!.???"],
)
def test_malformed_tokens_are_refused(token):
    with pytest.raises(StreamTokenError):
        verifyStreamToken(token)


def test_a_correctly_signed_body_that_is_not_claims_is_refused():
    body = encodePart(b"[1, 2, 3]")
    with pytest.raises(StreamTokenError, match="Malformed"):
        verifyStreamToken(f"{body}.{stream_tokens._signature(body)}")
    noExpiry = encodePart(json.dumps({"uid": 1}).encode())
    with pytest.raises(StreamTokenError, match="Malformed"):
        verifyStreamToken(f"{noExpiry}.{stream_tokens._signature(noExpiry)}")
