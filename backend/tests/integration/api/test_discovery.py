"""Discovery routes of Watch mode. Person pages list library titles through the credit index and mark the rest of a
filmography requestable, Up Later mixes library and requested titles and links arrivals, catch-up plans spread the
episodes left over the days before a premiere, quick picks and the picker filter by length, genre and what the
profile has seen, Because You Watched rows rank titles that share people and keywords, quote search finds lines in
sidecar and embedded subtitles, and the year in review sums the profile's play history and stays private until
shared."""

import os
import subprocess
import uuid
from datetime import date, datetime, timedelta

import pytest

from app.services.discovery import people, quotes
from tests.integration.api.librarySupport import insertRow
from tests.integration.api.watchSupport import (
    ACTION,
    PLAY_ALL,
    VIEW_ALL,
    account,
    library,
    ours,
    setProgress,
    watchApi,
)

ALL = VIEW_ALL + PLAY_ALL + ["movies.request", "shows.request"]

__all__ = ["account", "library"]


def rowById(home, rowId):
    return next((row for row in home["rows"] if row["id"] == rowId), None)


@pytest.fixture
async def extras(pool, library):
    """Movies that share people, keywords and genres with the library's Wtst Alpha Action."""
    ids = {}
    common = {"status": "downloaded", "monitored": True, "has_file": True}
    ids["sameDirector"] = await insertRow(
        pool,
        "movies",
        title="Wtst Zeta Director",
        genres=["Wtst Other"],
        directors=[{"id": 1, "name": "Wtst Director"}],
        runtime=85,
        rating=5.0,
        tmdb_id=660001,
        **common,
    )
    ids["sameKeyword"] = await insertRow(
        pool,
        "movies",
        title="Wtst Eta Keyword",
        genres=["Wtst Other"],
        keywords=["heist"],
        runtime=88,
        rating=9.0,
        **common,
    )
    ids["unrelated"] = await insertRow(
        pool, "movies", title="Wtst Theta Unrelated", genres=["Wtst Other"], runtime=80, **common
    )
    ids["longOne"] = await insertRow(
        pool,
        "movies",
        title="Wtst Iota Long",
        genres=[ACTION],
        runtime=150,
        top_cast=[{"id": 2, "name": "Wtst Actor"}],
        **common,
    )
    from app.services.watch import rows as watchRows

    watchRows.clearLibraryGenreCache()
    yield ids
    await pool.execute("DELETE FROM movies WHERE id = ANY($1::int[])", list(ids.values()))


async def test_person_page_lists_library_titles_and_marks_the_filmography(pool, library, extras, account, monkeypatch):
    async def fakePerson(personId):
        assert personId == 2
        return {
            "name": "Wtst Actor Full",
            "profile_path": "/p.jpg",
            "biography": "Acts.",
            "known_for_department": "Acting",
            "combined_credits": {
                "cast": [
                    {
                        "id": 660001,
                        "media_type": "movie",
                        "title": "Wtst Zeta Director",
                        "character": "Lead",
                        "popularity": 5,
                    },
                    {
                        "id": 660002,
                        "media_type": "movie",
                        "title": "Wtst Elsewhere",
                        "release_date": "2010-01-01",
                        "popularity": 9,
                    },
                    {"id": 660003, "media_type": "tv", "name": "Wtst Talk Show", "character": "", "episode_count": 1},
                    {"id": 660004, "media_type": "tv", "name": "Wtst Series", "character": "Self", "popularity": 1},
                ],
                "crew": [{"id": 660005, "media_type": "movie", "title": "Wtst Directed", "job": "Director"}],
            },
        }

    monkeypatch.setattr(people, "fetchTmdbPerson", fakePerson)
    async with watchApi(pool, account, ALL) as api:
        response = await api.get("/watch/people/tmdb/2")
    assert response.status_code == 200, response.text
    page = response.json()
    assert page["person"]["name"] == "Wtst Actor Full"
    assert page["providerReached"] is True
    libraryTitles = [title for _type, title in ours(page["library"])]
    assert "Wtst Alpha Action" in libraryTitles and "Wtst Iota Long" in libraryTitles
    byId = {entry["externalId"]: entry for entry in page["filmography"]}
    assert byId[660001]["libraryId"] == extras["sameDirector"] and byId[660001]["requestable"] is False
    assert byId[660002]["libraryId"] is None and byId[660002]["requestable"] is True
    assert 660003 not in byId
    assert byId[660004]["mediaType"] == "show"
    assert byId[660005]["role"] == "Director"
    assert [entry["externalId"] for entry in page["filmography"]][0] == 660002

    async def failing(personId):
        raise RuntimeError("provider down")

    monkeypatch.setattr(people, "fetchTmdbPerson", failing)
    async with watchApi(pool, account, ALL) as api:
        offline = (await api.get("/watch/people/tmdb/2")).json()
        missing = await api.get("/watch/people/tmdb/999999")
    assert offline["providerReached"] is False
    assert offline["person"]["name"] == "Wtst Actor"
    assert offline["person"]["profilePath"] == "/actor.jpg"
    assert missing.status_code == 404


