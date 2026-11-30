"""Protocol rules, weekly report keys and UTC times on a database of their own.

Unknown fields in messages and records are dropped while missing ones still fail, a refusal names
the other side's major, own global records are signed by a weekly report key and still count as
own after the key changes, and sessions in other time zones write and read the same times.
"""

import datetime
import secrets
import time

import pytest
from cryptography.hazmat.primitives import serialization

from app.services.mesh import globalrecords, globaluse, membership, privacy, protocol, quota, records
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.reviewSupport import connectTo, createDatabase, dropReviewDatabase, globalRecord, h40


@pytest.fixture(scope="module")
def reviewDb(testDatabase):
    name = createDatabase("pr")
    yield name
    dropReviewDatabase(name)


def signedPayload(identity, value):
    payload = records.canonical(value)
    return payload, identity.sign(payload.encode("utf-8")).hex()


def recordValue(author, mesh, kind, body):
    now = int(time.time())
    return {
        "v": records.RECORD_VERSION,
        "mesh": mesh,
        "kind": kind,
        "author": author.publicKey,
        "seq": now * 1000,
        "created": now,
        "expires": now + 86400,
        "body": body,
    }


def test_message_field_this_version_does_not_know_is_dropped():
    message = protocol.validateMessage({"t": "ping", "later": 1})
    assert "later" not in message


def test_unknown_field_inside_a_list_entry_is_dropped():
    message = protocol.validateMessage({"t": "records", "items": [{"payload": "p", "signature": "s", "later": 2}]})
    assert set(message["items"][0]) == {"payload", "signature"}


@pytest.mark.parametrize("message", [{"t": "want"}, {"t": "nosuch"}, {"t": "summary"}])
def test_incomplete_or_unknown_message_ends_the_connection(message):
    with pytest.raises(protocol.ProtocolError):
        protocol.validateMessage(message)


def test_record_with_unknown_fields_parses_and_keeps_the_signed_payload():
    author = makeIdentity()
    value = recordValue(author, secrets.token_hex(16), "dead", {"info_hash": h40(), "seeders": 0, "leechers": 1})
    value["body"]["later"] = "x"
    value["later"] = {"a": 1}
    payload, signature = signedPayload(author, value)
    record = records.parse(payload, signature)
    assert "later" not in record.body
    assert record.payload == payload


def test_record_missing_a_body_field_is_refused():
    author = makeIdentity()
    value = recordValue(author, secrets.token_hex(16), "dead", {"info_hash": h40(), "leechers": 1})
    with pytest.raises(records.RecordError):
        records.parse(*signedPayload(author, value))


@pytest.mark.parametrize("later, accepted", [("Some Title 1080p", False), (7, True)])
def test_global_record_unknown_field_must_not_hold_readable_text(later, accepted):
    author = makeIdentity()
    body = {"info_hash": h40(), "reason": "executable", "later": later}
    record = records.parse(*signedPayload(author, recordValue(author, globalrecords.GLOBAL_MESH_UID, "malware", body)))
    if accepted:
        globalrecords.checkGlobal(record)
    else:
        with pytest.raises(records.RecordError):
            globalrecords.checkGlobal(record)


def test_refusal_names_the_other_side_major():
    reason = f"protocol version {protocol.PROTOCOL_VERSION} is not supported. This node runs version 1"
    assert protocol.refusedMajor(reason) == 1
    assert protocol.PROTOCOL_VERSION >= 2
    assert {"key", "sig"} <= set(protocol.MESSAGE_FIELDS["challenge"])


@pytest.fixture
async def selfInstalled(reviewDb, monkeypatch):
    """This instance's key stored encrypted with every global share switch on, and the record tables emptied after."""
    from app.core.security import encrypt_value

    me = makeIdentity("Self")
    raw = me.privateKey.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    ).hex()
    conn = await connectTo(reviewDb)

    async def allowAll(conn, hashes, *args, **kwargs):
        return {h.lower() for h in hashes}

    monkeypatch.setattr(privacy, "globalShareableHashes", allowAll)
    try:
        await conn.execute(
            "UPDATE mesh_settings SET enabled = TRUE, global_enabled = TRUE, share_malware = TRUE, share_dead = TRUE, "
            "public_key = $1, private_key = $2 WHERE id = 1",
            me.publicKey,
            encrypt_value(raw),
        )
        await conn.execute("DELETE FROM mesh_global_records")
        yield conn, me
    finally:
        await conn.execute("DELETE FROM mesh_global_records")
        await conn.execute("DELETE FROM mesh_global_reports")
        await conn.execute("DELETE FROM mesh_global_epoch_keys")
        await conn.close()


async def test_own_reports_are_signed_by_the_weekly_report_key(selfInstalled):
    conn, me = selfInstalled
    infoHash = h40()
    written = await globalrecords.queueOwn(conn, me, "malware", {"info_hash": infoHash, "reason": "executable"})
    assert written == 1
    author = await conn.fetchval("SELECT author_key FROM mesh_global_records WHERE own AND info_hash = $1", infoHash)
    assert author is not None and author != me.publicKey, "the long-term key signed an own report"
    epoch = globalrecords.currentEpoch()
    epochKey = await conn.fetchval("SELECT public_key FROM mesh_global_epoch_keys WHERE epoch = $1", epoch)
    assert author == epochKey
    stored = await conn.fetchval("SELECT private_key FROM mesh_global_epoch_keys WHERE epoch = $1", epoch)
    raw = me.privateKey.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    assert stored and raw.hex() not in stored and len(stored) > 64, "the report key is stored encrypted"
    deadHash = h40()
    await globalrecords.queueOwn(conn, me, "dead", {"info_hash": deadHash, "seeders": 0, "leechers": 0})
    deadAuthor = await conn.fetchval(
        "SELECT author_key FROM mesh_global_records WHERE own AND info_hash = $1", deadHash
    )
    assert deadAuthor == epochKey, "reports of one week share the week's key"


