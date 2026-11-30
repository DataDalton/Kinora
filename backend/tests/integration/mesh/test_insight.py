"""Mesh insight: the release.truth, title.match and subtitle.fact records, truth measured from imported files and its
privacy rules, members' agreement and its effect on scoring, title match hints, subtitle facts without subtitle text,
better release hints, and the cleanup when a member leaves. No download client is used and no download starts."""

import dataclasses
import hashlib
import json
import os
import secrets

import pytest

import app.services.automation.search_engine as engineModule
from app.services import release_matching
from app.services.indexers.base import TorrentRelease
from app.services.media_profile import MediaProfile, media_profile_service
from app.services.mesh import hints, insight, membership, node as nodeModule, preview, records, reports
from app.services.mesh import subtitles, titles, truth
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.workSupport import (
    addRelease,
    build,
    dailyLimit,
    h,
    kindsWithout,
    makeWorld,
    refusal,
    store,
    storeRefusal,
)

WORD = "zqinsightunit"


def meta(height=1080, codec="hevc", audio=(("eac3", 6, "eng"),), subs=("eng",), duration=7200.4):
    return {
        "quality": "2160p" if height >= 2000 else "1080p" if height >= 1000 else "720p",
        "duration": duration,
        "video": {"codec": codec, "width": 1920, "height": height, "bit_depth": 10, "dynamic_range": "SDR"},
        "audio": [{"codec": c, "channels": ch, "language": lang} for c, ch, lang in audio],
        "subtitles": [{"codec": "subrip", "language": lang} for lang in subs],
    }


def truthBody(infoHash, res="1080p", lang="en", media=None, matched=None, codec="hevc"):
    return {
        "info_hash": infoHash,
        "media": media,
        "season": None,
        "episode": None,
        "res": res,
        "codec": codec,
        "hdr": "sdr",
        "depth": 10,
        "audio": [{"codec": "eac3", "ch": 6, "lang": lang}],
        "subs": ["en"],
        "runtime": 7200,
        "matched": matched,
    }


def profile(resolutions=("2160p", "1080p", "720p"), languages=None):
    return MediaProfile(
        id=0,
        name="unit",
        search_sort_preference="seeders",
        safety_template="open",
        min_seeds=0,
        movie_resolutions=list(resolutions),
        movie_codecs=["x265", "x264"],
        languages=languages,
    )


def addInsightRelease(conn, infoHash, **kwargs):
    return addRelease(conn, infoHash, word=WORD, **kwargs)


@pytest.fixture
async def world(txConn, allowPrivateAddresses):
    owner = makeIdentity("Alpha")
    members = [makeIdentity(n) for n in ("Bravo", "Charlie", "Delta", "Echo")]
    return await makeWorld(txConn, owner, members, "Insight")


# Records

GOOD_TRUTH = truthBody("a" * 40, media="movie:tmdb:603", matched=True)


def test_release_truth_records(world):
    assert refusal(lambda: build(world.owner, world.uid, "release.truth", GOOD_TRUTH)) is None
    series = {**GOOD_TRUTH, "media": "show:tmdb:1396", "season": 1, "episode": 2}
    assert refusal(lambda: build(world.owner, world.uid, "release.truth", series)) is None


@pytest.mark.parametrize(
    "label, change",
    [
        ("a resolution word", {"res": "4K"}),
        ("an unknown video codec", {"codec": "x265"}),
        ("an unknown HDR name", {"hdr": "HDR"}),
        ("a bit depth of nine", {"depth": 9}),
        ("a language name", {"subs": ["English"]}),
        ("a subtitle language twice", {"subs": ["en", "en"]}),
        (
            "too many audio streams",
            {"audio": [{"codec": "aac", "ch": 2, "lang": "en"}] * (records.TRUTH_MAX_AUDIO + 1)},
        ),
        ("nothing measured", {"res": None, "codec": None, "audio": []}),
        ("a season of a movie", {"season": 1}),
        ("an episode without its season", {"media": "show:tmdb:1396", "episode": 2}),
        ("a season without an item", {"media": None, "season": 1}),
        ("a runtime past the bound", {"runtime": records.TRUTH_MAX_RUNTIME + 1}),
        ("a readable media name", {"media": "The Matrix"}),
    ],
)
def test_release_truth_refuses(world, label, change):
    body = {**GOOD_TRUTH, **change}
    assert refusal(lambda: build(world.owner, world.uid, "release.truth", body)) is not None, label


