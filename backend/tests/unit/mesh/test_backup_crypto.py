"""The encrypted settings backup without a database: the envelope round trip, refusals, secret scrubbing,
merging, the tables it covers and how many members hold it."""

import datetime
import json

import pytest

from app.services.mesh import backup, records
from tests.helpers.mesh import makeIdentity

PASSWORD = "correct horse battery staple"
PAYLOAD = {"tables": {"app_settings": [{"key": "theme", "value": "dark"}]}, "note": "café"}


@pytest.fixture(scope="module")
def ownerKey():
    return makeIdentity("Owner").publicKey


@pytest.fixture(scope="module")
def sealed(ownerKey):
    return backup.encrypt(PAYLOAD, ownerKey, PASSWORD, serial=1234)


def test_round_trip_returns_the_payload_and_header(sealed, ownerKey):
    header, payload = backup.decrypt(sealed, PASSWORD)
    assert payload == PAYLOAD
    assert header["owner"] == ownerKey and header["serial"] == 1234
    assert header["format"] == backup.FORMAT and header["version"] == backup.VERSION
    assert header["cipher"]["name"] == "aes-256-gcm"


def test_the_backup_text_is_canonical_and_hides_the_payload(sealed):
    assert records.canonical(json.loads(sealed)) == sealed
    assert "theme" not in sealed and "dark" not in sealed


def test_two_backups_of_one_payload_differ(ownerKey, sealed):
    assert backup.encrypt(PAYLOAD, ownerKey, PASSWORD, serial=1234) != sealed


def test_a_short_password_is_refused(ownerKey):
    with pytest.raises(backup.BackupError):
        backup.encrypt(PAYLOAD, ownerKey, "x" * (backup.MIN_PASSWORD_LENGTH - 1))


def test_a_wrong_password_is_refused(sealed):
    with pytest.raises(backup.BackupError, match="password is wrong"):
        backup.decrypt(sealed, PASSWORD + "!")


def test_a_changed_header_is_refused(sealed):
    envelope = json.loads(sealed)
    envelope["serial"] = 9999
    with pytest.raises(backup.BackupError, match="password is wrong or the backup was changed"):
        backup.decrypt(records.canonical(envelope), PASSWORD)


def test_a_changed_ciphertext_is_refused(sealed):
    envelope = json.loads(sealed)
    text = envelope["ciphertext"]
    envelope["ciphertext"] = ("B" if text[0] != "B" else "C") + text[1:]
    with pytest.raises(backup.BackupError):
        backup.decrypt(records.canonical(envelope), PASSWORD)


@pytest.mark.parametrize(
    "change",
    [
        lambda e: {**e, "format": "something-else"},
        lambda e: {**e, "version": backup.VERSION + 1},
        lambda e: {**e, "extra": 1},
        lambda e: {k: v for k, v in e.items() if k != "made"},
        lambda e: {**e, "owner": "not-a-key"},
        lambda e: {**e, "cipher": {**e["cipher"], "name": "aes-128-cbc"}},
    ],
    ids=["format", "version", "extra field", "missing field", "owner", "cipher"],
)
def test_a_damaged_header_is_refused(sealed, change):
    with pytest.raises(backup.BackupError):
        backup.readHeader(records.canonical(change(json.loads(sealed))))


@pytest.mark.parametrize("text", [None, "", "not json", "[]", "x" * 10])
def test_text_that_is_not_a_backup_is_refused(text):
    with pytest.raises(backup.BackupError):
        backup.readHeader(text)


def test_scrub_drops_secret_fields_and_urls_with_secrets():
    value = {
        "api_key": "x",
        "Password": "y",
        "nested": {"token": "z", "min_size": 3},
        "feed": "https://example.invalid/rss?passkey=abc",
        "site": "https://example.invalid/rss?page=2",
        "list": [{"secret": 1, "keep": 2}],
    }
    assert backup.scrub(value) == {
        "nested": {"min_size": 3},
        "site": "https://example.invalid/rss?page=2",
        "list": [{"keep": 2}],
    }


def test_deep_merge_keeps_fields_the_backup_left_out():
    current = {"api_key": "kept", "options": {"a": 1, "b": 2}, "plain": 1}
    incoming = {"options": {"b": 3}, "plain": 5}
    assert backup.deepMerge(current, incoming) == {"api_key": "kept", "options": {"a": 1, "b": 3}, "plain": 5}
    assert backup.deepMerge({"a": 1}, [1, 2]) == [1, 2]


def test_transcoding_profiles_and_rules_are_backed_up_by_name():
    tables = {spec.table: spec for spec in backup.BACKUP_TABLES}
    assert "transcoding_profiles" in tables and "transcoding_rules" in tables
    assert tables["transcoding_profiles"].keys == ("name",)
    rule = tables["transcoding_rules"]
    assert rule.keys == ("name",)
    assert rule.refs == (("profile_id", "transcoding_profiles", "name", "profile_name"),)
    order = [spec.table for spec in backup.BACKUP_TABLES]
    assert order.index("transcoding_profiles") < order.index("transcoding_rules")


def test_a_rule_row_keeps_its_secret_scrub():
    rule = {spec.table: spec for spec in backup.BACKUP_TABLES}["transcoding_rules"]
    row = backup.scrubRow(
        rule,
        {"id": 4, "name": "r", "conditions": {"api_key": "x", "min_size": 3}, "profile_id": 2, "created_at": "x"},
    )
    assert row == {"name": "r", "conditions": {"min_size": 3}, "profile_id": 2}


@pytest.mark.parametrize("available, copies", [(0, 1), (1, 1), (2, 2), (3, 3), (4, 3), (8, 3), (50, 3)])
def test_copy_count_follows_the_holders_available(available, copies):
    assert backup.copiesFor(available) == copies


def test_copy_count_never_passes_the_column_maximum():
    assert backup.COPIES_MAX == 8
    assert all(backup.copiesFor(n) <= backup.COPIES_MAX for n in range(100))


def test_placement_uses_the_automatic_copy_count():
    now = datetime.datetime(2026, 11, 28)
    assert backup.choosePuts(5, backup.copiesFor(2), ["a", "b"], {}, now) == ["a", "b"]
    assert len(backup.choosePuts(5, backup.copiesFor(6), list("abcdef"), {}, now)) == 3


def test_placement_counts_confirmed_and_in_flight_copies_and_skips_refusals():
    now = datetime.datetime(2026, 11, 28)
    placed = {
        "a": {"serial": 5, "confirmed_at": now, "sent_at": now, "refused_at": None},
        "b": {"serial": 5, "confirmed_at": None, "sent_at": now, "refused_at": None},
        "c": {"serial": 4, "confirmed_at": now, "sent_at": now, "refused_at": None},
        "d": {"serial": 5, "confirmed_at": None, "sent_at": None, "refused_at": now},
    }
    assert backup.choosePuts(5, 3, list("abcde"), placed, now) == ["c"], "an older holder replaces its copy first"
    stale = now + datetime.timedelta(days=backup.REFRESH_DAYS)
    assert "a" in backup.choosePuts(5, 3, list("abcde"), placed, stale), "an old confirmed copy is refreshed"


def test_stale_holders_are_asked_to_delete_only_once_enough_confirmed():
    now = datetime.datetime(2026, 11, 28)
    placed = {
        "a": {"serial": 5, "confirmed_at": now},
        "b": {"serial": 4, "confirmed_at": now},
    }
    assert backup.staleHolders(5, 2, placed) == []
    assert backup.staleHolders(5, 1, placed) == ["b"]