async def test_up_later_mixes_library_and_requested_titles_and_links_arrivals(pool, library, extras, account):
    async with watchApi(pool, account, ALL) as api:
        added = await api.post("/watch/later", json={"mediaType": "movie", "id": library["movieWanted"]})
        assert added.status_code == 201, added.text
        again = await api.post("/watch/later", json={"mediaType": "movie", "id": library["movieWanted"]})
        assert again.json()["added"] is False
        await api.post("/watch/later", json={"mediaType": "movie", "id": library["movieOld"]})
        waiting = await api.post(
            "/watch/later",
            json={
                "mediaType": "movie",
                "externalId": 661001,
                "title": "Wtst Future",
                "year": 2027,
                "posterPath": "/f.jpg",
            },
        )
        assert waiting.status_code == 201
        nameless = await api.post("/watch/later", json={"mediaType": "movie", "externalId": 661002})
        assert nameless.status_code == 400
        state = (await api.get("/watch/later/state", params={"mediaType": "movie", "externalId": 661001})).json()
        assert state == {"listed": True}
        listing = (await api.get("/watch/later")).json()["entries"]
        home = (await api.get("/watch/home")).json()
    assert [entry["title"] for entry in listing] == ["Wtst Future", "Wtst Beta Action", "Wtst Gamma Wanted"]
    assert listing[0]["card"] is None and listing[0]["externalId"] == 661001
    later = rowById(home, "later")
    assert later is not None and later["kind"] == "later"
    assert ours(later["items"]) == [("movie", "Wtst Beta Action"), ("movie", "Wtst Gamma Wanted")]
    assert later["items"][1]["badge"] == "Coming" and later["items"][1]["playable"] is False
    ids = [row["id"] for row in home["rows"]]
    assert ids.index("later") < ids.index("coming") if "coming" in ids else True

    arrived = await insertRow(
        pool, "movies", title="Wtst Future", tmdb_id=661001, status="wanted", monitored=True, has_file=False
    )
    try:
        async with watchApi(pool, account, ALL) as api:
            listing = (await api.get("/watch/later")).json()["entries"]
            assert listing[0]["mediaId"] == arrived and listing[0]["card"]["id"] == arrived
            removed = await api.delete("/watch/later", params={"mediaType": "movie", "id": arrived})
            assert removed.status_code == 204
            gone = await api.delete(f"/watch/later/{listing[1]['id']}")
            assert gone.status_code == 204
            listing = (await api.get("/watch/later")).json()["entries"]
        assert [entry["title"] for entry in listing] == ["Wtst Gamma Wanted"]
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", arrived)


