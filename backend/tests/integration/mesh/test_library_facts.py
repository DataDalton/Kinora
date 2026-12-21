"""Mesh facts about library files: media.markers and subtitle.offset records published by release hash and file size,
kept out of meshes for private releases and when their switch is off, received markers filling media_markers with
source mesh below local analysis and giving way to it, received subtitle delays suggested for the same tracks, and
the cleanup when a member leaves. No download client is used and no download starts."""

import json

import pytest

from app.services.media_analysis import store as analysisStore
from app.services.media_analysis.markers import Marker
from app.services.mesh import insight, markers, membership, offsets, preview, records
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.workSupport import addRelease, build, h, makeWorld, refusal, store

WORD = "zqlibraryfacts"
SIZE = 734_003_200


@pytest.fixture
async def world(txConn, allowPrivateAddresses):
    owner = makeIdentity("Alpha")
    members = [makeIdentity(n) for n in ("Bravo", "Charlie", "Delta")]
    return await makeWorld(txConn, owner, members, "Facts")


async def libraryFile(conn, infoHash, size=SIZE, streams=None, path=None):
    """A media_files row of a movie video imported from the torrent infoHash, returning its id."""
    path = path or f"/kinora/media/Facts/{infoHash[:8]}.mkv"
    fileId = await conn.fetchval(
        "INSERT INTO media_files (media_type, media_id, file_path, file_size, duration_seconds, streams) "
        "VALUES ('movie', 1, $1, $2, 1500, $3::text::jsonb) RETURNING id",
        path,
        size,
        json.dumps(streams or []),
    )
    await conn.execute(
        "INSERT INTO release_files (file_path, info_hash, media_type, media_id) VALUES ($1, $2, 'movie', 1)",
        path,
        infoHash,
    )
    return fileId


def markersBody(infoHash, intro=(60_000, 150_000), credits=None, size=SIZE):
    entries = [{"kind": "intro", "start": intro[0], "end": intro[1]}]
    if credits:
        entries.append({"kind": "credits", "start": credits[0], "end": credits[1]})
    return {"info_hash": infoHash, "size": size, "markers": entries}


async def fileMarkers(conn, fileId):
    rows = await conn.fetch(
        "SELECT kind, start_seconds, end_seconds, confidence, source FROM media_markers WHERE media_file_id = $1 "
        "ORDER BY kind, source",
        fileId,
    )
    return [(r["kind"], r["start_seconds"], r["end_seconds"], r["confidence"], r["source"]) for r in rows]


def test_kinds_have_limits_switches_and_privacy_checks():
    for kind in ("media.markers", "subtitle.offset"):
        rule = records.KINDS[kind]
        assert rule.dailyLimit > 0 and rule.maxLifetimeDays > 0
        assert kind in records.TORRENT_KINDS and kind in records.INSIGHT_KINDS
        assert kind in insight.TABLES and kind in insight.RENEW_SUBJECTS


def test_offset_records_refuse_names_and_text(world):
    good = {"info_hash": h(), "size": 10, "track": "s:2", "lang": "en", "offset": 1200}
    assert refusal(lambda: build(world.owner, world.uid, "subtitle.offset", good)) is None
    for label, change in (
        ("a file name", {"track": "f:Movie.en.srt"}),
        ("a path", {"track": "../../etc/passwd"}),
        ("a language name", {"lang": "English"}),
        ("a delay past the bound", {"offset": records.SUBTITLE_OFFSET_MAX_MS + 1}),
        ("a delay as a float", {"offset": 1.5}),
    ):
        body = {**good, **change}
        assert refusal(lambda: build(world.owner, world.uid, "subtitle.offset", body)) is not None, label


