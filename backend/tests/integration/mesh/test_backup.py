"""The encrypted settings backup held by mesh members.

Covers the backup.hold record and the bput, bheld, bget, bdrop and bblob messages, encryption
round trips and refusals, scrubbing secrets from the export, preview and restore against the
session database, creating backups, placement of copies among holders, the holding switches,
holding members' backups, and fetching this instance's own backup back.
"""

import datetime
import json
import secrets

import pytest

from app.services.mesh import backup, membership, protocol, records, reports, serve
from app.services.mesh.protocol import ProtocolError
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.serveSupport import build, meshWorld, refusal, store  # noqa: F401

PASSWORD = "correct horse battery staple"
WRONG = "The password is wrong or the backup was changed"
BACKUP_ERRORS = (records.RecordError, ProtocolError, backup.BackupError)


def backupRefusal(fn):
    return refusal(fn, BACKUP_ERRORS)


# Records and messages


def test_backup_hold_record():
    owner = makeIdentity("Alpha")
    uid = secrets.token_hex(16)
    record = build(owner, uid, "backup.hold", {"holding": True})
    assert records.parse(record.payload, record.signature).body == {"holding": True}
    assert build(owner, uid, "backup.hold", {"holding": True, "room": 5}).body == {"holding": True}
    assert backupRefusal(lambda: build(owner, uid, "backup.hold", {"holding": "yes"})) is not None
    assert records.KINDS["backup.hold"].lifetimeSeconds == 7 * 86400
    assert "backup.hold" in records.BACKUP_KINDS and "backup.hold" not in records.TORRENT_KINDS


@pytest.mark.parametrize(
    "message, valid",
    [
        ({"t": "bput", "v": 5, "blob": "abc"}, True),
        ({"t": "bput", "v": 5, "blob": ""}, False),
        ({"t": "bput", "v": 5, "blob": "a" * (protocol.BACKUP_MAX_BLOB + 1)}, False),
        ({"t": "bput", "v": 0, "blob": "a"}, False),
        ({"t": "bheld", "v": 5, "held": False, "reason": "no room"}, True),
        ({"t": "bget"}, True),
        ({"t": "bdrop"}, True),
        ({"t": "bblob", "v": None, "blob": None}, True),
        ({"t": "bblob", "v": 5, "blob": None}, False),
    ],
)
def test_backup_messages(message, valid):
    assert (backupRefusal(lambda: protocol.validateMessage(message)) is None) is valid


def test_backup_message_extras_and_frame_size():
    assert protocol.validateMessage({"t": "bget", "key": "x"}) == {"t": "bget"}
    frame = protocol.encodeFrame({"t": "bput", "v": 5, "blob": "a" * protocol.BACKUP_MAX_BLOB})
    assert len(frame) < protocol.MAX_FRAME_BYTES, "a full size bput fits the frame limit"


# Encryption


def test_encryption_round_trip_and_refusals():
    owner = makeIdentity("Alpha")
    payload = {"tables": {"app_settings": [{"key": "zqbk_marker", "value": "plainmarkervalue"}]}, "identity": None}
    text = backup.encrypt(payload, owner.publicKey, PASSWORD, serial=77)
    header = backup.readHeader(text)
    assert header["owner"] == owner.publicKey and header["serial"] == 77 and header["kdf"]["name"] == "argon2id"
    assert "plainmarkervalue" not in text and "zqbk_marker" not in text
    envelope, back = backup.decrypt(text, PASSWORD)
    assert back == payload and envelope["serial"] == 77
    assert backupRefusal(lambda: backup.decrypt(text, "wrong password entirely")) == WRONG

    changed = json.loads(text)
    changed["serial"] = 78
    assert backupRefusal(lambda: backup.decrypt(records.canonical(changed), PASSWORD)) == WRONG, "a changed header"
    changed = json.loads(text)
    raw = bytearray(backup.keys._unb64(changed["ciphertext"]))
    raw[0] ^= 1
    changed["ciphertext"] = backup.keys._b64(bytes(raw))
    assert backupRefusal(lambda: backup.decrypt(records.canonical(changed), PASSWORD)) is not None
    assert backupRefusal(lambda: backup.encrypt(payload, owner.publicKey, "short")) is not None, "a short password"
    assert backupRefusal(lambda: backup.readHeader('{"format": "other"}')) is not None
    assert backupRefusal(lambda: backup.readHeader("x" * (protocol.BACKUP_MAX_BLOB + 1))) is not None
    hostile = json.loads(text)
    hostile["kdf"]["memory_kib"] = 1 << 30
    assert backupRefusal(lambda: backup.decrypt(records.canonical(hostile), PASSWORD)) is not None