async def test_catch_up_plan_spreads_episodes_before_the_next_episode(pool, library, account):
    episodes = library["episodes"]
    async with watchApi(pool, account, ALL) as api:
        suggestion = (await api.get(f"/watch/catchup/show/{library['show']}")).json()
        assert suggestion["planned"] is False
        assert suggestion["premiere"]["date"] == (date.today() + timedelta(days=2)).isoformat()
        assert suggestion["episodesLeft"] == 3 and suggestion["daysLeft"] == 2
        saved = await api.put(f"/watch/catchup/show/{library['show']}", json={})
        assert saved.status_code == 200, saved.text
        plan = saved.json()
        assert plan["planned"] is True and plan["dueToday"] == 2 and plan["perDay"] == 2
        assert [episode["id"] for episode in plan["nextEpisodes"]] == episodes[:2]
        assert plan["episodesAired"] >= plan["episodesLeft"] == 3
        assert all("title" in episode for episode in plan["nextEpisodes"])
        past = await api.put(f"/watch/catchup/show/{library['show']}", json={"targetDate": date.today().isoformat()})
        assert past.status_code == 400
        home = (await api.get("/watch/home")).json()
    row = rowById(home, "catchup")
    assert row is not None and row["kind"] == "catchup"
    card = next(card for card in row["items"] if card.get("show", {}).get("id") == library["show"])
    assert card["id"] == episodes[0] and card["badge"] == "2 episodes today"
    ids = [entry["id"] for entry in home["rows"]]
    assert ids.index("nextup") < ids.index("catchup") if "nextup" in ids else True

    await setProgress(pool, account["profileId"], "episode", episodes[0], 2500, 2500, watched=True)
    async with watchApi(pool, account, ALL) as api:
        plans = (await api.get("/watch/catchup")).json()["plans"]
        assert plans[0]["watchedToday"] == 1 and plans[0]["dueToday"] == 1 and plans[0]["episodesLeft"] == 2
        assert (await api.delete(f"/watch/catchup/show/{library['show']}")).status_code == 204
        assert (await api.delete(f"/watch/catchup/show/{library['show']}")).status_code == 404
        assert (await api.get("/watch/catchup")).json()["plans"] == []


async def test_picker_filters_and_quick_pick_rows(pool, library, extras, account):
    profileId = account["profileId"]
    await setProgress(pool, profileId, "movie", extras["unrelated"], 4800, 4800, watched=True, days=40)
    async with watchApi(pool, account, ALL) as api:
        short = (await api.get("/watch/picker", params={"maxMinutes": 90, "mediaType": "movie", "limit": 60})).json()
        assert sorted(title for _type, title in ours(short["items"])) == [
            "Wtst Eta Keyword",
            "Wtst Theta Unrelated",
            "Wtst Zeta Director",
        ]
        unseen = (
            await api.get("/watch/picker", params={"maxMinutes": 90, "mediaType": "movie", "unseen": "true"})
        ).json()
        assert "Wtst Theta Unrelated" not in [title for _type, title in ours(unseen["items"])]
        rated = (await api.get("/watch/picker", params={"keyword": "heist", "minRating": 8.5})).json()
        assert ours(rated["items"]) == [("movie", "Wtst Eta Keyword")]
        genre = (await api.get("/watch/picker", params={"genre": ACTION.lower(), "maxMinutes": 120})).json()
        assert ("movie", "Wtst Iota Long") not in ours(genre["items"])
        bad = await api.get("/watch/picker", params={"mood": "sleepy"})
        assert bad.status_code == 400
        options = (await api.get("/watch/picker/options")).json()
        assert "light" in [mood["key"] for mood in options["moods"]] and ACTION in options["genres"]
        shuffled = (
            await api.get("/watch/picker/shuffle", params={"maxMinutes": 90, "mediaType": "movie", "unseen": "true"})
        ).json()
        assert shuffled["items"] and all(card["playable"] for card in shuffled["items"])
        assert "Wtst Theta Unrelated" not in [card["title"] for card in shuffled["items"]]
        fromRow = (await api.get("/watch/picker", params={"row": "quick:short"})).json()
        rowPage = (await api.get("/watch/rows/quick:short")).json()
        home = (await api.get("/watch/home")).json()
    assert ours(fromRow["items"]) == ours(rowPage["items"])
    assert "Wtst Theta Unrelated" not in [title for _type, title in ours(rowPage["items"])]
    quick = rowById(home, "quick:short")
    assert quick is not None and quick["kind"] == "pick" and quick["title"] == "Something Under 90 Minutes"
    ids = [row["id"] for row in home["rows"]]
    genreIndexes = [index for index, rowId in enumerate(ids) if rowId.startswith("genre:")]
    assert not genreIndexes or ids.index("quick:short") < genreIndexes[0]