def test_title_match_records(world):
    match = {"info_hash": h(), "name": "a" * 64, "media": "movie:tmdb:129", "season": None, "episode": None}
    assert refusal(lambda: build(world.owner, world.uid, "title.match", match)) is None
    for label, change in (
        ("a readable release name", {"name": "Sen to Chihiro 2001"}),
        ("no item", {"media": None}),
        ("a season of a movie", {"season": 1}),
    ):
        body = {**match, **change}
        assert refusal(lambda: build(world.owner, world.uid, "title.match", body)) is not None, label


def test_subtitle_fact_records(world):
    sub = {
        "info_hash": h(),
        "provider": "podnapisi",
        "sub": "Ab12",
        "digest": None,
        "lang": "en",
        "sync": "hash",
        "season": None,
        "episode": None,
    }
    bundled = {**sub, "provider": "bundled", "sub": None, "digest": "b" * 64, "sync": "bundled"}
    assert refusal(lambda: build(world.owner, world.uid, "subtitle.fact", sub)) is None
    assert refusal(lambda: build(world.owner, world.uid, "subtitle.fact", bundled)) is None
    for label, body in (
        ("a bundled id", {**bundled, "sub": "x"}),
        ("a bundled one without its digest", {**bundled, "digest": None}),
        ("a provider without an id", {**sub, "sub": None}),
        ("a bundled sync from a provider", {**sub, "sync": "bundled"}),
        ("an unknown provider", {**sub, "provider": "example.com"}),
        ("an id with a path", {**sub, "sub": "../../etc/passwd"}),
        ("a language name", {**sub, "lang": "English"}),
    ):
        assert refusal(lambda: build(world.owner, world.uid, "subtitle.fact", body)) is not None, label


@pytest.mark.parametrize("kind", ["release.truth", "title.match", "subtitle.fact"])
def test_insight_kinds_have_limits_and_switches(kind):
    rule = records.KINDS[kind]
    assert rule.maxBytes > 0 and rule.dailyLimit > 0 and rule.maxLifetimeDays > 0
    assert kind in records.TORRENT_KINDS, "checked against the sharing rules"
    assert kind in reports.SWITCHES, "has a share and a use switch"


def test_reputation_and_hints_have_use_choices():
    assert set(reports.USE_CHOICES) == {"reputation", "hints"}


# Truth measured from the files


def test_truth_body_from_file_metadata():
    infoHash = h()
    audio = (("eac3", 6, "eng"), ("aac", 2, "jpn"), ("pcm_s16le", 2, "und"))
    body = truth.truthBody(
        meta(audio=audio), "Film 2020 2160p WEB-DL", infoHash, "movie:tmdb:5", sidecarLanguages=["fre"]
    )
    assert body["res"] == "1080p" and body["codec"] == "hevc" and body["depth"] == 10
    assert body["matched"] is False, "a 2160p title measured as 1080p does not match its claim"
    assert [a["lang"] for a in body["audio"]] == ["en", "ja", None]
    assert body["audio"][2]["codec"] == "pcm"
    assert body["subs"] == ["en", "fr"], "stream and imported file languages are joined"
    assert body["runtime"] == 7200
    assert body["season"] is None and body["episode"] is None
    signer = makeIdentity("x")
    assert refusal(lambda: records.build("c" * 32, "release.truth", signer.publicKey, body, signer.sign)) is None
    assert truth.truthBody(meta(), "Film 2020", infoHash)["matched"] is None, "a title claiming nothing"
    assert truth.truthBody(meta(), "Film 2020 1080p", infoHash)["matched"] is True
    assert truth.truthBody({"quality": None, "video": {}, "audio": []}, "x", infoHash) is None
    assert truth.normalizeLanguage("ger") == "de" and truth.normalizeLanguage("und") is None
    assert truth.normalizeLanguage("en") == "en"


# Publishing and privacy