def test_scrubbing_secrets():
    spec = next(s for s in backup.BACKUP_TABLES if s.table == "download_clients")
    automation = {
        "gluetun_api_key": "G",
        "dl_limit_kbps": 5,
        "nested": {"token": "T", "keep": 1},
        "feed": "http://x/rss?passkey=1",
        "plain": "http://x/rss?cat=2",
    }
    row = backup.scrubRow(
        spec, {"id": 3, "name": "c", "encrypted_password": "cipher", "automation_settings": automation}
    )
    assert "encrypted_password" not in row and "id" not in row
    assert row["automation_settings"] == {"dl_limit_kbps": 5, "nested": {"keep": 1}, "plain": "http://x/rss?cat=2"}
    appSpec = next(s for s in backup.BACKUP_TABLES if s.table == "app_settings")
    assert backup.scrubRow(appSpec, {"key": "opensubtitles_api_key", "value": "x"}) is None
    merged = backup.deepMerge({"a": 1, "k": {"token": "T", "x": 1}}, {"a": 2, "k": {"x": 3}})
    assert merged == {"a": 2, "k": {"token": "T", "x": 3}}, "deep merge keeps fields the backup left out"


# Preview and restore


SECRETS = ("secret1", "secret2", "pw-cipher", '"G"', "apikey")