async def test_picker_narrows_to_a_collection_and_to_several_types(pool, library, extras, account):
    collectionId = await insertRow(pool, "collections", name="Wtst Picker Collection", kind="manual")
    for order, movieId in enumerate((extras["sameKeyword"], extras["unrelated"])):
        await insertRow(
            pool,
            "collection_items",
            collection_id=collectionId,
            media_type="movie",
            media_id=movieId,
            sort_order=order,
        )
    try:
        async with watchApi(pool, account, ALL) as api:
            within = (await api.get("/watch/picker", params={"collection": collectionId, "limit": 60})).json()
            assert sorted(title for _type, title in ours(within["items"])) == [
                "Wtst Eta Keyword",
                "Wtst Theta Unrelated",
            ]
            narrowed = (
                await api.get("/watch/picker", params={"collection": collectionId, "keyword": "heist", "limit": 60})
            ).json()
            assert ours(narrowed["items"]) == [("movie", "Wtst Eta Keyword")]
            shuffled = (await api.get("/watch/picker/shuffle", params={"collection": collectionId})).json()
            assert shuffled["items"] and {card["title"] for card in shuffled["items"]} <= {
                "Wtst Eta Keyword",
                "Wtst Theta Unrelated",
            }
            missing = await api.get("/watch/picker", params={"collection": 999999999})
            assert missing.status_code == 404
            series = (await api.get("/watch/picker", params={"mediaType": "show,anime", "limit": 60})).json()
            assert series["items"] and {card["mediaType"] for card in series["items"]} <= {"show", "anime"}
            assert (await api.get("/watch/picker", params={"mediaType": "show,album"})).status_code == 400
    finally:
        await pool.execute("DELETE FROM collections WHERE id = $1", collectionId)


async def test_because_you_watched_ranks_titles_that_share_people_and_keywords(pool, library, extras, account):
    from app.core.cache import getCacheClient

    profileId = account["profileId"]
    await setProgress(pool, profileId, "movie", library["movieNew"], 6000, 6000, watched=True, days=1)
    client = await getCacheClient()
    if client is not None:
        for key in await client.keys(f"discovery:similar:{profileId}:*"):
            await client.delete(key)
    async with watchApi(pool, account, ALL) as api:
        home = (await api.get("/watch/home")).json()
        similar = (await api.get(f"/watch/similar/movie/{library['movieNew']}")).json()
        page = await api.get(f"/watch/rows/because:movie:{library['movieNew']}")
        wrong = await api.get("/watch/rows/because:movie:abc")
    row = rowById(home, f"because:movie:{library['movieNew']}")
    assert row is not None and row["title"] == "Because You Watched Wtst Alpha Action" and row["kind"] == "because"
    titles = [title for _type, title in ours(row["items"])]
    assert titles.index("Wtst Zeta Director") < titles.index("Wtst Eta Keyword")
    assert "Wtst Theta Unrelated" not in titles and "Wtst Alpha Action" not in titles
    assert "Wtst Iota Long" in titles
    assert ours(page.json()["items"]) == ours(row["items"])
    assert wrong.status_code == 404
    assert "Wtst Zeta Director" in [title for _type, title in ours(similar["items"])]


def _writeSrt(path, lines):
    blocks = []
    for index, (start, end, text) in enumerate(lines, start=1):
        blocks.append(f"{index}\n{start} --> {end}\n{text}\n")
    with open(path, "w", encoding="utf-8") as output:
        output.write("\n".join(blocks))


