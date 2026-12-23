"""Watch mode API. Home rows come in their order and only with cards, rows page, details cover every media type,
search adds requestable titles from a faked provider, random picks and shuffles skip what the profile just finished
or is part way through, and every route follows the view permissions and the profile's content filter."""

from datetime import date, timedelta

from tests.integration.api.librarySupport import insertRow
from tests.integration.api.watchSupport import (
    ACTION,
    DRAMA,
    PLAY_ALL,
    ROCK,
    VIEW_ALL,
    account,
    library,
    ours,
    setProgress,
    watchApi,
)

ALL = VIEW_ALL + PLAY_ALL
HOME_ORDER = [
    "continue",
    "nextup",
    "coming",
    "recent-movies",
    "recent-shows",
    "recent-anime",
    "recent-albums",
]

__all__ = ["account", "library"]


def rowById(home, rowId):
    return next((row for row in home["rows"] if row["id"] == rowId), None)


async def test_home_rows_follow_their_order_with_the_profile_progress(pool, library, account):
    profileId = account["profileId"]
    await setProgress(pool, profileId, "movie", library["movieOld"], 600, 6000)
    await setProgress(pool, profileId, "episode", library["episodes"][0], 2500, 2500, watched=True, days=1)
    collectionId = await insertRow(pool, "collections", name="Wtst Pinned", kind="manual")
    await insertRow(
        pool,
        "collection_items",
        collection_id=collectionId,
        media_type="movie",
        media_id=library["movieNew"],
        sort_order=1,
    )
    await pool.execute(
        "INSERT INTO profile_pinned_collections (profile_id, collection_id, position) VALUES ($1, $2, 0)",
        profileId,
        collectionId,
    )
    try:
        async with watchApi(pool, account, ALL) as api:
            response = await api.get("/watch/home")
        assert response.status_code == 200, response.text
        home = response.json()
        ids = [row["id"] for row in home["rows"]]
        expected = HOME_ORDER + [f"collection:{collectionId}"]
        assert [rowId for rowId in ids if rowId in expected] == expected
        firstGenre = next(index for index, rowId in enumerate(ids) if rowId.startswith("genre:"))
        assert firstGenre > ids.index(f"collection:{collectionId}")
        assert ids[firstGenre] in (f"genre:{ACTION}", f"genre:{DRAMA}")
        assert sum(1 for rowId in ids if rowId.startswith("genre:")) <= 6
        assert all(row["items"] and len(row["items"]) <= 20 for row in home["rows"])

        continueCard = rowById(home, "continue")["items"][0]
        assert (continueCard["mediaType"], continueCard["id"]) == ("movie", library["movieOld"])
        assert continueCard["progress"] == {"position": 600.0, "duration": 6000.0, "watched": False}
        assert continueCard["playable"] is True

        nextUp = rowById(home, "nextup")["items"]
        episode = next(card for card in nextUp if card.get("show", {}).get("id") == library["show"])
        assert episode["id"] == library["episodes"][1]
        assert episode["subtitle"] == "S1E2 Wtst Episode 2"
        assert episode["show"] == {"type": "show", "id": library["show"], "title": "Wtst Show One"}
        assert episode["stillPath"] == "/still2.jpg"

        coming = rowById(home, "coming")["items"]
        upcoming = next(card for card in coming if card["id"] == library["episodes"][3])
        assert upcoming["playable"] is False
        assert upcoming["badge"] == (date.today() + timedelta(days=2)).strftime("%A")

        recentMovies = ours(rowById(home, "recent-movies")["items"])
        assert recentMovies.index(("movie", "Wtst Alpha Action")) < recentMovies.index(("movie", "Wtst Beta Action"))
        assert ("movie", "Wtst Gamma Wanted") not in recentMovies

        pinned = rowById(home, f"collection:{collectionId}")
        assert pinned["kind"] == "collection" and pinned["title"] == "Wtst Pinned"
        assert [card["id"] for card in pinned["items"]] == [library["movieNew"]]
    finally:
        await pool.execute("DELETE FROM collections WHERE id = $1", collectionId)


async def test_a_profile_without_progress_gets_no_continue_or_next_up_row(pool, library, account):
    async with watchApi(pool, account, ALL, profileId=account["otherId"]) as api:
        home = (await api.get("/watch/home")).json()
    ids = [row["id"] for row in home["rows"]]
    assert "continue" not in ids and "nextup" not in ids
    assert "recent-movies" in ids
    assert all(row["items"] for row in home["rows"])