async def test_preview_and_restore(meshWorld):
    conn, owner = meshWorld.conn, meshWorld.owner
    await conn.execute(
        "INSERT INTO app_settings (key, value, value_type, is_encrypted, category) VALUES "
        "('zqbk_plain', 'one', 'string', FALSE, 'system'), ('zqbk_token', 'secret1', 'string', FALSE, 'system'), "
        "('zqbk_enc', 'secret2', 'string', TRUE, 'system')"
    )
    await conn.execute(
        "INSERT INTO trusted_uploaders (display_name, ext_name, leetx_name, is_default, enabled) "
        "VALUES ('zqbk uploader', 'zq', 'zq', FALSE, TRUE)"
    )
    await conn.execute(
        "INSERT INTO download_clients (name, client_type, host, port, encrypted_password, use_ssl, is_enabled, "
        "is_default, test_status, allow_profile_seed_override, automation_settings) VALUES ('zqbk client', "
        "'qbittorrent', 'h1', 8080, 'pw-cipher', FALSE, FALSE, FALSE, 'untested', FALSE, $1::text::jsonb)",
        json.dumps({"gluetun_api_key": "G", "dl_limit_kbps": 5, "gluetun_url": "http://g/?apikey=1"}),
    )
    tables = await backup.collectSettings(conn)
    dumped = json.dumps(tables)
    assert [s for s in SECRETS if s in dumped] == [], "the export holds no secret value"
    assert "zqbk_plain" in dumped and "zqbk uploader" in dumped and "zqbk client" in dumped
    assert set(tables) == {s.table for s in backup.BACKUP_TABLES}
    mesh = tables["mesh_settings"][0]
    assert not {"enabled", "public_key", "private_key", "display_name", "backup_store"} & set(mesh)
    assert "share_malware" in mesh
    text = backup.encrypt({"tables": tables, "identity": None}, owner.publicKey, PASSWORD)

    await conn.execute("UPDATE app_settings SET value = 'two' WHERE key = 'zqbk_plain'")
    await conn.execute("DELETE FROM trusted_uploaders WHERE display_name = 'zqbk uploader'")
    await conn.execute(
        "UPDATE download_clients SET host = 'h2', automation_settings = automation_settings || "
        "'{\"dl_limit_kbps\": 9}'::jsonb WHERE name = 'zqbk client'"
    )
    await conn.execute(
        "INSERT INTO app_settings (key, value, value_type, is_encrypted, category) "
        "VALUES ('zqbk_local', 'here', 'string', FALSE, 'system')"
    )

    with pytest.raises(backup.BackupError):
        await backup.preview(conn, text, "not the right password")
    assert await conn.fetchval("SELECT value FROM app_settings WHERE key = 'zqbk_plain'") == "two"

    shown = await backup.preview(conn, text, PASSWORD)
    plan = {t["table"]: t for t in shown["plan"]["tables"]}
    appChanged = {tuple(c["key"]): c for c in plan["app_settings"]["changed"]}
    assert appChanged[("zqbk_plain",)]["values"] == {"value": "one"}
    assert appChanged[("zqbk_plain",)]["before"] == {"value": "two"}
    assert any(a["key"] == ["zqbk uploader"] for a in plan["trusted_uploaders"]["added"])
    clientChange = next(c for c in plan["download_clients"]["changed"] if c["key"] == ["zqbk client"])
    assert set(clientChange["values"]) == {"host", "automation_settings"}
    assert all(s not in json.dumps(shown) for s in SECRETS[:4]), "the preview never names a secret"
    assert shown["left_out"] == backup.LEFT_OUT
    assert await conn.fetchval("SELECT host FROM download_clients WHERE name = 'zqbk client'") == "h2", "no writes"

    with pytest.raises(backup.BackupError, match="Preview"):
        await backup.restore(conn, text, PASSWORD, "0" * 64)

    done = await backup.restore(conn, text, PASSWORD, shown["digest"])
    assert done["added"] >= 1 and done["changed"] >= 2 and not done["skipped"], str(done)
    client = await conn.fetchrow(
        "SELECT host, encrypted_password, automation_settings::text AS a FROM download_clients "
        "WHERE name = 'zqbk client'"
    )
    assert client["host"] == "h1"
    assert client["encrypted_password"] == "pw-cipher", "the password the backup never held stays"
    assert json.loads(client["a"]) == {"gluetun_api_key": "G", "dl_limit_kbps": 5, "gluetun_url": "http://g/?apikey=1"}
    assert await conn.fetchval("SELECT value FROM app_settings WHERE key = 'zqbk_plain'") == "one"
    assert await conn.fetchval("SELECT enabled FROM trusted_uploaders WHERE display_name = 'zqbk uploader'") is True
    assert await conn.fetchval("SELECT value FROM app_settings WHERE key = 'zqbk_local'") == "here", "nothing deleted"
    assert await conn.fetchval("SELECT COUNT(*) FROM app_settings WHERE key IN ('zqbk_token', 'zqbk_enc')") == 2
    with pytest.raises(backup.BackupError):
        await backup.restore(conn, text, PASSWORD, shown["digest"])
    after = await backup.preview(conn, text, PASSWORD)
    assert [t["table"] for t in after["plan"]["tables"] if t["added"] or t["changed"]] == []
    assert "identity" not in after["plan"]


async def test_a_mesh_key_is_not_installed_on_an_instance_in_a_mesh(meshWorld):
    conn = meshWorld.conn
    other = makeIdentity("Other")
    payload = await backup.keys.backupPayload(conn, other)
    text = backup.encrypt({"tables": {}, "identity": payload}, other.publicKey, PASSWORD)
    opened = await backup.importBackup(conn, text, PASSWORD)
    step = opened["identity"]
    assert step and step["applies"] is False and "belongs to a mesh" in step["reason"]
    assert opened["installed"] is None