async def test_quote_search_reads_sidecar_and_embedded_subtitles(pool, library, account, tmp_path):
    videoPath = str(tmp_path / "quote.mkv")
    sidecar = str(tmp_path / "quote.en.srt")
    _writeSrt(
        sidecar,
        [
            ("00:00:01,000", "00:00:03,000", "<i>Nobody</i> expects the wtst inquisition"),
            ("00:01:10,000", "00:01:12,000", "The wtst inquisition is here"),
        ],
    )
    embeddedSource = str(tmp_path / "embedded.srt")
    _writeSrt(embeddedSource, [("00:00:02,000", "00:00:04,000", "Ceci est une phrase wtst unique")])
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x90:rate=10:duration=6",
            "-i",
            embeddedSource,
            "-map",
            "0:v",
            "-map",
            "1:s",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:s",
            "srt",
            "-metadata:s:s:0",
            "language=fre",
            videoPath,
        ],
        check=True,
    )
    streams = [
        {"index": 0, "type": "video", "codec": "h264"},
        {"index": 1, "type": "subtitle", "codec": "subrip", "language": "fr"},
        {"index": None, "type": "subtitle", "external": True, "path": sidecar, "codec": "subrip", "language": "en"},
        {"index": 2, "type": "subtitle", "codec": "subrip", "language": "en", "forced": True},
        {"index": 3, "type": "subtitle", "codec": "hdmv_pgs_subtitle", "language": "de"},
    ]
    import json

    fileId = await pool.fetchval(
        "INSERT INTO media_files (media_type, media_id, file_path, file_name, streams) "
        "VALUES ('movie', $1, $2, 'quote.mkv', $3::text::jsonb) RETURNING id",
        library["movieHorror"],
        videoPath,
        json.dumps(streams),
    )
    try:
        async with pool.acquire() as conn:
            assert fileId in await quotes.backfillCandidates(conn, 1000)
            assert fileId in await quotes.backfillCandidates(conn, 1000, allowEmbedded=False)
            waiting = await quotes.indexFile(conn, fileId, allowEmbedded=False)
            assert waiting == {"status": "deferred", "read": 1, "kept": 0, "deferred": 1}
            assert await conn.fetchval("SELECT subtitle_indexed_at FROM media_files WHERE id = $1", fileId) is None
            done = await quotes.indexFile(conn, fileId)
            assert done["status"] == "indexed" and done["read"] == 1 and done["kept"] == 1
            assert await conn.fetchval("SELECT subtitle_indexed_at FROM media_files WHERE id = $1", fileId) is not None
            assert fileId not in await quotes.backfillCandidates(conn, 1000)
            tracks = await conn.fetch(
                "SELECT track_key, language, cue_count FROM subtitle_text_tracks WHERE media_file_id = $1 ORDER BY track_key",
                fileId,
            )
            assert [(row["track_key"], row["language"], row["cue_count"]) for row in tracks] == [
                ("f:quote.en.srt", "en", 2),
                ("s:1", "fr", 1),
            ]
            again = await quotes.indexFile(conn, fileId)
            assert again["read"] == 0 and again["kept"] == 2

        async with watchApi(pool, account, ALL) as api:
            phrase = (await api.get("/watch/quotes", params={"q": "wtst inquisition"})).json()
            loose = (await api.get("/watch/quotes", params={"q": "inquisition nobody wtst"})).json()
            french = (await api.get("/watch/quotes", params={"q": "phrase wtst unique", "language": "fr"})).json()
            none = (await api.get("/watch/quotes", params={"q": "phrase wtst unique", "language": "en"})).json()
            short = (await api.get("/watch/quotes", params={"q": "a"})).json()
        assert phrase["exact"] is True
        assert [result["text"] for result in phrase["results"]] == [
            "Nobody expects the wtst inquisition",
            "The wtst inquisition is here",
        ] or [result["text"] for result in phrase["results"]] == [
            "The wtst inquisition is here",
            "Nobody expects the wtst inquisition",
        ]
        first = next(result for result in phrase["results"] if result["text"].startswith("The"))
        assert first["card"]["id"] == library["movieHorror"] and first["time"] == "1:10"
        assert first["position"] == 68.0
        assert first["before"] == "Nobody expects the wtst inquisition" and first["after"] is None
        opener = next(result for result in phrase["results"] if result["text"].startswith("Nobody"))
        assert opener["before"] is None and opener["after"] == "The wtst inquisition is here"
        assert loose["exact"] is False and len(loose["results"]) == 1
        assert [result["text"] for result in french["results"]] == ["Ceci est une phrase wtst unique"]
        assert none["results"] == [] and short["results"] == []

        _writeSrt(sidecar, [("00:00:05,000", "00:00:06,000", "Changed wtst line")])
        os.utime(sidecar, None)
        await pool.execute("UPDATE media_files SET updated_at = NOW() + interval '1 second' WHERE id = $1", fileId)
        async with pool.acquire() as conn:
            assert fileId in await quotes.backfillCandidates(conn, 1000)
            changed = await quotes.indexFile(conn, fileId)
        assert changed["read"] == 1
        async with watchApi(pool, account, ALL) as api:
            assert (await api.get("/watch/quotes", params={"q": "wtst inquisition"})).json()["results"] == []
            assert len((await api.get("/watch/quotes", params={"q": "changed wtst"})).json()["results"]) == 1
            hidden = await api.get("/watch/quotes", params={"q": "changed wtst"})
        async with watchApi(pool, account, ["shows.view"]) as api:
            assert (await api.get("/watch/quotes", params={"q": "changed wtst"})).json()["results"] == []
        assert hidden.status_code == 200
    finally:
        await pool.execute("DELETE FROM media_files WHERE id = $1", fileId)
    assert await pool.fetchval("SELECT count(*) FROM subtitle_text_tracks WHERE media_file_id = $1", fileId) == 0