async def test_publishing_markers_and_delays_keeps_private_releases_out(txConn, world):
    conn, owner = txConn, world.owner
    shareable, privateFlag = h(), h()
    await addRelease(conn, shareable, word=WORD)
    await addRelease(conn, privateFlag, word=WORD, private=True)
    defaults = await conn.fetchrow(
        "SELECT share_markers, use_markers, share_subtitle_offsets, use_subtitle_offsets FROM mesh_settings"
    )
    assert all(defaults.values()), "on by default like the other insight switches"
    published = await libraryFile(conn, shareable, streams=[{"type": "subtitle", "index": 2, "language": "eng"}])
    hidden = await libraryFile(conn, privateFlag)
    for fileId in (published, hidden):
        await analysisStore.replaceMarkers(
            conn,
            fileId,
            [Marker("intro", 61.0, 150.5, 0.8, "fingerprint"), Marker("credits", 1400.0, 1500.0, 0.5, "blackframes")],
        )

    await conn.execute("UPDATE mesh_settings SET share_markers = FALSE, share_subtitle_offsets = FALSE")
    assert await markers.noteAnalyzed(conn, published, owner) == 0
    assert await offsets.noteOffset(conn, published, {"index": 2, "language": "eng"}, 900) == 0
    await conn.execute("UPDATE mesh_settings SET share_markers = TRUE, share_subtitle_offsets = TRUE")

    assert await markers.noteAnalyzed(conn, published, owner) == 2, "both meshes"
    assert await markers.noteAnalyzed(conn, published, owner) == 0, "the same record is not written twice"
    assert await markers.noteAnalyzed(conn, hidden, owner) == 0
    payload = await conn.fetchval(
        "SELECT payload FROM mesh_records WHERE kind = 'media.markers' AND author_key = $1 LIMIT 1", owner.publicKey
    )
    assert '"start":61000' in payload and "credits" not in payload, "only markers confident enough for a skip"

    from app.services.mesh import identity as identityModule

    async def ownerIdentity(create=False, conn=None):
        return owner

    original = identityModule.loadIdentity
    identityModule.loadIdentity = ownerIdentity
    try:
        assert await offsets.noteOffset(conn, published, {"index": 2, "language": "eng"}, 900) == 2
        assert await offsets.noteOffset(conn, hidden, {"index": 2, "language": "eng"}, 900) == 0
        assert await offsets.noteOffset(conn, published, {"external": True, "path": "/nonexistent.srt"}, 5) == 0
    finally:
        identityModule.loadIdentity = original
    leaked = await conn.fetchval("SELECT COUNT(*) FROM mesh_records WHERE payload LIKE $1", f"%{privateFlag}%")
    assert leaked == 0, "no record names a private release"
    section = (await preview.sharePreview(conn, None)).get("insight") or {}
    assert section["markers"]["records"] >= 1 and section["subtitle_offsets"]["records"] >= 1, str(section)