async def test_creating_backups(meshWorld, monkeypatch):
    conn, owner = meshWorld.conn, meshWorld.owner
    made = await backup.createBackup(conn, owner, PASSWORD)
    own = await backup.ownBackup(conn)
    assert own is not None and own["serial"] == made["serial"]
    assert backup.readHeader(own["blob"])["owner"] == owner.publicKey
    assert made["includes_key"] is False and backup.decrypt(own["blob"], PASSWORD)[1]["identity"] is None
    await conn.execute("UPDATE mesh_settings SET backup_include_key = TRUE WHERE id = 1")
    made2 = await backup.createBackup(conn, owner, PASSWORD)
    own2 = await backup.ownBackup(conn)
    assert made2["serial"] >= made["serial"] and await conn.fetchval("SELECT COUNT(*) FROM mesh_backup_own") == 1
    assert backup.decrypt(own2["blob"], PASSWORD)[1]["identity"]["private_key"], "the key backup is carried"
    await conn.execute("UPDATE mesh_settings SET backup_include_key = FALSE WHERE id = 1")
    monkeypatch.setattr(protocol, "BACKUP_MAX_BLOB", 100)
    with pytest.raises(backup.BackupError, match="too large"):
        await backup.createBackup(conn, owner, PASSWORD)


# Placement


NOW = datetime.datetime(2026, 11, 26, 12, 0, 0)


def ago(seconds):
    return NOW - datetime.timedelta(seconds=seconds)


def test_choosing_holders_for_copies():
    candidates = ["k1", "k2", "k3"]
    assert backup.choosePuts(9, 2, candidates, {}, NOW) == ["k1", "k2"], "key order with no placement"
    older = {"k3": {"serial": 4, "sent_at": ago(86400), "confirmed_at": ago(86400), "refused_at": None}}
    picks = backup.choosePuts(9, 2, candidates, older, NOW)
    assert picks[0] == "k3" and len(picks) == 2, "a holder of an older version is preferred"
    waiting = {"k1": {"serial": 9, "sent_at": ago(10), "confirmed_at": None, "refused_at": None}}
    assert backup.choosePuts(9, 2, candidates, waiting, NOW) == ["k2"], "a put waiting for its answer counts"
    confirmed = {
        "k1": {"serial": 9, "sent_at": ago(10), "confirmed_at": ago(10), "refused_at": None},
        "k2": {"serial": 9, "sent_at": ago(10), "confirmed_at": ago(10), "refused_at": None},
    }
    assert backup.choosePuts(9, 2, candidates, confirmed, NOW) == []
    confirmed["k1"]["confirmed_at"] = ago(backup.REFRESH_DAYS * 86400 + 1)
    assert backup.choosePuts(9, 2, candidates, confirmed, NOW) == ["k1"], "an old confirmed copy is refreshed"
    refused = {"k1": {"serial": 9, "sent_at": ago(10), "confirmed_at": None, "refused_at": ago(10)}}
    assert backup.choosePuts(9, 1, ["k1", "k2"], refused, NOW) == ["k2"]


def test_stale_holders():
    placed = {"k1": {"serial": 9, "confirmed_at": ago(5)}, "k2": {"serial": 9, "confirmed_at": ago(5)}}
    placed["k3"] = {"serial": 4, "confirmed_at": ago(50)}
    assert backup.staleHolders(9, 2, placed) == ["k3"], "asked to delete once enough hold the new one"
    assert backup.staleHolders(9, 3, placed) == [], "kept while too few hold the new one"


# Switches and holding


async def test_backup_defaults_on_the_session_database(txConn):
    row = await txConn.fetchrow(
        "SELECT enabled, backup_store, backup_hold, backup_include_key FROM mesh_settings WHERE id = 1"
    )
    assert tuple(row) == (False, False, False, False)
    counts = await txConn.fetchval(
        "SELECT (SELECT COUNT(*) FROM mesh_backup_own) + (SELECT COUNT(*) FROM mesh_backup_held) "
        "+ (SELECT COUNT(*) FROM mesh_backup_placements) + (SELECT COUNT(*) FROM mesh_backup_fetch) "
        "+ (SELECT COUNT(*) FROM mesh_backup_holders) + (SELECT COUNT(*) FROM mesh_link_state)"
    )
    assert counts == 0