async def test_quote_search_ranks_every_match_before_keeping_the_best(pool, library, monkeypatch):
    fileId = await pool.fetchval(
        "INSERT INTO media_files (media_type, media_id, file_path, file_name) "
        "VALUES ('movie', $1, '/wtst/rank.mkv', 'rank.mkv') RETURNING id",
        library["movieNew"],
    )
    try:
        trackId = await pool.fetchval(
            "INSERT INTO subtitle_text_tracks (media_file_id, track_key, language, media_type, media_id, signature, "
            "cue_count, indexed_at) VALUES ($1, 's:1', 'en', 'movie', $2, 'x', 0, NOW()) RETURNING id",
            fileId,
            library["movieNew"],
        )
        weak = [(trackId, index * 10000, index * 10000 + 900, f"wtstrank once in line {index}") for index in range(50)]
        strong = [(trackId, 900000, 900900, "wtstrank wtstrank wtstrank")]
        async with pool.acquire() as conn:
            await conn.copy_records_to_table(
                "subtitle_cues", records=weak + strong, columns=["track_id", "start_ms", "end_ms", "text"]
            )
            monkeypatch.setattr(quotes, "MAX_MATCHES", 1)
            best = await quotes._matches(conn, "plainto_tsquery", "wtstrank", ["movie"], None)
        assert [match["text"] for match in best] == ["wtstrank wtstrank wtstrank"]
    finally:
        await pool.execute("DELETE FROM media_files WHERE id = $1", fileId)


async def _history(pool, profileId, mediaType, mediaId, started, seconds, ended=True):
    await pool.execute(
        "INSERT INTO playback_history (play_session_id, profile_id, media_type, media_id, method, start_position, "
        "last_position, duration, started_at, ended_at) VALUES ($1, $2, $3, $4, 'direct', 0, $5, 7200, $6, $7)",
        uuid.uuid4(),
        profileId,
        mediaType,
        mediaId,
        float(seconds),
        started,
        started + timedelta(seconds=seconds + 30) if ended else None,
    )