async def test_publishing_truth_and_subtitles_keeps_private_releases_out(txConn, world):
    conn, owner, m1, m2 = txConn, world.owner, world.m1, world.m2
    shareable, privateFlag, privateSource, unknown = (h() for _ in range(4))
    await addInsightRelease(conn, shareable)
    await addInsightRelease(conn, privateFlag, private=True)
    await conn.execute(
        "INSERT INTO custom_indexers (name, base_url, kind, is_private) "
        "VALUES ('Unit Private Tracker', 'https://tracker.invalid', 'torznab', TRUE)"
    )
    await addInsightRelease(conn, privateSource, indexer="Unit Private Tracker", source="Unit Private Tracker")
    defaults = await conn.fetchrow(
        "SELECT share_truth, use_truth, share_title_matches, share_subtitles, use_reputation, use_hints FROM mesh_settings"
    )
    assert all(defaults.values()), "truth, title matches and subtitles are shared and used by default"

    await conn.execute(
        "UPDATE mesh_settings SET share_truth = FALSE, share_subtitles = FALSE, share_title_matches = FALSE"
    )
    assert await truth.noteImport(conn, shareable, None, None, meta(), "x 1080p", identity=owner) == 0
    await conn.execute(
        "UPDATE mesh_settings SET share_truth = TRUE, share_subtitles = TRUE, share_title_matches = TRUE"
    )
    assert await truth.noteImport(conn, shareable, None, None, meta(), "x 2160p", identity=owner) == 2
    assert await truth.noteImport(conn, shareable, None, None, meta(), "x 2160p", identity=owner) == 0
    for label, infoHash in (
        ("the private flag", privateFlag),
        ("a private tracker", privateSource),
        ("no source", unknown),
    ):
        assert await truth.noteImport(conn, infoHash, None, None, meta(), "x", identity=owner) == 0, label
        body = subtitles.providerBody(infoHash, "podnapisi", "X1", "en", {"hash"})
        assert await subtitles.publishBodies(conn, [body], owner) == 0, label
    leaked = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_records WHERE payload LIKE ANY($1::text[])",
        [f"%{privateFlag}%", f"%{privateSource}%", f"%{unknown}%"],
    )
    assert leaked == 0, "no record names a private release"
    keptPrivate = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_activity WHERE event = 'kept_private' AND kind = 'release.truth'"
    )
    assert keptPrivate >= 3

    await conn.execute(
        "INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'subtitle.fact', FALSE)", m2
    )
    other = h()
    await addInsightRelease(conn, other)
    body = subtitles.providerBody(other, "podnapisi", "P42", "fr", {"release_group"})
    assert await subtitles.publishBodies(conn, [body], owner) == 1
    meshes = [
        r["mesh_id"]
        for r in await conn.fetch(
            "SELECT mesh_id FROM mesh_records WHERE kind = 'subtitle.fact' AND payload LIKE $1", f"%{other}%"
        )
    ]
    assert meshes == [m1], "a mesh's own choice keeps subtitle facts out of it"
    await conn.execute("UPDATE mesh_settings SET share_subtitles = FALSE")
    await conn.execute(
        "UPDATE mesh_share_overrides SET share = TRUE WHERE mesh_id = $1 AND kind = 'subtitle.fact'", m2
    )
    third = h()
    await addInsightRelease(conn, third)
    body = subtitles.providerBody(third, "opensubtitlescom", "998877", "de", set())
    assert await subtitles.publishBodies(conn, [body], owner) == 1, "a mesh's own choice shares while global is off"
    await conn.execute("DELETE FROM mesh_share_overrides WHERE kind = 'subtitle.fact'")
    await conn.execute("UPDATE mesh_settings SET share_subtitles = TRUE")

    row = await conn.fetchrow(
        "SELECT mesh_id, kind, author_key, payload, signature FROM mesh_records WHERE kind = 'release.truth' "
        "AND author_key = $1 AND mesh_id = $2 AND payload LIKE $3",
        owner.publicKey,
        m1,
        f"%{shareable}%",
    )
    node = nodeModule.MeshNode()
    node.identity = owner
    assert len(await node.outgoingItems(conn, m1, [row])) == 1
    await conn.execute("UPDATE releases SET private_torrent = TRUE WHERE info_hash = $1", shareable)
    assert await node.outgoingItems(conn, m1, [row]) == [], "kept back once the torrent turns private"
    await conn.execute("UPDATE releases SET private_torrent = FALSE WHERE info_hash = $1", shareable)
    await conn.execute(
        "INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'release.truth', FALSE)", m1
    )
    assert await node.outgoingItems(conn, m1, [row]) == [], "kept back when the mesh's choice is off"
    await conn.execute("DELETE FROM mesh_share_overrides WHERE kind = 'release.truth'")
    await conn.execute("UPDATE mesh_settings SET enabled = FALSE")
    assert await node.outgoingItems(conn, m1, [row]) == []
    assert await truth.noteImport(conn, other, None, None, meta(height=720), "x", identity=owner) == 0
    await conn.execute("UPDATE mesh_settings SET enabled = TRUE")

    section = (await preview.sharePreview(conn, None)).get("insight") or {}
    assert {"truth", "title_matches", "subtitles", "reputation", "hints"} <= set(section), list(section)
    assert section["truth"]["records"] >= 1 and section["truth"]["sent"] >= 1, str(section.get("truth"))
    assert section["subtitles"]["records"] >= 1