async def test_holding_switches(meshWorld):
    conn, m1, m2 = meshWorld.conn, meshWorld.m1, meshWorld.m2
    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    assert not reports.backupSwitchIn(settings, overrides, "backup", m1)
    assert not reports.backupSwitchIn(settings, overrides, "backuphold", m1)
    await conn.execute("UPDATE mesh_settings SET backup_hold = TRUE WHERE id = 1")
    await conn.execute("INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'backuphold', FALSE)", m2)
    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    assert reports.backupSwitchIn(settings, overrides, "backuphold", m1)
    assert not reports.backupSwitchIn(settings, overrides, "backuphold", m2)
    await conn.execute("UPDATE meshes SET kind = 'global' WHERE id = $1", m1)
    settings = await reports.featureSettings(conn)
    assert not reports.backupSwitchIn(settings, overrides, "backuphold", m1), "never on in a global mesh"
    for body in ({"holding": True}, {"holding": False}):
        assert not backup.ownRecordAllowed(settings, overrides, m1, "backup.hold", body)
    await conn.execute("UPDATE meshes SET kind = 'invite' WHERE id = $1", m1)
    settings = await reports.featureSettings(conn)
    assert backup.ownRecordAllowed(settings, overrides, m2, "backup.hold", {"holding": False}), "a stop goes out"
    assert not backup.ownRecordAllowed(settings, overrides, m2, "backup.hold", {"holding": True})


async def test_publishing_the_holding_record(meshWorld):
    conn, owner = meshWorld.conn, meshWorld.owner
    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    assert await backup.publishHold(conn, owner, settings, overrides) == 0, "nothing while holding was never on"
    await conn.execute("UPDATE mesh_settings SET backup_hold = TRUE WHERE id = 1")
    settings = await reports.featureSettings(conn)
    assert await backup.publishHold(conn, owner, settings, overrides) == 2
    assert await backup.publishHold(conn, owner, settings, overrides) == 0
    await conn.execute("UPDATE mesh_settings SET backup_hold = FALSE WHERE id = 1")
    settings = await reports.featureSettings(conn)
    assert await backup.publishHold(conn, owner, settings, overrides) == 2, "a stop once"
    assert await backup.publishHold(conn, owner, settings, overrides) == 0