async def test_received_markers_fill_below_local_analysis(txConn, world):
    conn = txConn
    bravo, charlie, delta = world.members
    infoHash = h()
    await addRelease(conn, infoHash, word=WORD)
    fileId = await libraryFile(conn, infoHash)
    other = await libraryFile(conn, infoHash, size=SIZE + 1, path=f"/kinora/media/Facts/{infoHash[:8]}-other.mkv")

    await store(
        conn, world.m1, build(bravo, world.uid, "media.markers", markersBody(infoHash, credits=(1_400_000, 1_480_000)))
    )
    assert await fileMarkers(conn, fileId) == [
        ("credits", 1400.0, 1480.0, markers.MEMBER_CONFIDENCE, "mesh"),
        ("intro", 60.0, 150.0, markers.MEMBER_CONFIDENCE, "mesh"),
    ]
    assert await fileMarkers(conn, other) == [], "a file of another size is another file"

    await store(
        conn, world.m1, build(charlie, world.uid, "media.markers", markersBody(infoHash, intro=(61_000, 151_000)))
    )
    intro = [m for m in await fileMarkers(conn, fileId) if m[0] == "intro"]
    assert intro == [("intro", 60.5, 150.5, markers.AGREED_CONFIDENCE, "mesh")], "two members agree"

    await store(
        conn, world.m1, build(delta, world.uid, "media.markers", markersBody(infoHash, intro=(300_000, 390_000)))
    )
    intro = [m for m in await fileMarkers(conn, fileId) if m[0] == "intro"]
    assert intro[0][3] == markers.AGREED_CONFIDENCE, "the larger group wins over one member"

    await analysisStore.replaceMarkers(conn, fileId, [Marker("credits", 1390.0, 1500.0, 0.9, "fingerprint")])
    assert await fileMarkers(conn, fileId) == [
        ("credits", 1390.0, 1500.0, 0.9, "fingerprint"),
        ("intro", 60.5, 150.5, markers.AGREED_CONFIDENCE, "mesh"),
    ], "local analysis replaces the kind it found and keeps the mesh marker of the other"
    assert await markers.fillFiles(conn, [fileId]) == 1
    kinds = {(m[0], m[4]) for m in await fileMarkers(conn, fileId)}
    assert ("credits", "mesh") not in kinds, "a kind analysis found is never filled from the mesh"

    await conn.execute("UPDATE mesh_settings SET use_markers = FALSE")
    await markers.fillFiles(conn, [fileId])
    assert [m for m in await fileMarkers(conn, fileId) if m[4] == "mesh"] == [], "the use switch takes them out"
    await conn.execute("UPDATE mesh_settings SET use_markers = TRUE")
    await markers.fillFiles(conn, [fileId])

    await membership.revokeMember(conn, world.owner, world.m1, charlie.publicKey)
    intro = [m for m in await fileMarkers(conn, fileId) if m[0] == "intro"]
    assert intro == [], "without charlie, bravo and delta disagree"
    await membership.revokeMember(conn, world.owner, world.m1, delta.publicKey)
    intro = [m for m in await fileMarkers(conn, fileId) if m[0] == "intro"]
    assert intro == [("intro", 60.0, 150.0, markers.MEMBER_CONFIDENCE, "mesh")], "filled again from what is left"


async def test_received_delays_are_suggested_per_track(txConn, world, tmp_path):
    conn = txConn
    bravo, charlie, delta = world.members
    infoHash = h()
    await addRelease(conn, infoHash, word=WORD)
    sidecar = tmp_path / "Movie.en.srt"
    sidecar.write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
    streams = [
        {"type": "subtitle", "index": 3, "language": "eng"},
        {"type": "subtitle", "external": True, "path": str(sidecar), "language": "eng"},
    ]
    fileId = await libraryFile(conn, infoHash, streams=streams)
    sidecarTrack = await offsets.trackIdentity(streams[1])

    def delay(track, offsetMs):
        return {"info_hash": infoHash, "size": SIZE, "track": track, "lang": "en", "offset": offsetMs}

    await store(conn, world.m1, build(bravo, world.uid, "subtitle.offset", delay("s:3", 1200)))
    await store(conn, world.m1, build(charlie, world.uid, "subtitle.offset", delay("s:3", 1300)))
    await store(conn, world.m1, build(delta, world.uid, "subtitle.offset", delay("s:3", -4000)))
    await store(conn, world.m1, build(bravo, world.uid, "subtitle.offset", delay(sidecarTrack, -700)))
    found = await offsets.suggestions(conn, fileId, streams)
    assert found == {
        "s:3": {"offsetMs": 1250, "members": 2},
        "f:Movie.en.srt": {"offsetMs": -700, "members": 1},
    }
    await conn.execute("UPDATE mesh_settings SET use_subtitle_offsets = FALSE")
    assert await offsets.suggestions(conn, fileId, streams) == {}
    await conn.execute("UPDATE mesh_settings SET use_subtitle_offsets = TRUE")

    await membership.revokeMember(conn, world.owner, world.m1, bravo.publicKey)
    left = await conn.fetchval("SELECT COUNT(*) FROM mesh_subtitle_offsets WHERE author_key = $1", bravo.publicKey)
    assert left == 0, "a removed member's delays go with it"
    assert await offsets.suggestions(conn, fileId, streams) == {}, "charlie and delta disagree"