# Agreement and scoring


async def truthFrom(conn, world, member, infoHash, **kwargs):
    return await store(conn, world.m1, build(member, world.uid, "release.truth", truthBody(infoHash, **kwargs)))


async def test_member_agreement_changes_scoring(txConn, world):
    conn, owner = txConn, world.owner
    bravo, charlie, delta, _echo = world.members
    fake, single, split, honest = (h() for _ in range(4))
    for infoHash in (fake, single, split, honest):
        await addInsightRelease(conn, infoHash)
    await truthFrom(conn, world, bravo, fake, res="1080p", matched=False)
    await truthFrom(conn, world, charlie, fake, res="1080p", matched=False)
    await truthFrom(conn, world, bravo, single, res="720p")
    await truthFrom(conn, world, bravo, split, res="1080p")
    await truthFrom(conn, world, charlie, split, res="720p")
    await store(conn, world.m1, build(owner, world.uid, "release.truth", truthBody(honest, res="720p")))
    await truthFrom(conn, world, delta, honest, res="2160p")
    found = await truth.consensus(conn, [fake, single, split, honest])
    assert found.get(fake, {}).get("res") == "1080p", "two members agreeing count"
    assert "res" not in found.get(single, {}), "one member alone does not count"
    assert "res" not in found.get(split, {}), "an even split does not count"
    assert "res" not in found.get(honest, {}), "this instance's own measurement is not counted"
    assert found[fake].get("audio_languages") == ["en"]

    prof = profile()

    def release(title, infoHash, quality):
        return TorrentRelease(title=title, info_hash=infoHash, indexer="YTS", seeders=10, quality=quality)

    claimed = release("Unit Film 2020 2160p WEB-DL x265-GRP", fake, "2160p")
    real = release("Unit Film 2020 2160p WEB-DL x265-OTHER", h(), "2160p")
    before = media_profile_service.score_release(claimed, prof, None, None, "movie")
    assert before == media_profile_service.score_release(real, prof, None, None, "movie")
    truth.annotate([claimed, real], found)
    assert media_profile_service.score_release(claimed, prof, None, None, "movie") < before
    assert media_profile_service.select_best_release([claimed, real], prof, None, None, "movie") is real
    oneSource = release("Unit Film 2020 720p WEB-DL x264-GRP", single, "720p")
    plain = dataclasses.replace(oneSource)
    truth.annotate([oneSource], found)
    assert media_profile_service.score_release(oneSource, prof, None, None, "movie") == (
        media_profile_service.score_release(plain, prof, None, None, "movie")
    ), "a single member's measurement does not change the score"

    strict = profile(resolutions=("2160p",))
    assert media_profile_service.score_release(claimed, strict, None, None, "movie") >= 0, "the title still passes"
    mislabeled = release("Unit Film 2020 720p WEB-DL x265-GRP", fake, "720p")
    truth.annotate([mislabeled], {fake: {**found[fake], "res": "2160p"}})
    assert media_profile_service.score_release(mislabeled, strict, None, None, "movie") == -1.0, "never lets one pass"
    japanese = release("Unit Film 2020 1080p WEB-DL x265-GRP", fake, "1080p")
    truth.annotate([japanese], found)
    languages = profile(languages=["ja"])
    assert media_profile_service._meets_minimum_requirements(japanese, languages, "movie") is False
    view = truth.scoringView(claimed, prof, "movie")
    assert view.quality == "1080p" and view.title == claimed.title and view.size == claimed.size
    assert claimed.quality == "2160p", "the scoring view leaves the release itself alone"

    hint = truth.searchHint(found[fake], claimed.title)
    assert hint and hint["verified"].startswith("1080p") and "English audio" in hint["verified"], str(hint)
    assert "Title says 2160p, members measured 1080p" in hint["mismatches"]
    await truthFrom(conn, world, bravo, single, res="1080p", lang="ja")
    await truthFrom(conn, world, charlie, single, res="1080p", lang="ja")
    jp = truth.searchHint((await truth.consensus(conn, [single]))[single], "Unit Film 2020 1080p WEB-DL")
    assert any(m.startswith("No English audio") for m in jp["mismatches"]), str(jp)
    await conn.execute("UPDATE mesh_settings SET use_truth = FALSE")
    assert await truth.consensus(conn, [fake]) == {}