async def test_a_kids_profile_sees_only_what_its_age_allows(pool, library, account):
    await setProgress(pool, account["kidsId"], "movie", library["movieOld"], 600, 6000)
    async with watchApi(pool, account, ALL, profileId=account["kidsId"]) as api:
        home = (await api.get("/watch/home")).json()
        everything = [card for row in home["rows"] for card in row["items"]]
        titles = {card["title"] for card in everything}
        assert "Wtst Alpha Action" in titles
        assert not titles & {"Wtst Beta Action", "Wtst Delta Horror", "Wtst Show Mature", "Wtst Album Explicit"}
        assert rowById(home, "continue") is None or all(
            card["id"] != library["movieOld"] for card in rowById(home, "continue")["items"]
        )
        assert (await api.get(f"/watch/item/movie/{library['movieOld']}")).status_code == 404
        assert (await api.get(f"/watch/item/movie/{library['movieNew']}")).status_code == 200
        album = (await api.get(f"/watch/item/album/{library['album']}")).json()
        assert [track["title"] for track in album["tracks"]] == ["Wtst Track 1", "Wtst Track 2"]
        assert (await api.get(f"/watch/item/album/{library['albumExplicit']}")).status_code == 404
        found = (await api.get("/watch/search", params={"q": "Wtst"})).json()
        foundTitles = {card["title"] for card in found["library"]}
        assert "Wtst Alpha Action" in foundTitles and "Wtst Beta Action" not in foundTitles
        assert found["requestable"] == []
        genre = (await api.get(f"/watch/rows/genre:{DRAMA}")).json()
        assert ours(genre["items"]) == [("show", "Wtst Show One")]


async def test_rows_and_details_follow_the_view_permissions(pool, library, account):
    async with watchApi(pool, account, ["movies.view"]) as api:
        home = (await api.get("/watch/home")).json()
        ids = [row["id"] for row in home["rows"]]
        assert "recent-shows" not in ids and "recent-anime" not in ids and "recent-albums" not in ids
        assert all(card["mediaType"] == "movie" for row in home["rows"] for card in row["items"])
        assert all(card["playable"] is False for row in home["rows"] for card in row["items"])
        assert (await api.get(f"/watch/item/show/{library['show']}")).status_code == 403
        assert (await api.get("/watch/rows/recent-shows")).status_code == 404
        found = (await api.get("/watch/search", params={"q": "Wtst"})).json()
        assert {card["mediaType"] for card in found["library"]} == {"movie"}
    async with watchApi(pool, account, ["system.users"]) as api:
        assert (await api.get("/watch/home")).status_code == 403


async def test_rows_page_without_gaps_or_repeats(pool, library, account):
    async with watchApi(pool, account, ALL) as api:
        pages = []
        offset = 0
        while True:
            page = (await api.get(f"/watch/rows/genre:{ACTION}", params={"offset": offset, "limit": 1})).json()
            pages += page["items"]
            offset += len(page["items"])
            if not page["more"]:
                break
        everything = (await api.get(f"/watch/rows/genre:{ACTION}", params={"limit": 50})).json()
        assert everything["more"] is False
        assert [(card["mediaType"], card["id"]) for card in pages] == [
            (card["mediaType"], card["id"]) for card in everything["items"]
        ]
        assert sorted(ours(everything["items"])) == [
            ("anime", "Wtst Anime"),
            ("movie", "Wtst Alpha Action"),
            ("movie", "Wtst Beta Action"),
            ("movie", "Wtst Epsilon Action"),
        ]
        recent = (await api.get("/watch/rows/recent-movies", params={"limit": 1})).json()
        assert len(recent["items"]) == 1 and recent["more"] is True
        assert (await api.get("/watch/rows/nothing-here")).status_code == 404
        assert (await api.get("/watch/rows/collection:999999999")).status_code == 404


async def test_detail_of_a_movie(pool, library, account):
    await setProgress(pool, account["profileId"], "movie", library["movieNew"], 300, 6000)
    async with watchApi(pool, account, ALL) as api:
        response = await api.get(f"/watch/item/movie/{library['movieNew']}")
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["title"] == "Wtst Alpha Action" and detail["year"] == 1995 and detail["runtime"] == 101
    assert detail["genres"] == [ACTION] and detail["keywords"] == ["christmas", "heist"]
    assert detail["certification"] == "PG" and detail["rating"] == 8.1
    assert detail["trailerKey"] == "wtstTrailer" and detail["studios"] == ["Wtst Studio"]
    assert detail["topCast"] == [{"id": 2, "name": "Wtst Actor", "character": "Hero", "profilePath": "/actor.jpg"}]
    assert detail["directors"][0]["name"] == "Wtst Director"
    assert detail["progress"] == {"position": 300.0, "duration": 6000.0, "watched": False}
    assert detail["playable"] is True and detail["inLibrary"] is True
    assert detail["seasons"] == [] and detail["tracks"] == [] and detail["next"] is None


