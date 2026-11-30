"""Mesh rows folded into existing features.

Covers indexer narrowing of a local interactive search with rows members indexed, renewal of
this instance's insight records before they expire, and season pack hints built from members'
confirmations.
"""

import dataclasses
import json
import secrets

import pytest

from app.api.v1.endpoints import search as searchEndpoint
from app.services import release_index, release_vocab
from app.services.mesh import hints, insight, records, reports
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.serveSupport import build, meshWorld, newHash, poolOnConn, store  # noqa: F401

WORD = "zqfoldunit"


async def addRelease(conn, infoHash, title, indexer="YTS", source="YTS"):
    await conn.execute(
        "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, mesh_source, seeders, "
        "private_torrent, quality) VALUES ($1, $1, $2, $3, $4, $5, 10, FALSE, $6)",
        infoHash,
        title,
        release_index.normalizeTitle(title),
        indexer,
        source,
        release_vocab.parseVideoTitle(title)["quality"],
    )


async def addMeshRow(conn, infoHash, title, site, meshId, authorKey):
    await conn.execute(
        "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, seeders, mesh_origin_key, "
        "mesh_origin_site, mesh_origin_mesh, mesh_origin_members) VALUES ($1, $1, $2, $3, 'Mesh', 5, $4, $5, $6, 1)",
        infoHash,
        title,
        release_index.normalizeTitle(title),
        authorKey,
        site,
        meshId,
    )


# Indexer narrowing


class FakeRelease:
    def __init__(self, indexer, site=None):
        self.indexer = indexer
        self.raw_data = {"mesh": {"site": site}} if site else {}


@pytest.mark.parametrize(
    "release, inSelection",
    [
        (FakeRelease("YTS"), True),
        (FakeRelease("1337x"), False),
        (FakeRelease("Mesh", "YTS"), True),
        (FakeRelease("Mesh", "EZTV"), False),
    ],
    ids=["own chosen", "own other", "mesh chosen site", "mesh other site"],
)
def test_in_selection(release, inSelection):
    assert searchEndpoint._inSelection(release, {"YTS"}) is inSelection


async def test_local_search_narrowed_to_a_site(meshWorld, poolOnConn):
    conn, bravo, m1 = meshWorld.conn, meshWorld.bravo, meshWorld.m1
    ownYts, own1337, meshYts, meshEztv = (newHash() for _ in range(4))
    await addRelease(conn, ownYts, f"{WORD} Narrow 2020 1080p WEB-DL x264-OWN")
    await addRelease(conn, own1337, f"{WORD} Narrow 2020 720p WEB-DL x264-LEET", indexer="1337x", source="1337x")
    await addMeshRow(conn, meshYts, f"{WORD} Narrow 2020 2160p WEB-DL x265-MESH", "YTS", m1, bravo.publicKey)
    await addMeshRow(conn, meshEztv, f"{WORD} Narrow 2020 480p WEB-DL x264-EZ", "EZTV", m1, bravo.publicKey)
    useColumn = reports.SWITCHES["release.bundle"][1]
    await conn.execute(f"UPDATE mesh_settings SET {useColumn} = TRUE")

    async def localSearch(indexers):
        request = searchEndpoint.InteractiveSearchRequest(
            query=f"{WORD} Narrow", media_type="movie", indexers=indexers, local_only=True
        )
        response = await searchEndpoint.interactive_search(request, current_user=None)
        return {r["info_hash"] for r in response["results"]}

    found = await localSearch(["YTS"])
    assert ownYts in found and meshYts in found, "own rows and mesh rows from the chosen site stay"
    assert own1337 not in found and meshEztv not in found, "other sites are left out"
    assert {ownYts, own1337, meshYts, meshEztv} <= await localSearch(None)
    await conn.execute(f"UPDATE mesh_settings SET {useColumn} = FALSE")
    assert meshYts not in await localSearch(["YTS"]), "no mesh rows with the release facts use switch off"


# Renewal


def truthBody(infoHash, res="1080p"):
    return {
        "info_hash": infoHash,
        "media": None,
        "season": None,
        "episode": None,
        "res": res,
        "codec": "hevc",
        "hdr": "sdr",
        "depth": 10,
        "audio": [{"codec": "eac3", "ch": 6, "lang": "en"}],
        "subs": ["en"],
        "runtime": 7200,
        "matched": None,
    }


def subtitleBody(infoHash, sub):
    return {
        "info_hash": infoHash,
        "provider": "podnapisi",
        "sub": sub,
        "digest": None,
        "lang": "en",
        "sync": "hash",
        "season": None,
        "episode": None,
    }


async def downloaded(conn, infoHash, status="completed"):
    await conn.execute(
        "INSERT INTO download_history (torrent_hash, media_type, media_id, torrent_title, indexer, status, "
        "completed_at) "
        "VALUES ($1, 'movie', 0, $2, 'YTS', $3, NOW())",
        infoHash,
        f"{WORD} history {infoHash[:6]}",
        status,
    )