# Title matches


async def test_title_match_hints(txConn, world):
    conn, owner = txConn, world.owner
    bravo, charlie = world.members[:2]
    tmdb = 900000000 + secrets.randbelow(10_000_000)
    other = tmdb + 1
    movieId = await conn.fetchval(
        "INSERT INTO movies (title, tmdb_id, has_file, monitored, status, release_date) "
        "VALUES ('Zqspirited Unitaway', $1, FALSE, TRUE, 'wanted', '2001-07-20') RETURNING id",
        tmdb,
    )
    await conn.execute(
        "INSERT INTO movies (title, tmdb_id, has_file, monitored, status) "
        "VALUES ('Zqother Unitfilm Picture', $1, FALSE, TRUE, 'wanted')",
        other,
    )
    unusual, common, elsewhere = h(), h(), h()
    unusualName = "Zqsen Zqchihiro Kamikakushi 2001 1080p BluRay x264-GRP"
    await addInsightRelease(conn, unusual, title=unusualName)
    await addInsightRelease(conn, common, title="Zqspirited Unitaway 2001 1080p BluRay x264-GRP")
    await addInsightRelease(conn, elsewhere, title="Zqother Unitfilm Picture 2001 1080p BluRay x264-GRP")
    key = f"movie:tmdb:{tmdb}"
    assert await titles.noteMatch(conn, unusual, unusualName, "movie", movieId, identity=owner) == 2
    assert (
        await titles.noteMatch(conn, common, "Zqspirited Unitaway 2001 1080p", "movie", movieId, identity=owner) == 0
    ), "a match the local matcher would have made is not published"
    payload = await conn.fetchval(
        "SELECT payload FROM mesh_records WHERE kind = 'title.match' AND payload LIKE $1 LIMIT 1", f"%{unusual}%"
    )
    body = json.loads(payload)["body"]
    assert body["name"] == titles.nameDigest(unusualName) and "Kamikakushi" not in json.dumps(body)

    def matchBody(infoHash, name, media):
        return {
            "info_hash": infoHash,
            "name": titles.nameDigest(name),
            "media": media,
            "season": None,
            "episode": None,
        }

    await store(conn, world.m1, build(bravo, world.uid, "title.match", matchBody(unusual, unusualName, key)))
    assert unusual not in (await titles.lookup(conn, [unusual]))["hashes"], "one member's match does not count"
    await store(conn, world.m1, build(charlie, world.uid, "title.match", matchBody(unusual, unusualName, key)))
    found = await titles.lookup(conn, [unusual], [titles.nameDigest(unusualName)])
    assert found["hashes"].get(unusual) == (key, 2)
    assert found["names"].get(titles.nameDigest(unusualName)) == (key, 2), "found by the name digest too"
    for member in (bravo, charlie):
        body = matchBody(elsewhere, "Zqother Unitfilm Picture 2001", key)
        await store(conn, world.m1, build(member, world.uid, "title.match", body))

    target = release_matching.MatchTarget(kind="movie", titles=["Zqspirited Unitaway"], year=2001, mediaKey=key)
    prof = profile()

    def release(title, infoHash):
        return TorrentRelease(title=title, info_hash=infoHash, indexer="YTS", seeders=10, quality="1080p")

    hinted = release(unusualName, unusual)
    copy = release(unusualName, h())
    wrongYear = release("Zqsen Zqchihiro Kamikakushi 1987 1080p BluRay x264-GRP", unusual)
    confident = release("Zqother Unitfilm Picture 2001 1080p BluRay x264-GRP", elsewhere)
    local = release("Zqspirited Unitaway 2001 1080p BluRay x264-GRP", common)
    engine = engineModule.search_engine

    def select(candidate, matchTarget=target):
        return engine._filter_and_select([candidate], prof, "movie", None, None, None, matchTarget)

    assert select(hinted) is None, "without a hint the local matcher refuses the unusual name"
    allHints = await titles.lookup(
        conn, [unusual, elsewhere, common], [titles.nameDigest(r.title) for r in (copy, wrongYear)]
    )
    candidates = [hinted, copy, wrongYear, confident, local]
    titles.annotate(candidates, allHints)
    await titles.markLocalMatches(conn, candidates)
    assert select(hinted) is hinted, "two members agreeing make the unusual name count"
    assert select(copy) is copy, "a copy under another hash is matched by its name digest"
    assert select(wrongYear) is None, "a hint never lifts the year check"
    assert select(confident) is None, "a hint never moves a confident local match to another item"
    assert select(hinted, dataclasses.replace(target, mediaKey=f"movie:tmdb:{other}")) is None
    assert select(local) is local
    await conn.execute("UPDATE mesh_settings SET use_title_matches = FALSE")
    assert (await titles.lookup(conn, [unusual]))["hashes"] == {}