async def test_detail_of_a_show_lists_seasons_and_the_next_episode(pool, library, account):
    await setProgress(pool, account["profileId"], "episode", library["episodes"][0], 2500, 2500, watched=True)
    async with watchApi(pool, account, ALL) as api:
        detail = (await api.get(f"/watch/item/show/{library['show']}")).json()
    assert detail["runtime"] == 42 and detail["certification"] == "TV-PG"
    season = detail["seasons"][0]
    assert season["seasonNumber"] == 1 and season["title"] == "Season 1"
    assert [episode["episodeNumber"] for episode in season["episodes"]] == [1, 2, 3, 4]
    first, last = season["episodes"][0], season["episodes"][3]
    assert first["progress"]["watched"] is True and first["mediaType"] == "episode"
    assert first["stillPath"] == "/still1.jpg" and first["playable"] is True
    assert last["playable"] is False and last["airDate"] == (date.today() + timedelta(days=2)).isoformat()
    assert detail["next"] == {
        "mediaType": "episode",
        "id": library["episodes"][1],
        "title": "S1E2 Wtst Episode 2",
        "resumePosition": 0.0,
    }
    assert detail["playable"] is True


async def test_a_finished_show_offers_its_first_episode_again(pool, library, account):
    async with watchApi(pool, account, ALL) as api:
        assert (await api.get(f"/watch/item/show/{library['show']}")).json()["again"] is None
        marked = await api.post(
            "/playback/watched/series", json={"showType": "show", "showId": library["show"], "watched": True}
        )
        assert marked.status_code == 200, marked.text
        detail = (await api.get(f"/watch/item/show/{library['show']}")).json()
    assert detail["next"] is None
    assert detail["again"]["id"] == library["episodes"][0] and detail["again"]["mediaType"] == "episode"
    assert detail["again"]["title"].startswith("S1E1")


async def test_detail_of_an_anime_and_an_album(pool, library, account):
    async with watchApi(pool, account, ALL) as api:
        anime = (await api.get(f"/watch/item/anime/{library['anime']}")).json()
        album = (await api.get(f"/watch/item/album/{library['album']}")).json()
        explicit = (await api.get(f"/watch/item/album/{library['albumExplicit']}")).json()
        missing = await api.get("/watch/item/movie/999999999")
        unknown = await api.get(f"/watch/item/episode/{library['episodes'][0]}")
    assert anime["year"] == 2015 and anime["runtime"] == 24 and anime["studios"] == ["Wtst Animation"]
    assert [episode["mediaType"] for episode in anime["seasons"][0]["episodes"]] == ["anime_episode"] * 2
    assert anime["next"]["mediaType"] == "anime_episode" and anime["next"]["id"] == library["animeEpisodes"][0]
    assert album["artist"] == "Wtst Artist" and album["posterPath"] == "https://cdn.example/clean.jpg"
    assert album["runtime"] == 10 and album["year"] == 2020 and album["genres"] == [ROCK]
    assert album["tracks"][0] == {
        "id": library["tracks"][0],
        "title": "Wtst Track 1",
        "trackNumber": 1,
        "discNumber": 1,
        "duration": 300,
        "artist": "Wtst Artist",
        "explicit": False,
        "playable": True,
    }
    assert explicit["tracks"][0]["explicit"] is True
    assert missing.status_code == 404 and unknown.status_code == 422