async def downloadedRelease(conn, label):
    infoHash = newHash()
    await addRelease(conn, infoHash, f"{WORD} {label} {infoHash[:6]} 2020 1080p WEB-DL x265-GRP")
    await downloaded(conn, infoHash)
    return infoHash


async def ownRecords(conn, owner, kind, infoHash, meshId=None):
    return await conn.fetch(
        "SELECT mesh_id, payload, expires_at FROM mesh_records WHERE author_key = $1 AND kind = $2 "
        "AND payload LIKE $3 "
        "AND ($4::int IS NULL OR mesh_id = $4) ORDER BY created_at, seq",
        owner.publicKey,
        kind,
        f"%{infoHash}%",
        meshId,
    )


async def nearExpiry(conn, owner, kind, infoHash, meshId=None):
    await conn.execute(
        "UPDATE mesh_records SET expires_at = NOW() + INTERVAL '2 days' WHERE author_key = $1 AND kind = $2 "
        "AND payload LIKE $3 AND ($4::int IS NULL OR mesh_id = $4)",
        owner.publicKey,
        kind,
        f"%{infoHash}%",
        meshId,
    )


@pytest.fixture
async def insightWorld(meshWorld):
    await meshWorld.conn.execute(
        "UPDATE mesh_settings SET share_truth = TRUE, share_title_matches = TRUE, share_subtitles = TRUE"
    )
    return meshWorld


async def test_a_record_close_to_expiry_is_renewed_once(insightWorld):
    conn, owner, m1, m2 = insightWorld.conn, insightWorld.owner, insightWorld.m1, insightWorld.m2
    a = await downloadedRelease(conn, "Renew")
    assert await insight.publish(conn, owner, "release.truth", truthBody(a)) == 2, "published in both meshes"
    assert await insight.renewRecords(conn, owner) == 0, "nothing is due right after publishing"
    await nearExpiry(conn, owner, "release.truth", a, m1)
    renewed = await insight.renewRecords(conn, owner)
    rows = await ownRecords(conn, owner, "release.truth", a, m1)
    assert renewed == 1 and len(rows) == 2
    assert json.loads(rows[-1]["payload"])["body"] == truthBody(a)
    lifetime = records.KINDS["release.truth"].maxLifetimeDays
    assert (rows[-1]["expires_at"] - rows[0]["expires_at"]).days >= lifetime - 5, "renewed for the full lifetime"
    assert len(await ownRecords(conn, owner, "release.truth", a, m2)) == 1, "the other mesh is left alone"
    assert await insight.renewRecords(conn, owner) == 0
    sent = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_activity WHERE event = 'sent' AND kind = 'release.truth' AND mesh_id = $1", m1
    )
    assert sent >= 2, "renewing is logged as sent"


async def test_publish_writes_again_only_when_due(insightWorld):
    conn, owner = insightWorld.conn, insightWorld.owner
    b = await downloadedRelease(conn, "Repeat")
    await insight.publish(conn, owner, "release.truth", truthBody(b))
    assert await insight.publish(conn, owner, "release.truth", truthBody(b)) == 0
    await nearExpiry(conn, owner, "release.truth", b)
    assert await insight.publish(conn, owner, "release.truth", truthBody(b)) == 2


async def test_a_replaced_record_is_not_renewed(insightWorld):
    conn, owner = insightWorld.conn, insightWorld.owner
    c = await downloadedRelease(conn, "Replaced")
    await insight.publish(conn, owner, "release.truth", truthBody(c, res="720p"))
    await nearExpiry(conn, owner, "release.truth", c)
    await insight.publish(conn, owner, "release.truth", truthBody(c, res="1080p"))
    before = len(await ownRecords(conn, owner, "release.truth", c))
    await insight.renewRecords(conn, owner)
    assert len(await ownRecords(conn, owner, "release.truth", c)) == before