# Subtitle facts


async def test_subtitle_facts_carry_no_text(txConn, world, tmp_path):
    conn, owner = txConn, world.owner
    bravo, charlie = world.members[:2]
    infoHash = h()
    await addInsightRelease(conn, infoHash)
    path = tmp_path / "Unit Film (2020).eng.srt"
    text = b"1\n00:00:01,000 --> 00:00:02,000\nZqunitline secret words\n"
    path.write_bytes(text)
    body = subtitles.bundledBody(infoHash, str(path))
    assert body and body["digest"] == hashlib.sha256(text).hexdigest() and body["lang"] == "en"
    assert "Zqunitline" not in json.dumps(body) and set(body) == set(records.KINDS["subtitle.fact"].fields)
    written = await subtitles.noteBundled(conn, infoHash, [(str(path), None, None)], identity=owner)
    payloads = [
        r["payload"]
        for r in await conn.fetch(
            "SELECT payload FROM mesh_records WHERE kind = 'subtitle.fact' AND payload LIKE $1", f"%{body['digest']}%"
        )
    ]
    assert written >= 1 and payloads
    assert all("Zqunitline" not in p for p in payloads)
    assert subtitles.bundledBody(infoHash, os.path.join(str(tmp_path), "Unit Film.srt")) is None
    assert subtitles.languageFromFileName("Movie.English.forced.srt") == "en"
    assert subtitles.languageFromFileName("2_French.srt") == "fr"

    provider = subtitles.providerBody(infoHash, "podnapisi", "zQ7x", "eng", {"hash", "title"}, content=text)
    assert provider["sync"] == "hash" and provider["lang"] == "en" and provider["sub"] == "zQ7x"
    assert provider["digest"] == hashlib.sha256(text).hexdigest() and "Zqunitline" not in json.dumps(provider)
    assert subtitles.providerBody(infoHash, "somesite", "1", "en") is None
    for member in (bravo, charlie):
        await store(conn, world.m1, build(member, world.uid, "subtitle.fact", {**provider, "digest": None}))
    french = {**provider, "digest": None, "sub": "other1", "sync": "title", "lang": "fr"}
    await store(conn, world.m1, build(bravo, world.uid, "subtitle.fact", french))
    shown = (await subtitles.facts(conn, [infoHash])).get(infoHash) or []
    assert shown and shown[0]["members"] == 2 and shown[0]["sync"] == "hash", "most members first"
    assert all(len(e["subject"]) <= 12 for e in shown), "only a prefix of the id is shown"
    assert all(e["provider"] != "bundled" for e in shown), "own facts are not listed"
    await conn.execute("UPDATE mesh_settings SET use_subtitles = FALSE")
    assert await subtitles.facts(conn, [infoHash]) == {}