async def test_summary_fields_skip_episodes_progress_and_collections(pool, library, account, monkeypatch):
    from app.services.watch import detail as watchDetail

    async def noSeasons(*_args, **_kwargs):
        raise AssertionError("summary must not read episodes")

    monkeypatch.setattr(watchDetail, "_seasons", noSeasons)
    async with watchApi(pool, account, ALL) as api:
        show = await api.get(f"/watch/item/show/{library['show']}", params={"fields": "summary"})
        album = (await api.get(f"/watch/item/album/{library['album']}", params={"fields": "summary"})).json()
        hidden = await api.get(f"/watch/item/movie/{library['movieOld']}", params={"fields": "summary"})
        badField = await api.get(f"/watch/item/show/{library['show']}", params={"fields": "seasons"})
    assert show.status_code == 200, show.text
    summary = show.json()
    assert set(summary) == {"mediaType", "id", "title", "overview", "year", "backdropPath", "posterPath", "logoPath"}
    assert summary["mediaType"] == "show" and summary["id"] == library["show"] and summary["title"] == "Wtst Show One"
    assert album["posterPath"] == "https://cdn.example/clean.jpg" and album["overview"] is None
    assert hidden.status_code == 200 and badField.status_code == 422


async def test_summary_follows_the_kids_profile_filter(pool, library, account):
    async with watchApi(pool, account, ALL, profileId=account["kidsId"]) as api:
        hidden = await api.get(f"/watch/item/movie/{library['movieOld']}", params={"fields": "summary"})
    assert hidden.status_code == 404


async def test_search_lists_library_matches_and_requestable_titles(pool, library, account, monkeypatch):
    from app.services.metadata.anilist import anilist_service
    from app.services.metadata.deezer import deezer_service
    from app.services.metadata.tmdb import tmdb_service

    ownedTmdb = 880001
    await pool.execute("UPDATE movies SET tmdb_id = $2 WHERE id = $1", library["movieNew"], ownedTmdb)
    requestId = await insertRow(
        pool,
        "media_requests",
        user_id=account["id"],
        media_type="movie",
        external_id=880002,
        title="Wtst Requested",
        status="pending",
    )
    calls = []

    async def searchMovie(query, year=None):
        calls.append(("movie", query))
        return [
            {"id": ownedTmdb, "title": "Wtst Alpha Action", "release_date": "1995-05-01", "popularity": 3},
            {"id": 880002, "title": "Wtst Requested", "release_date": "2001-01-01", "poster_path": "/r.jpg"},
            {"id": 880003, "title": "Wtst Brand New", "release_date": "2024-02-02", "overview": "New one"},
        ]

    async def searchTv(query, year=None):
        calls.append(("show", query))
        raise RuntimeError("provider down")

    async def searchAnime(query, year=None):
        calls.append(("anime", query))
        return []

    async def searchAlbum(query, limit=25):
        calls.append(("album", query))
        return [{"id": 770001, "title": "Wtst Record", "artist": {"name": "Wtst Band"}, "release_date": "2019-03-03"}]

    monkeypatch.setattr(tmdb_service, "search_movie", searchMovie)
    monkeypatch.setattr(tmdb_service, "search_tv", searchTv)
    monkeypatch.setattr(anilist_service, "search_anime", searchAnime)
    monkeypatch.setattr(deezer_service, "search_album", searchAlbum)
    try:
        async with watchApi(pool, account, ALL + ["movies.request", "shows.request", "music.request"]) as api:
            found = (await api.get("/watch/search", params={"q": "Wtst Alpha"})).json()
        assert found["library"][0]["title"] == "Wtst Alpha Action"
        requestable = {(entry["mediaType"], entry["externalId"]): entry for entry in found["requestable"]}
        assert ("movie", ownedTmdb) not in requestable
        assert requestable[("movie", 880002)]["requestStatus"] == "pending"
        assert requestable[("movie", 880003)] == {
            "mediaType": "movie",
            "externalId": 880003,
            "title": "Wtst Brand New",
            "year": 2024,
            "posterPath": None,
            "overview": "New one",
            "requestStatus": None,
            "requestable": True,
        }
        assert requestable[("album", 770001)]["overview"] == "Wtst Band"
        assert {kind for kind, _query in calls} == {"movie", "show", "album"}

        permissions = ALL + ["movies.request", "shows.request", "anime.request", "music.request"]
        for searchType, providers, types in (
            ("movie", {"movie"}, {"movie"}),
            ("music", {"album"}, {"album"}),
            ("anime", {"anime"}, {"anime"}),
        ):
            calls.clear()
            async with watchApi(pool, account, permissions) as api:
                narrowed = (await api.get("/watch/search", params={"q": "Wtst", "type": searchType})).json()
            assert {kind for kind, _query in calls} == providers
            assert {card["mediaType"] for card in narrowed["library"]} <= types
            assert {entry["mediaType"] for entry in narrowed["requestable"]} <= types
        async with watchApi(pool, account, ALL) as api:
            assert (await api.get("/watch/search", params={"q": "Wtst", "type": "album"})).status_code == 422

        calls.clear()
        async with watchApi(pool, account, ALL) as api:
            plain = (await api.get("/watch/search", params={"q": "Wtst Alpha"})).json()
        assert plain["requestable"] == [] and calls == []
        async with watchApi(pool, account, ALL) as api:
            assert (await api.get("/watch/search", params={"q": "  "})).json() == {"library": [], "requestable": []}
    finally:
        await pool.execute("DELETE FROM media_requests WHERE id = $1", requestId)
        await pool.execute("UPDATE movies SET tmdb_id = NULL WHERE id = $1", library["movieNew"])


