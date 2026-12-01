"""Mesh creation, invites, member records, revocation and the daily record limit against the session database."""

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.services.mesh import membership, records
from app.services.mesh.identity import tlsFiles
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.privateSupport import isRefused, meshWithAddress


def test_tls_certificate_has_its_own_key(tmp_path):
    _certPath, _keyPath, der = tlsFiles(str(tmp_path))
    certKey = x509.load_der_x509_certificate(der).public_key()
    assert not isinstance(certKey, Ed25519PublicKey)


async def test_owner_is_the_admin_member(txConn):
    owner = makeIdentity("Owner")
    meshId = await membership.createMesh(txConn, owner, "Test mesh")
    members = await membership.memberList(txConn, meshId)
    assert members and members[0]["is_admin"] and members[0]["public_key"] == owner.publicKey


async def test_invite_needs_a_published_address(txConn):
    owner = makeIdentity("Owner")
    await txConn.execute("UPDATE mesh_settings SET node_host = NULL, node_port = NULL WHERE id = 1")
    meshId = await membership.createMesh(txConn, owner, "Test mesh")
    assert await isRefused(membership.createInvite(txConn, owner, meshId, 1, 1))


async def test_a_mesh_created_while_the_node_runs_can_invite_at_once(txConn, allowPrivateAddresses):
    owner = makeIdentity("Owner")
    await txConn.execute(
        "UPDATE mesh_settings SET node_host = '5.6.7.8', node_port = 41000, "
        "node_seen_at = (NOW() AT TIME ZONE 'UTC') WHERE id = 1"
    )
    meshId = await membership.createMesh(txConn, owner, "Test mesh")
    invite = membership.decodeInvite(await membership.createInvite(txConn, owner, meshId, 1, 1))
    assert (invite["peers"][0]["host"], invite["peers"][0]["port"]) == ("5.6.7.8", 41000)


async def test_a_stale_node_heartbeat_publishes_no_address(txConn):
    owner = makeIdentity("Owner")
    await txConn.execute(
        "UPDATE mesh_settings SET node_host = '5.6.7.8', node_port = 41000, "
        "node_seen_at = (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1) WHERE id = 1",
        membership.NODE_STALE_SECONDS + 1,
    )
    meshId = await membership.createMesh(txConn, owner, "Test mesh")
    assert await isRefused(membership.createInvite(txConn, owner, meshId, 1, 1))


async def test_invite_lists_the_owner_address_and_stores_only_a_digest(txConn):
    owner = makeIdentity("Owner")
    meshId, _uid = await meshWithAddress(txConn, owner)
    invite = membership.decodeInvite(await membership.createInvite(txConn, owner, meshId, 1, 1))
    assert invite["peers"][0]["host"] == "5.6.7.8"
    assert not await txConn.fetchval("SELECT 1 FROM mesh_invites WHERE token_hash = $1", invite["token"])


async def test_strangers_cannot_write_records(txConn):
    owner, stranger = makeIdentity("Owner"), makeIdentity("Stranger")
    meshId, uid = await meshWithAddress(txConn, owner)
    address = records.build(uid, "address", stranger.publicKey, {"host": "9.9.9.9", "port": 1}, stranger.sign)
    assert await isRefused(membership.storeRecord(txConn, meshId, address))
    selfAdd = records.build(
        uid, "member.add", stranger.publicKey, {"key": stranger.publicKey, "name": "x", "admin": True}, stranger.sign
    )
    assert await isRefused(membership.storeRecord(txConn, meshId, selfAdd))


async def test_invite_redeem_flow(txConn):
    owner, joiner, stranger = makeIdentity("Owner"), makeIdentity("Joiner"), makeIdentity("Stranger")
    meshId, uid = await meshWithAddress(txConn, owner)
    invite = membership.decodeInvite(await membership.createInvite(txConn, owner, meshId, 1, 1))
    assert await isRefused(membership.redeemInvite(txConn, owner, meshId, "nope", joiner.publicKey, "Joiner"))

    added = await membership.redeemInvite(txConn, owner, meshId, invite["token"], joiner.publicKey, "Joiner")
    assert added.kind == "member.add" and added.body["key"] == joiner.publicKey
    assert await isRefused(
        membership.redeemInvite(txConn, owner, meshId, invite["token"], stranger.publicKey, "S")
    ), "an invite is single use"

    joinerAddress = records.build(uid, "address", joiner.publicKey, {"host": "2.2.2.2", "port": 6000}, joiner.sign)
    assert await membership.storeRecord(txConn, meshId, joinerAddress)
    assert not await membership.storeRecord(txConn, meshId, joinerAddress), "a duplicate record is ignored"
    assert await isRefused(membership.createInvite(txConn, joiner, meshId, 1, 1)), "a plain member cannot invite"
    assert await isRefused(membership.revokeMember(txConn, owner, meshId, owner.publicKey))

    await membership.revokeMember(txConn, owner, meshId, joiner.publicKey)
    later = records.build(uid, "address", joiner.publicKey, {"host": "3.3.3.3", "port": 6001}, joiner.sign)
    assert await isRefused(membership.storeRecord(txConn, meshId, later))
    row = await txConn.fetchrow(
        "SELECT revoked_at, host FROM mesh_members WHERE mesh_id = $1 AND public_key = $2", meshId, joiner.publicKey
    )
    assert row["revoked_at"] is not None and row["host"] is None


async def test_removing_an_admin_keeps_the_members_it_added(txConn):
    owner, admin, added = makeIdentity("Owner"), makeIdentity("Admin"), makeIdentity("Added")
    meshId, _uid = await meshWithAddress(txConn, owner)
    await membership.writeRecord(
        txConn, owner, meshId, "member.add", {"key": admin.publicKey, "name": "A", "admin": True}
    )
    await membership.writeRecord(
        txConn, admin, meshId, "member.add", {"key": added.publicKey, "name": "B", "admin": False}
    )
    assert await isRefused(membership.revokeMember(txConn, admin, meshId, owner.publicKey))
    await membership.revokeMember(txConn, owner, meshId, admin.publicKey)
    stillMember = await txConn.fetchval(
        "SELECT revoked_at IS NULL FROM mesh_members WHERE mesh_id = $1 AND public_key = $2", meshId, added.publicKey
    )
    resigned = await txConn.fetchval(
        "SELECT COUNT(*) FROM mesh_records WHERE mesh_id = $1 AND kind = 'member.add' AND author_key = $2 "
        "AND payload::jsonb -> 'body' ->> 'key' = $3",
        meshId,
        owner.publicKey,
        added.publicKey,
    )
    assert stillMember
    assert resigned == 1, "the owner signs the membership again"


async def test_daily_limit_counts_write_dates(txConn):
    owner = makeIdentity("Owner")
    _meshId, uid = await meshWithAddress(txConn, owner)
    old = records.build(
        uid, "member.add", owner.publicKey, {"key": "ab" * 32, "name": "Old", "admin": False}, owner.sign
    )
    assert await membership._withinDailyLimit(txConn, old)
