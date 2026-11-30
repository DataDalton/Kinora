"""Which indexers and releases the mesh may share, read from the session database."""

from app.services.mesh import privacy
from tests.integration.mesh.privateSupport import isRefused

HASH_PRIVATE, HASH_PUBLIC, HASH_FLAGGED = "1" * 40, "2" * 40, "3" * 40


async def _seed(conn):
    await conn.execute(
        "INSERT INTO custom_indexers (name, kind, base_url, is_private) VALUES "
        "('PrivTest', 'unit3d', 'https://p', TRUE), ('PubTest', 'torznab', 'https://q', FALSE)"
    )
    seeded = ((HASH_PRIVATE, "PrivTest", None), (HASH_PUBLIC, "PrivTest", "YTS"), (HASH_FLAGGED, "YTS", "YTS"))
    for infoHash, indexer, source in seeded:
        await conn.execute(
            "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, mesh_source, magnet_link) "
            "VALUES ($1, $1, 'Test', 'test', $2, $3, 'magnet:?xt=secret')",
            infoHash,
            indexer,
            source,
        )


async def test_indexer_sharing_defaults(txConn):
    await _seed(txConn)
    policy = await privacy.sharingPolicy(txConn)
    assert privacy.indexerShares(policy, "YTS"), "a built-in indexer shares by default"
    assert not privacy.indexerShares(policy, "PubTest"), "a custom public indexer starts off"
    assert not privacy.indexerShares(policy, "PrivTest"), "a private tracker never shares"
    assert await isRefused(privacy.setIndexerSharing(txConn, "PrivTest", True))


async def test_outgoing_release_rules(txConn):
    await _seed(txConn)
    policy = await privacy.sharingPolicy(txConn)
    assert await privacy.outgoingRelease(txConn, HASH_PRIVATE, policy) is None
    shared = await privacy.outgoingRelease(txConn, HASH_PUBLIC, policy)
    assert shared and shared["site"] == "YTS", "a release also on a public site goes out under that site"
    assert set(shared) == {"info_hash", "title", "size", "site"}, "no link leaves the instance"
    await privacy.markPrivateTorrent(txConn, HASH_FLAGGED)
    assert await privacy.outgoingRelease(txConn, HASH_FLAGGED, policy) is None
    await privacy.setIndexerSharing(txConn, "YTS", False)
    assert await privacy.outgoingRelease(txConn, HASH_PUBLIC, await privacy.sharingPolicy(txConn)) is None