def blobFor(identity, serial, size=0):
    payload = {"tables": {}, "identity": None, "pad": secrets.token_hex(size // 2)}
    return backup.encrypt(payload, identity.publicKey, PASSWORD, serial=serial)


async def heldSerial(conn, key):
    return await conn.fetchval("SELECT serial FROM mesh_backup_held WHERE owner_key = $1", key)


async def test_holding_member_backups(meshWorld):
    conn, owner, m1, uid = meshWorld.conn, meshWorld.owner, meshWorld.m1, meshWorld.uid
    bravo, charlie, delta = meshWorld.bravo, meshWorld.charlie, meshWorld.delta
    blobB = blobFor(bravo, 10)
    held, reason = await backup.storeHeld(conn, m1, bravo.publicKey, 10, blobB)
    assert not held and "does not hold" in reason
    await conn.execute("UPDATE mesh_settings SET backup_hold = TRUE, backup_hold_cap_kb = 256 WHERE id = 1")
    held, reason = await backup.storeHeld(conn, m1, bravo.publicKey, 10, blobB)
    assert held, reason
    assert await conn.fetchval("SELECT blob FROM mesh_backup_held WHERE owner_key = $1", bravo.publicKey) == blobB
    held, reason = await backup.storeHeld(conn, m1, bravo.publicKey, 11, blobB)
    assert not held and "serial" in reason
    held, reason = await backup.storeHeld(conn, m1, bravo.publicKey, 10, blobFor(charlie, 10))
    assert not held and "owner" in reason
    held, _ = await backup.storeHeld(conn, m1, bravo.publicKey, 9, blobFor(bravo, 9))
    assert not held and await heldSerial(conn, bravo.publicKey) == 10, "an older backup does not replace a newer"
    held, _ = await backup.storeHeld(conn, m1, bravo.publicKey, 12, blobFor(bravo, 12, size=300 * 1024))
    count = await conn.fetchval("SELECT COUNT(*) FROM mesh_backup_held WHERE owner_key = $1", bravo.publicKey)
    assert held and count == 1 and await heldSerial(conn, bravo.publicKey) == 12, "one per member"
    held, reason = await backup.storeHeld(conn, m1, charlie.publicKey, 20, blobFor(charlie, 20, size=300 * 1024))
    assert not held and "room" in reason, "past the holder's storage cap"
    stranger = makeIdentity("Stranger")
    held, reason = await backup.storeHeld(conn, m1, stranger.publicKey, 5, blobFor(stranger, 5))
    assert not held and "not a member" in reason

    await conn.execute("UPDATE meshes SET kind = 'global' WHERE id = $1", m1)
    held, _ = await backup.storeHeld(conn, m1, charlie.publicKey, 21, blobFor(charlie, 21))
    assert not held, "refused through a global mesh"
    assert await backup.heldFor(conn, m1, bravo.publicKey) is None, "never handed out through a global mesh"
    await conn.execute("UPDATE meshes SET kind = 'invite' WHERE id = $1", m1)
    got = await backup.heldFor(conn, m1, bravo.publicKey)
    assert got and got[0] == 12
    assert await backup.heldFor(conn, m1, delta.publicKey) is None

    for _ in range(protocol.BPUT_DAILY_MESSAGES):
        await serve.consumeQuota(conn, delta.publicKey, "bput", 1, protocol.BPUT_DAILY_MESSAGES)
    held, reason = await backup.storeHeld(conn, m1, delta.publicKey, 30, blobFor(delta, 30))
    assert not held and "daily" in reason

    await conn.execute("UPDATE mesh_settings SET backup_hold = FALSE WHERE id = 1")
    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    pruned = await backup.pruneHeld(conn, settings, overrides)
    assert pruned >= 1 and await conn.fetchval("SELECT COUNT(*) FROM mesh_backup_held") == 0, "opting out deletes"

    await conn.execute("UPDATE mesh_settings SET backup_hold = TRUE WHERE id = 1")
    await backup.storeHeld(conn, m1, charlie.publicKey, 40, blobFor(charlie, 40))
    await backup.storeHeld(conn, m1, bravo.publicKey, 41, blobFor(bravo, 41))
    async with conn.transaction():
        await membership.revokeMember(conn, owner, m1, charlie.publicKey)
    assert await heldSerial(conn, charlie.publicKey) is None, "removing a member deletes its backup"
    await store(conn, m1, build(bravo, uid, "forget", {}))
    assert await heldSerial(conn, bravo.publicKey) is None, "a forget request deletes the backup"


async def test_fetching_the_own_backup_back(meshWorld):
    conn, owner, bravo = meshWorld.conn, meshWorld.owner, meshWorld.bravo
    mine = backup.encrypt({"tables": {}, "identity": None}, owner.publicKey, PASSWORD, serial=50)
    theirs = backup.encrypt({"tables": {}, "identity": None}, bravo.publicKey, PASSWORD, serial=60)
    assert not await backup.fetchRequested(conn)
    await backup.requestFetch(conn)
    assert await backup.fetchRequested(conn)
    assert not await backup.storeFetched(conn, owner.publicKey, bravo.publicKey, 60, theirs), "another key's backup"
    assert await backup.storeFetched(conn, owner.publicKey, bravo.publicKey, 50, mine)
    assert not await backup.fetchRequested(conn) and await backup.fetchedBackup(conn) == mine