async def test_facts_that_no_longer_hold_are_not_renewed(insightWorld):
    conn, owner = insightWorld.conn, insightWorld.owner
    gone, failed, private, missingItem = [await downloadedRelease(conn, "Gone") for _ in range(4)]
    tmdb = 920000000 + secrets.randbelow(10_000_000)
    movieId = await conn.fetchval(
        "INSERT INTO movies (title, tmdb_id, has_file, monitored, status) "
        "VALUES ('Zqfold Renewmovie', $1, TRUE, TRUE, 'completed') RETURNING id",
        tmdb,
    )
    for infoHash in (gone, failed, private):
        await insight.publish(conn, owner, "release.truth", truthBody(infoHash))
    match = {
        "info_hash": missingItem,
        "name": "a" * 64,
        "media": f"movie:tmdb:{tmdb}",
        "season": None,
        "episode": None,
    }
    await insight.publish(conn, owner, "title.match", match)
    await conn.execute("DELETE FROM download_history WHERE torrent_hash = ANY($1::text[])", [gone, failed])
    await downloaded(conn, failed, status="failed")
    await conn.execute("UPDATE releases SET private_torrent = TRUE WHERE info_hash = $1", private)
    await conn.execute("DELETE FROM movies WHERE id = $1", movieId)
    for infoHash in (gone, failed, private):
        await nearExpiry(conn, owner, "release.truth", infoHash)
    await nearExpiry(conn, owner, "title.match", missingItem)
    assert await insight.renewRecords(conn, owner) == 0
    assert len(await ownRecords(conn, owner, "release.truth", private)) == 2, "one record per mesh, never renewed"


async def test_title_matches_and_each_subtitle_fact_renew(insightWorld):
    conn, owner, m1 = insightWorld.conn, insightWorld.owner, insightWorld.m1
    d = await downloadedRelease(conn, "Kinds")
    tmdb = 930000000 + secrets.randbelow(10_000_000)
    await conn.execute(
        "INSERT INTO movies (title, tmdb_id, has_file, monitored, status) "
        "VALUES ('Zqfold Kindsmovie', $1, TRUE, TRUE, 'completed')",
        tmdb,
    )
    match = {"info_hash": d, "name": "b" * 64, "media": f"movie:tmdb:{tmdb}", "season": None, "episode": None}
    await insight.publish(conn, owner, "title.match", match)
    await insight.publish(conn, owner, "subtitle.fact", subtitleBody(d, "S1"))
    await insight.publish(conn, owner, "subtitle.fact", subtitleBody(d, "S2"))
    await nearExpiry(conn, owner, "title.match", d, m1)
    await nearExpiry(conn, owner, "subtitle.fact", d, m1)
    assert await insight.renewRecords(conn, owner) == 3
    subs = [json.loads(r["payload"])["body"]["sub"] for r in await ownRecords(conn, owner, "subtitle.fact", d, m1)]
    assert sorted(subs) == ["S1", "S1", "S2", "S2"]


async def test_renewal_switches_and_daily_share(insightWorld, monkeypatch):
    conn, owner, m2 = insightWorld.conn, insightWorld.owner, insightWorld.m2
    e = await downloadedRelease(conn, "Switch")
    await insight.publish(conn, owner, "release.truth", truthBody(e))
    await nearExpiry(conn, owner, "release.truth", e)
    await conn.execute(
        "INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'release.truth', FALSE)", m2
    )
    assert await insight.renewRecords(conn, owner) == 1, "a mesh whose own choice is off gets no renewal"
    assert len(await ownRecords(conn, owner, "release.truth", e, m2)) == 1
    await conn.execute("DELETE FROM mesh_share_overrides WHERE kind = 'release.truth'")
    await conn.execute("UPDATE mesh_settings SET share_truth = FALSE")
    assert await insight.renewRecords(conn, owner) == 0, "nothing with the share switch off"
    await conn.execute("UPDATE mesh_settings SET share_truth = TRUE, enabled = FALSE")
    assert await insight.renewRecords(conn, owner) == 0, "nothing with the mesh off"
    await conn.execute("UPDATE mesh_settings SET enabled = TRUE")
    assert await insight.renewRecords(conn, makeIdentity("Stranger")) == 0, "another identity renews nothing"

    recent = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_records WHERE author_key = $1 AND kind = 'release.truth' "
        "AND created_at > LOCALTIMESTAMP - INTERVAL '1 day'",
        owner.publicKey,
    )
    saved = records.KINDS["release.truth"]
    with monkeypatch.context() as patch:
        patch.setitem(
            records.KINDS,
            "release.truth",
            dataclasses.replace(saved, dailyLimit=int(recent / insight.RENEW_LIMIT_SHARE)),
        )
        assert await insight.renewRecords(conn, owner) == 0, "renewals stop at their share of the daily limit"
    assert await insight.renewRecords(conn, owner) == 1, "renews once the day leaves room"


# Season pack hints