async def test_year_in_review_sums_history_and_stays_private_until_shared(pool, library, account):
    profileId = account["profileId"]
    thisYear = date.today().year
    early = datetime(thisYear, 1, 2, 12, 0)
    await _history(pool, profileId, "movie", library["movieNew"], early, 3600)
    await _history(pool, profileId, "episode", library["episodes"][0], early, 1800)
    await _history(pool, profileId, "episode", library["episodes"][1], early, 1800)
    await _history(pool, profileId, "track", library["tracks"][0], early, 360)
    await _history(pool, profileId, "track", library["tracks"][0], early, 360)
    await _history(pool, profileId, "track", library["tracks"][1], early, 360)
    await _history(pool, profileId, "movie", library["movieOld"], datetime(thisYear - 1, 6, 1, 12), 7200)
    await setProgress(pool, profileId, "movie", library["movieNew"], 6000, 6000, watched=True)
    from app.core.sessions import createSession

    otherUser = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('review-other', NULL, true) RETURNING id"
    )
    try:
        async with pool.acquire() as conn:
            from app.services import profiles

            otherSession = await createSession(conn, otherUser, "Mozilla/5.0 Chrome/140.0", "127.0.0.1")
            otherProfile = await profiles.createDefaultProfile(conn, otherUser, "review-other")
        other = {"id": otherUser, "sessionId": otherSession, "profileId": otherProfile}
        async with watchApi(pool, account, VIEW_ALL) as api:
            summary = (await api.get("/watch/review")).json()
            last = (await api.get("/watch/review", params={"year": thisYear - 1})).json()
            future = await api.get("/watch/review", params={"year": thisYear + 1})
        assert summary["year"] == thisYear and summary["final"] is False and summary["shared"] is False
        assert summary["hoursWatched"] == 2.0 and summary["hoursListened"] == 0.3
        assert summary["moviesFinished"] == 1
        assert summary["topShows"][0]["title"] == "Wtst Show One" and summary["topShows"][0]["episodes"] == 2
        assert summary["topMovies"][0]["title"] == "Wtst Alpha Action"
        assert summary["topSongs"][0]["title"] == "Wtst Track 1" and summary["topSongs"][0]["plays"] == 2
        assert summary["topArtists"][0] == {"name": "Wtst Artist", "plays": 3}
        assert summary["months"][0] == 2.0 and summary["busiestMonth"] == 1
        weekday = early.isoweekday() - 1
        assert len(summary["hoursByHour"]) == 24 and summary["hoursByHour"][12] == 2.0
        assert sum(summary["hoursByHour"]) == 2.0, "songs are left out of the time of day"
        assert len(summary["hoursByWeekday"]) == 7 and summary["hoursByWeekday"][weekday] == 2.0
        assert thisYear in summary["years"] and thisYear - 1 in summary["years"]
        assert last["final"] is True and last["hoursWatched"] == 2.0
        assert (
            await pool.fetchval(
                "SELECT count(*) FROM year_reviews WHERE profile_id = $1 AND year = $2", profileId, thisYear - 1
            )
            == 1
        )
        assert future.status_code == 404

        async with watchApi(pool, other, VIEW_ALL) as api:
            hidden = await api.get(f"/watch/review/shared/{profileId}/{thisYear}")
        assert hidden.status_code == 404
        async with watchApi(pool, account, VIEW_ALL) as api:
            shared = await api.put(f"/watch/review/{thisYear}/share", json={"shared": True})
            assert shared.status_code == 200 and shared.json()["shared"] is True
        async with watchApi(pool, other, VIEW_ALL) as api:
            seen = await api.get(f"/watch/review/shared/{profileId}/{thisYear}")
        assert seen.status_code == 200 and seen.json()["hoursWatched"] == 2.0
        async with watchApi(pool, account, VIEW_ALL) as api:
            await api.put(f"/watch/review/{thisYear}/share", json={"shared": False})
        async with watchApi(pool, other, VIEW_ALL) as api:
            assert (await api.get(f"/watch/review/shared/{profileId}/{thisYear}")).status_code == 404
    finally:
        await pool.execute("DELETE FROM users WHERE id = $1", otherUser)
        await pool.execute("DELETE FROM playback_history WHERE profile_id = $1", profileId)


async def test_a_shared_year_review_hides_what_a_kids_profile_may_not_see(pool, library, account):
    profileId = account["profileId"]
    thisYear = date.today().year
    early = datetime(thisYear, 1, 2, 12, 0)
    await _history(pool, profileId, "movie", library["movieNew"], early, 3600)
    await _history(pool, profileId, "movie", library["movieHorror"], early, 3600)
    await _history(pool, profileId, "episode", library["episodes"][0], early, 1800)
    await _history(pool, profileId, "episode", library["matureEpisode"], early, 1800)
    await _history(pool, profileId, "track", library["tracks"][0], early, 300)
    await _history(pool, profileId, "track", library["explicitTrack"], early, 300)
    try:
        async with watchApi(pool, account, VIEW_ALL) as api:
            shared = await api.put(f"/watch/review/{thisYear}/share", json={"shared": True})
            assert shared.status_code == 200
        full = shared.json()
        assert {entry["id"] for entry in full["topMovies"]} == {library["movieNew"], library["movieHorror"]}
        assert {entry["id"] for entry in full["topShows"]} == {library["show"], library["showMature"]}
        assert {entry["id"] for entry in full["topSongs"]} == {library["tracks"][0], library["explicitTrack"]}

        async with watchApi(pool, account, VIEW_ALL, profileId=account["kidsId"]) as api:
            kids = await api.get(f"/watch/review/shared/{profileId}/{thisYear}")
        assert kids.status_code == 200
        assert [entry["id"] for entry in kids.json()["topMovies"]] == [library["movieNew"]]
        assert [entry["id"] for entry in kids.json()["topShows"]] == [library["show"]]
        assert [entry["id"] for entry in kids.json()["topSongs"]] == [library["tracks"][0]]
        assert kids.json()["hoursWatched"] == full["hoursWatched"]

        async with watchApi(pool, account, ["movies.view"], profileId=account["otherId"]) as api:
            moviesOnly = (await api.get(f"/watch/review/shared/{profileId}/{thisYear}")).json()
        assert {entry["id"] for entry in moviesOnly["topMovies"]} == {library["movieNew"], library["movieHorror"]}
        assert moviesOnly["topShows"] == [] and moviesOnly["topSongs"] == [] and moviesOnly["topArtists"] == []
    finally:
        await pool.execute("DELETE FROM year_reviews WHERE profile_id = $1", profileId)
        await pool.execute("DELETE FROM playback_history WHERE profile_id = $1", profileId)