# Better release hints


async def test_better_release_hints(txConn, world):
    conn = txConn
    bravo, charlie, delta, _echo = world.members
    profileId = await conn.fetchval(
        "INSERT INTO media_profiles (name, movie_resolutions, safety_template, search_sort_preference, min_seeds) "
        "VALUES ('Zqinsight unit profile', ARRAY['2160p', '1080p', '720p'], 'open', 'seeders', 0) RETURNING id"
    )
    tmdb = 910000000 + secrets.randbelow(10_000_000)
    path = f"/nonexistent/{WORD}/Zqhint Unitmovie (2019).mkv"
    movieId = await conn.fetchval(
        "INSERT INTO movies (title, tmdb_id, has_file, monitored, status, release_date, file_path, file_size, "
        "media_profile_id) VALUES ('Zqhint Unitmovie', $1, TRUE, TRUE, 'completed', '2019-05-01', $2, 1000000000, $3) "
        "RETURNING id",
        tmdb,
        path,
        profileId,
    )
    await conn.execute(
        "INSERT INTO media_files (media_type, media_id, file_path, file_name, quality, codec, audio_codec, "
        "audio_channels, hdr) VALUES ('movie', $1, $2, 'x.mkv', '720p', 'H264', 'AAC', 'stereo', FALSE)",
        movieId,
        path,
    )
    await conn.execute(
        "INSERT INTO download_history (torrent_hash, media_type, media_id, torrent_title, indexer, status, completed_at) "
        "VALUES ($1, 'movie', $2, 'Zqhint Unitmovie 2019 720p WEB-DL x264-OLD', 'YTS', 'completed', NOW())",
        h(),
        movieId,
    )
    better, worse, lonely, fakeBetter = (h() for _ in range(4))
    await addInsightRelease(conn, better, title="Zqhint Unitmovie 2019 1080p BluRay x265-NEW")
    await addInsightRelease(conn, worse, title="Zqhint Unitmovie 2019 480p WEB-DL x264-LOW")
    await addInsightRelease(conn, lonely, title="Zqhint Unitmovie 2019 2160p WEB-DL x265-ONE")
    await addInsightRelease(conn, fakeBetter, title="Zqhint Unitmovie 2019 2160p WEB-DL x265-FAKE")
    key = f"movie:tmdb:{tmdb}"

    def confirmBody(infoHash):
        return {
            "info_hash": infoHash,
            "media": key,
            "season": None,
            "episode": None,
            "outcome": "imported",
            "reason": None,
        }

    for member in (bravo, charlie):
        for infoHash in (better, worse, fakeBetter):
            await store(conn, world.m1, build(member, world.uid, "release.confirm", confirmBody(infoHash)))
        measured = truthBody(fakeBetter, res="720p", media=key, matched=False, codec="h264")
        await store(conn, world.m1, build(member, world.uid, "release.truth", measured))
    await store(conn, world.m1, build(bravo, world.uid, "release.confirm", confirmBody(lonely)))
    historyBefore = await conn.fetchval("SELECT COUNT(*) FROM download_history")
    statusBefore = await conn.fetchval("SELECT status FROM movies WHERE id = $1", movieId)

    found = await hints.computeHints(conn, "movie", movieId)
    hashes = [x["info_hash"] for x in found]
    assert better in hashes, "a release members imported that scores higher than the file"
    assert worse not in hashes, "a release scoring lower than the file"
    assert lonely not in hashes, "a release only one member has"
    assert fakeBetter not in hashes, "a 2160p title members measured as 720p"
    hint = next(x for x in found if x["info_hash"] == better)
    assert hint["media_id"] == movieId and hint["score"] > hint["current_score"] and hint["current_quality"] == "720p"
    assert await conn.fetchval("SELECT COUNT(*) FROM download_history") == historyBefore, "no download starts"
    assert await conn.fetchval("SELECT status FROM movies WHERE id = $1", movieId) == statusBefore
    assert better in [x["info_hash"] for x in await hints.computeHints(conn)], "the whole library list holds it"
    await store(conn, world.m1, build(delta, world.uid, "malware", {"info_hash": better, "reason": "executable"}))
    assert better not in [x["info_hash"] for x in await hints.computeHints(conn, "movie", movieId)], "malware"
    await conn.execute("DELETE FROM mesh_malware_reports WHERE info_hash = $1", better)
    await conn.execute("INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'hints', FALSE)", world.m1)
    assert await hints.computeHints(conn, "movie", movieId) == [], "a mesh whose own choice is off"
    await conn.execute("DELETE FROM mesh_share_overrides WHERE kind = 'hints'")
    await conn.execute("UPDATE mesh_settings SET use_hints = FALSE")
    assert await hints.computeHints(conn, "movie", movieId) == []
    await conn.execute("UPDATE mesh_settings SET use_hints = TRUE, enabled = FALSE")
    assert await hints.computeHints(conn, "movie", movieId) == []