async def test_season_pack_hints(meshWorld):
    conn, m1, uid = meshWorld.conn, meshWorld.m1, meshWorld.uid
    members = (meshWorld.bravo, meshWorld.charlie)
    profileId = await conn.fetchval(
        "INSERT INTO media_profiles (name, show_resolutions, safety_template, search_sort_preference, min_seeds, "
        "season_pack_preference) VALUES ('Zqfold unit profile', ARRAY['2160p', '1080p', '720p', '480p'], 'open', "
        "'seeders', 0, 'prefer') RETURNING id"
    )
    tmdb = 940000000 + secrets.randbelow(10_000_000)
    showId = await conn.fetchval(
        "INSERT INTO shows (title, tmdb_id, status, monitored, media_profile_id) "
        "VALUES ('Zqpack Unitshow', $1, 'continuing', TRUE, $2) RETURNING id",
        tmdb,
        profileId,
    )
    key = f"show:tmdb:{tmdb}"
    episodeHashes = {}
    for number in (1, 2, 3):
        path = f"/nonexistent/{WORD}/Zqpack Unitshow S01E0{number}.mkv"
        episodeId = await conn.fetchval(
            "INSERT INTO episodes (show_id, season_number, episode_number, monitored, has_file, file_path, file_size) "
            "VALUES ($1, 1, $2, TRUE, TRUE, $3, 1000000000) RETURNING id",
            showId,
            number,
            path,
        )
        await conn.execute(
            "INSERT INTO media_files (media_type, media_id, file_path, file_name, quality, codec, audio_codec, "
            "audio_channels, hdr) VALUES ('show', $1, $2, 'x.mkv', '720p', 'H264', 'AAC', 'stereo', FALSE)",
            showId,
            path,
        )
        episodeHashes[number] = newHash()
        await conn.execute(
            "INSERT INTO download_history (torrent_hash, media_type, media_id, episode_id, torrent_title, indexer, "
            "status, completed_at) VALUES ($1, 'show', $2, $3, $4, 'EZTV', 'completed', NOW())",
            episodeHashes[number],
            showId,
            episodeId,
            f"Zqpack Unitshow S01E0{number} 720p WEB-DL x264-OLD",
        )
    better, worse, same, otherSeason = (newHash() for _ in range(4))
    await addRelease(conn, better, "Zqpack Unitshow S01 1080p BluRay x265-NEW")
    await addRelease(conn, worse, "Zqpack Unitshow S01 480p WEB-DL x264-LOW")
    await addRelease(conn, same, "Zqpack Unitshow S01 720p WEB-DL x264-SAME")
    await addRelease(conn, otherSeason, "Zqpack Unitshow S02 1080p BluRay x265-NEW")

    def confirmBody(infoHash, season=1, episode=None):
        return {
            "info_hash": infoHash,
            "media": key,
            "season": season,
            "episode": episode,
            "outcome": "imported",
            "reason": None,
        }

    for member in members:
        for infoHash in (better, worse, same):
            await store(conn, m1, build(member, uid, "release.confirm", confirmBody(infoHash)))
        await store(conn, m1, build(member, uid, "release.confirm", confirmBody(otherSeason, season=2)))

    async def hintHashes():
        return [x["info_hash"] for x in await hints.computeHints(conn, "show", showId)]

    byHash = {x["info_hash"]: x for x in await hints.computeHints(conn, "show", showId)}
    hint = byHash.get(better, {})
    assert better in byHash, "a pack scoring higher than every episode file is a hint"
    assert (hint.get("season"), hint.get("episode"), hint.get("episodes")) == (1, None, 3)
    assert hint.get("current_quality") == "720p" and hint.get("score", 0) > hint.get("current_score", 0)
    assert worse not in byHash and same not in byHash and otherSeason not in byHash
    assert better in [x["info_hash"] for x in await hints.computeHints(conn)], "the whole library list holds it"

    await conn.execute(
        "UPDATE media_files SET quality = '2160p' WHERE file_path LIKE '%S01E02.mkv' AND media_id = $1", showId
    )
    assert better not in await hintHashes(), "not a hint while one episode has a better file"
    await conn.execute(
        "UPDATE media_files SET quality = '720p' WHERE file_path LIKE '%S01E02.mkv' AND media_id = $1", showId
    )

    await conn.execute("UPDATE media_profiles SET season_pack_preference = 'avoid' WHERE id = $1", profileId)
    assert better not in await hintHashes(), "a profile that avoids season packs gets no pack hint"
    await conn.execute("UPDATE media_profiles SET season_pack_preference = 'prefer' WHERE id = $1", profileId)

    await conn.execute(
        "UPDATE download_history SET torrent_hash = $1 WHERE torrent_hash = $2", better, episodeHashes[2]
    )
    assert better not in await hintHashes(), "a pack this instance downloaded an episode from is not a hint"
    await conn.execute(
        "UPDATE download_history SET torrent_hash = $1 WHERE torrent_hash = $2", episodeHashes[2], better
    )

    single = newHash()
    await addRelease(conn, single, "Zqpack Unitshow S01E01 1080p BluRay x265-ONE")
    for member in members:
        await store(conn, m1, build(member, uid, "release.confirm", confirmBody(single, episode=1)))
    episodeHint = next((x for x in await hints.computeHints(conn, "show", showId) if x["info_hash"] == single), {})
    assert episodeHint.get("episode") == 1 and episodeHint.get("episodes") is None
