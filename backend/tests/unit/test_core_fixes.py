"""The shared clock, password hashing on argon2-cffi, and the site passkeys are bound to."""

from datetime import datetime, timezone

import pytest
from argon2 import PasswordHasher
from starlette.requests import Request

from app.core import clock
from app.core.passkeys import passkeySite
from app.core.security import get_password_hash, verify_password


def test_utc_now_is_aware_and_utc():
    now = clock.utcNow()
    assert now.tzinfo is timezone.utc


def test_utc_now_naive_has_no_offset_and_matches_utc():
    naive = clock.utcNowNaive()
    assert naive.tzinfo is None
    assert abs((naive.replace(tzinfo=timezone.utc) - clock.utcNow()).total_seconds()) < 5


def test_utc_now_iso_ends_in_z_and_parses_as_utc():
    text = clock.utcNowIso()
    assert text.endswith("Z") and "+00:00" not in text
    assert datetime.fromisoformat(text).tzinfo == timezone.utc


def test_a_password_hash_verifies_only_its_own_password():
    stored = get_password_hash("correct horse")
    assert stored.startswith("$argon2id$")
    assert verify_password("correct horse", stored)
    assert not verify_password("wrong horse", stored)


@pytest.mark.parametrize("stored", ["", "not-a-hash", "$argon2id$v=19$broken"])
def test_a_broken_hash_never_verifies(stored):
    assert verify_password("anything", stored) is False


def test_hashes_made_with_other_parameters_still_verify():
    # The parameters passlib used, so passwords saved before the switch keep working.
    stored = PasswordHasher(time_cost=2, memory_cost=102400, parallelism=8).hash("saved before")
    assert verify_password("saved before", stored)


def _request(headers, scheme="http", host="backend:8000"):
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request(
        {"type": "http", "scheme": scheme, "server": (host.split(":")[0], 8000), "path": "/", "headers": raw}
    )


@pytest.mark.parametrize(
    "headers, expected",
    [
        ({"origin": "https://media.example.com"}, ("media.example.com", "https://media.example.com")),
        ({"origin": "https://localhost/"}, ("localhost", "https://localhost")),
        ({"x-forwarded-proto": "https", "x-forwarded-host": "kinora.lan"}, ("kinora.lan", "https://kinora.lan")),
        ({"host": "192.168.1.20:3000"}, ("192.168.1.20", "http://192.168.1.20:3000")),
    ],
)
def test_passkeys_bind_to_the_address_the_browser_used(headers, expected):
    assert passkeySite(_request(headers)) == expected