async def test_year_review_snapshot_stores_last_year_once(pool, library, account):
    from app.services.discovery import review

    profileId = account["profileId"]
    today = date.today()
    await _history(pool, profileId, "movie", library["movieOld"], datetime(today.year - 1, 3, 3, 12), 1800)
    try:
        async with pool.acquire() as conn:
            first = await review.snapshotPreviousYear(conn, today)
            second = await review.snapshotPreviousYear(conn, today)
        assert first >= 1 and second == 0
        stored = await pool.fetchval(
            "SELECT summary ->> 'hoursWatched' FROM year_reviews WHERE profile_id = $1 AND year = $2",
            profileId,
            today.year - 1,
        )
        assert stored == "0.5"
    finally:
        await pool.execute("DELETE FROM playback_history WHERE profile_id = $1", profileId)


async def test_discovery_routes_follow_view_permissions(pool, library, account):
    async with watchApi(pool, account, ["music.view"]) as api:
        person = await api.get("/watch/people/tmdb/2")
        added = await api.post("/watch/later", json={"mediaType": "movie", "id": library["movieNew"]})
        plan = await api.get(f"/watch/catchup/show/{library['show']}")
        picks = (await api.get("/watch/picker")).json()
        similar = (await api.get(f"/watch/similar/movie/{library['movieNew']}")).json()
    assert person.status_code == 404
    assert added.status_code == 403
    assert plan.status_code == 403
    assert picks["items"] == []
    assert similar["items"] == []


async def test_catch_up_plans_follow_the_kids_profile_filter(pool, library, account):
    async with watchApi(pool, account, ALL, profileId=account["kidsId"]) as api:
        mature = await api.get(f"/watch/catchup/show/{library['showMature']}")
        allowed = await api.get(f"/watch/catchup/show/{library['show']}")
        planned = await api.put(f"/watch/catchup/show/{library['showMature']}", json={})
    assert mature.status_code == 404
    assert allowed.status_code == 200
    assert planned.status_code == 404


async def test_a_kids_profile_sees_only_library_titles_its_filter_allows_in_a_filmography(
    pool, library, extras, account, monkeypatch
):
    async def fakePerson(personId):
        return {
            "name": "Wtst Actor Full",
            "combined_credits": {
                "cast": [
                    {"id": 660001, "media_type": "movie", "title": "Wtst Zeta Director", "character": "Lead"},
                    {"id": 660002, "media_type": "movie", "title": "Wtst Elsewhere", "character": "Villain"},
                ],
            },
        }

    monkeypatch.setattr(people, "fetchTmdbPerson", fakePerson)
    certify = "UPDATE movies SET certifications = $2::jsonb WHERE id = $1"
    await pool.execute(certify, extras["sameDirector"], {"US": "PG"})
    async with watchApi(pool, account, ALL) as api:
        adult = (await api.get("/watch/people/tmdb/2")).json()
    async with watchApi(pool, account, ALL, profileId=account["kidsId"]) as api:
        kids = (await api.get("/watch/people/tmdb/2")).json()
    assert {entry["externalId"] for entry in adult["filmography"]} == {660001, 660002}
    assert [entry["externalId"] for entry in kids["filmography"]] == [660001]
    await pool.execute(certify, extras["sameDirector"], {"US": "R"})
    async with watchApi(pool, account, ALL, profileId=account["kidsId"]) as api:
        kids = (await api.get("/watch/people/tmdb/2")).json()
    assert kids["filmography"] == []