# Old versions, limits and cleanup


async def test_previous_version_relays_without_applying(txConn, world):
    bravo = world.members[0]
    body = {
        "info_hash": h(),
        "provider": "bundled",
        "sub": None,
        "digest": "e" * 64,
        "lang": "en",
        "sync": "bundled",
        "season": None,
        "episode": None,
    }
    record = build(bravo, world.uid, "subtitle.fact", body)
    with kindsWithout(records.INSIGHT_KINDS):
        parsed = records.parse(record.payload, record.signature)
        assert not parsed.known
        assert await store(txConn, world.m1, parsed), "an older node stores it to relay"
    applied = await txConn.fetchval("SELECT COUNT(*) FROM mesh_subtitle_facts WHERE digest = $1", "e" * 64)
    assert applied == 0


async def test_release_truth_daily_limit(txConn, world):
    echo = world.members[3]
    already = await txConn.fetchval(
        "SELECT COUNT(*) FROM mesh_records WHERE author_key = $1 AND kind = 'release.truth'", echo.publicKey
    )
    with dailyLimit("release.truth", already + 1):
        await store(txConn, world.m1, build(echo, world.uid, "release.truth", truthBody(h())))
        second = await storeRefusal(txConn, world.m1, build(echo, world.uid, "release.truth", truthBody(h())))
    assert second == "author passed the daily limit for release.truth"


async def insightCounts(conn, key):
    return await conn.fetchrow(
        """
        SELECT (SELECT COUNT(*) FROM mesh_release_truth WHERE author_key = $1) AS truth,
               (SELECT COUNT(*) FROM mesh_title_matches WHERE author_key = $1) AS titles,
               (SELECT COUNT(*) FROM mesh_subtitle_facts WHERE author_key = $1) AS subtitles
        """,
        key,
    )


async def test_leaving_members_take_their_insight(txConn, world):
    conn, owner = txConn, world.owner
    bravo, charlie, delta, _echo = world.members
    infoHash = h()
    await addInsightRelease(conn, infoHash)
    match = {"info_hash": infoHash, "name": "d" * 64, "media": "movie:tmdb:1", "season": None, "episode": None}
    fact = {
        "info_hash": infoHash,
        "provider": "podnapisi",
        "sub": "c1",
        "digest": None,
        "lang": "en",
        "sync": "title",
        "season": None,
        "episode": None,
    }
    for member in (bravo, charlie, delta):
        await store(conn, world.m1, build(member, world.uid, "release.truth", truthBody(infoHash)))
        await store(conn, world.m1, build(member, world.uid, "title.match", match))
        await store(conn, world.m1, build(member, world.uid, "subtitle.fact", fact))
    assert all(v > 0 for v in (await insightCounts(conn, bravo.publicKey)).values())
    await membership.revokeMember(conn, owner, world.m1, bravo.publicKey)
    assert all(v == 0 for v in (await insightCounts(conn, bravo.publicKey)).values()), "removing a member"
    await store(conn, world.m1, build(charlie, world.uid, "forget", {}))
    assert all(v == 0 for v in (await insightCounts(conn, charlie.publicKey)).values()), "a forget request"
    await store(conn, world.m1, build(delta, world.uid, "key.revoke", {}))
    assert all(v == 0 for v in (await insightCounts(conn, delta.publicKey)).values()), "a self revoke"
    await conn.execute("UPDATE mesh_release_truth SET expires_at = NOW() - INTERVAL '1 second'")
    await insight.removeExpired(conn)
    assert await conn.fetchval("SELECT COUNT(*) FROM mesh_release_truth") == 0, "expired rows are removed"