async def test_own_report_coming_back_is_refused_and_not_counted(selfInstalled):
    conn, me = selfInstalled
    await globalrecords.queueOwn(conn, me, "malware", {"info_hash": h40(), "reason": "executable"})
    current = await globalrecords.reportIdentity(conn)
    epochKey = await conn.fetchval(
        "SELECT public_key FROM mesh_global_epoch_keys WHERE epoch = $1", globalrecords.currentEpoch()
    )
    ownKeys = await globalrecords.ownKeys(conn)
    assert {me.publicKey, epochKey} <= ownKeys
    copy = globalRecord(current)
    outcomes = await globalrecords.storeIncomingBatch(
        conn,
        [copy],
        quota.StorageLimits(totalBytes=1 << 26),
        lambda key: 1.0,
        lambda position: True,
        ownKeys,
        None,
        None,
    )
    assert outcomes[0][0] is False and "own" in (outcomes[0][1] or ""), outcomes
    counted = await globaluse.storeFetched(conn, [copy, globalRecord(makeIdentity())], ownKeys, lambda key: 1.0)
    assert counted["malware"] == 1, counted


async def test_past_report_key_rows_still_count_as_own(selfInstalled):
    conn, me = selfInstalled
    await globalrecords.queueOwn(conn, me, "malware", {"info_hash": h40(), "reason": "executable"})
    await globalrecords.queueOwn(conn, me, "dead", {"info_hash": h40(), "seeders": 0, "leechers": 0})
    epoch = globalrecords.currentEpoch()
    epochKey = await conn.fetchval("SELECT public_key FROM mesh_global_epoch_keys WHERE epoch = $1", epoch)
    nextKey = await globalrecords.reportIdentity(conn, now=time.time() + globalrecords.EPOCH_SECONDS)
    assert nextKey is not None and nextKey.publicKey != epochKey
    assert await conn.fetchval("SELECT private_key IS NULL FROM mesh_global_epoch_keys WHERE epoch = $1", epoch)
    ownKeys = await globalrecords.ownKeys(conn)
    assert epochKey in ownKeys and nextKey.publicKey in ownKeys
    rows = await conn.fetch("SELECT * FROM mesh_global_records WHERE own")
    allowed = await globalrecords.ownRowsAllowed(conn, rows)
    assert len(allowed) == len(rows) == 2
    assert len(await globalrecords.outgoingRows(conn, rows, me.publicKey)) == 2
    await conn.execute(
        "UPDATE mesh_global_epoch_keys SET keep_until = (NOW() AT TIME ZONE 'UTC') - INTERVAL '1 hour' WHERE epoch = $1",
        epoch,
    )
    assert await globalrecords.removeOldReportKeys(conn) == 1
    assert epochKey not in await globalrecords.ownKeys(conn)


@pytest.fixture
async def zoneSessions(reviewDb):
    sessions = {
        "UTC": await connectTo(reviewDb, "UTC"),
        "ahead": await connectTo(reviewDb, "Pacific/Kiritimati"),
        "behind": await connectTo(reviewDb, "Etc/GMT+12"),
    }
    try:
        yield sessions
    finally:
        await sessions["UTC"].execute("DELETE FROM mesh_global_records")
        await sessions["UTC"].execute("DELETE FROM mesh_activity WHERE detail LIKE 'time zone check%'")
        for conn in sessions.values():
            await conn.close()


@pytest.mark.parametrize("zone", ["ahead", "behind"])
async def test_rows_written_in_another_time_zone_hold_utc(zoneSessions, zone):
    conn = zoneSessions[zone]
    detail = f"time zone check {zone}"
    await membership.logActivity(conn, None, "system", detail)
    written = await conn.fetchval("SELECT created_at FROM mesh_activity WHERE detail = $1", detail)
    skew = abs((written - datetime.datetime.now(datetime.UTC).replace(tzinfo=None)).total_seconds())
    assert skew < 120, skew


async def test_own_row_due_and_pushed_reads_the_same_in_every_time_zone(zoneSessions):
    me = makeIdentity("Self")
    utc = zoneSessions["UTC"]
    await utc.execute("DELETE FROM mesh_global_records")
    short = globalRecord(me, lifetimeSeconds=3600)
    await globalrecords._insert(zoneSessions["ahead"], short, own=True)
    for label, conn in zoneSessions.items():
        due = [r["record_id"] for r in await globalrecords.ownDue(conn, 100)]
        assert due == [short.recordId], (label, due)
    rowId = await utc.fetchval("SELECT id FROM mesh_global_records WHERE record_id = $1", short.recordId)
    await globalrecords.markPushed(zoneSessions["behind"], [rowId])
    again = [len(await globalrecords.ownDue(conn, 100, 3600)) for conn in zoneSessions.values()]
    assert again == [0, 0, 0]