async def test_random_prefers_fresh_items_and_falls_back_to_the_rest(pool, library, account):
    profileId = account["profileId"]
    await setProgress(pool, profileId, "movie", library["movieNew"], 6000, 6000, watched=True, days=3)
    await setProgress(pool, profileId, "movie", library["movieOld"], 900, 6000)
    async with watchApi(pool, account, ALL) as api:
        for _ in range(8):
            card = (
                await api.get("/watch/random", params={"scope": "genre", "value": ACTION, "mediaType": "movie"})
            ).json()
            assert card["id"] == library["movieThird"] and card["playable"] is True
        await setProgress(pool, profileId, "movie", library["movieThird"], 6000, 6000, watched=True, days=1)
        fallback = await api.get("/watch/random", params={"scope": "genre", "value": ACTION, "mediaType": "movie"})
        assert fallback.status_code == 200
        assert fallback.json()["id"] in {library["movieNew"], library["movieOld"], library["movieThird"]}
        await setProgress(pool, profileId, "movie", library["movieNew"], 6000, 6000, watched=True, days=40)
        again = (
            await api.get("/watch/random", params={"scope": "genre", "value": ACTION, "mediaType": "movie"})
        ).json()
        assert again["id"] == library["movieNew"]


async def test_shuffle_draws_one_item_per_title_and_series_scopes_draw_every_episode(pool, library, account):
    profileId = account["profileId"]
    await setProgress(pool, profileId, "episode", library["episodes"][0], 2500, 2500, watched=True)
    async with watchApi(pool, account, ALL) as api:
        shuffled = (await api.get("/watch/shuffle", params={"scope": "genre", "value": ACTION})).json()["items"]
        kinds = sorted(card["mediaType"] for card in shuffled if card["title"].startswith("Wtst"))
        assert kinds == ["anime_episode", "movie", "movie", "movie"]
        assert all(card["playable"] for card in shuffled)
        episodes = (await api.get("/watch/shuffle", params={"scope": "show", "value": library["show"]})).json()[
            "items"
        ]
        assert sorted(card["id"] for card in episodes) == sorted(library["episodes"][0:3])
        assert all(card["show"]["id"] == library["show"] for card in episodes)
        tracks = (await api.get("/watch/shuffle", params={"scope": "artist", "value": library["artist"]})).json()[
            "items"
        ]
        assert sorted(card["id"] for card in tracks) == sorted([*library["tracks"], library["explicitTrack"]])
        series = (
            await api.get("/watch/shuffle", params={"scope": "genre", "value": ACTION, "mediaType": "show,anime"})
        ).json()["items"]
        assert sorted(card["mediaType"] for card in series if card["title"].startswith("Wtst")) == ["anime_episode"]
        bad = await api.get("/watch/shuffle", params={"scope": "planet"})
        assert bad.status_code == 400
        badType = await api.get("/watch/shuffle", params={"scope": "library", "mediaType": "show,planet"})
        assert badType.status_code == 400
        assert (
            await api.get("/watch/random", params={"scope": "collection", "value": "999999999"})
        ).status_code == 404
    async with watchApi(pool, account, ALL, profileId=account["kidsId"]) as api:
        kidsTracks = (await api.get("/watch/shuffle", params={"scope": "artist", "value": library["artist"]})).json()
        assert sorted(card["id"] for card in kidsTracks["items"]) == sorted(library["tracks"])
        drama = (await api.get("/watch/shuffle", params={"scope": "genre", "value": DRAMA})).json()["items"]
        assert {card["show"]["id"] for card in drama if card["title"].startswith("Wtst")} == {library["show"]}
    async with watchApi(pool, account, VIEW_ALL) as api:
        assert (await api.get("/watch/random", params={"scope": "library"})).status_code == 404
