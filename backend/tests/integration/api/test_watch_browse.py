"""Watch mode browse pages. Every movie, show and album the viewer may see comes sorted and filtered by genre,
decade, resolution, HDR and the profile's unwatched items, pages without gaps, and follows the view permissions and
the profile's content filter. The artist list counts each artist's playable albums."""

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

__all__ = ["account", "library"]


async def browse(api, section, **params):
    response = await api.get(f"/watch/browse/{section}", params={"limit": 120, **params})
    assert response.status_code == 200, response.text
    return response.json()


async def test_movies_sort_by_title_and_year_within_a_genre(pool, library, account):
    async with watchApi(pool, account, ALL) as api:
        byTitle = await browse(api, "movies", genre=ACTION, sort="title")
        assert ours(byTitle["items"]) == [
            ("movie", "Wtst Alpha Action"),
            ("movie", "Wtst Beta Action"),
            ("movie", "Wtst Epsilon Action"),
        ]
        assert byTitle["total"] == 3 and byTitle["more"] is False
        byYear = await browse(api, "movies", genre=ACTION, sort="yearDesc")
        assert [card["title"] for card in byYear["items"]] == [
            "Wtst Beta Action",
            "Wtst Alpha Action",
            "Wtst Epsilon Action",
        ]


async def test_movies_filter_by_decade_resolution_and_hdr(pool, library, account):
    async with watchApi(pool, account, ALL) as api:
        nineties = await browse(api, "movies", genre=[ACTION, "Wtst Horror"], decade=1990, sort="title")
        assert ours(nineties["items"]) == [
            ("movie", "Wtst Alpha Action"),
            ("movie", "Wtst Beta Action"),
            ("movie", "Wtst Epsilon Action"),
        ]
        noughties = await browse(api, "movies", genre=[ACTION, "Wtst Horror"], decade=2000)
        assert ours(noughties["items"]) == [("movie", "Wtst Delta Horror")]
        fullHd = await browse(api, "movies", genre=[ACTION, "Wtst Horror"], resolution="1080p", sort="title")
        assert ours(fullHd["items"]) == [("movie", "Wtst Alpha Action"), ("movie", "Wtst Beta Action")]
        hdr = await browse(api, "movies", genre=[ACTION, "Wtst Horror"], hdr="true")
        assert ours(hdr["items"]) == [("movie", "Wtst Alpha Action")]
        assert (await api.get("/watch/browse/movies", params={"resolution": "8k"})).status_code == 400
        assert (await api.get("/watch/browse/everything")).status_code == 422


async def test_unwatched_leaves_out_what_the_profile_finished(pool, library, account):
    profileId = account["profileId"]
    await setProgress(pool, profileId, "movie", library["movieNew"], 6000, 6000, watched=True)
    await setProgress(pool, profileId, "movie", library["movieOld"], 600, 6000)
    for episodeId in library["episodes"][:3]:
        await setProgress(pool, profileId, "episode", episodeId, 2500, 2500, watched=True)
    async with watchApi(pool, account, ALL) as api:
        movies = await browse(api, "movies", genre=ACTION, unwatched="true", sort="title")
        assert ours(movies["items"]) == [("movie", "Wtst Beta Action"), ("movie", "Wtst Epsilon Action")]
        shows = await browse(api, "shows", genre=DRAMA, unwatched="true")
        assert ours(shows["items"]) == [("show", "Wtst Show Mature")]
    async with watchApi(pool, account, ALL, profileId=account["otherId"]) as api:
        movies = await browse(api, "movies", genre=ACTION, unwatched="true")
        assert len(ours(movies["items"])) == 3


async def test_shows_hold_shows_and_anime_and_follow_the_kids_filter(pool, library, account):
    async with watchApi(pool, account, ALL) as api:
        drama = await browse(api, "shows", genre=DRAMA, sort="title")
        assert ours(drama["items"]) == [("show", "Wtst Show Mature"), ("show", "Wtst Show One")]
        action = await browse(api, "shows", genre=ACTION)
        assert ours(action["items"]) == [("anime", "Wtst Anime")]
    async with watchApi(pool, account, ALL, profileId=account["kidsId"]) as api:
        drama = await browse(api, "shows", genre=DRAMA)
        assert ours(drama["items"]) == [("show", "Wtst Show One")]
        movies = await browse(api, "movies", genre=ACTION, sort="title")
        assert ours(movies["items"]) == [("movie", "Wtst Alpha Action"), ("movie", "Wtst Epsilon Action")]


async def test_pages_follow_each_other_without_gaps_or_repeats(pool, library, account):
    async with watchApi(pool, account, ALL) as api:
        everything = await browse(api, "movies", genre=[ACTION, "Wtst Horror"], sort="title")
        paged, offset = [], 0
        while True:
            page = await browse(api, "movies", genre=[ACTION, "Wtst Horror"], sort="title", offset=offset, limit=1)
            if offset:
                assert page["total"] is None
            paged += page["items"]
            offset += len(page["items"])
            if not page["more"]:
                break
        assert [card["id"] for card in paged] == [card["id"] for card in everything["items"]]
        assert everything["total"] == 4


async def test_sections_follow_the_view_permissions(pool, library, account):
    async with watchApi(pool, account, ["movies.view"]) as api:
        shows = await browse(api, "shows")
        assert shows == {"items": [], "more": False, "total": 0}
        movies = await browse(api, "movies", genre=ACTION)
        assert movies["items"] and all(card["playable"] is False for card in movies["items"])
        assert (await api.get("/watch/browse/artists")).json()["items"] == []
        assert (await api.get("/watch/browse/shows/options")).json() == {"genres": [], "decades": [], "ageRatings": []}


async def test_options_list_the_genres_and_decades_the_viewer_can_see(pool, library, account):
    async with watchApi(pool, account, ALL) as api:
        options = (await api.get("/watch/browse/movies/options")).json()
        counts = {genre["name"]: genre["count"] for genre in options["genres"]}
        assert counts[ACTION] == 3 and counts["Wtst Horror"] == 1
        assert {1990, 2000} <= set(options["decades"])
        shows = (await api.get("/watch/browse/shows/options")).json()
        showCounts = {genre["name"]: genre["count"] for genre in shows["genres"]}
        assert showCounts[DRAMA] == 2 and showCounts[ACTION] == 1
    async with watchApi(pool, account, ALL, profileId=account["kidsId"]) as api:
        options = (await api.get("/watch/browse/movies/options")).json()
        counts = {genre["name"]: genre["count"] for genre in options["genres"]}
        assert counts[ACTION] == 2 and "Wtst Horror" not in counts


async def test_artists_count_their_playable_albums_and_open_as_an_album_filter(pool, library, account):
    async with watchApi(pool, account, ALL) as api:
        artists = (await api.get("/watch/browse/artists", params={"genre": ROCK})).json()
        assert artists["items"] == [
            {"id": library["artist"], "name": "Wtst Artist", "imageUrl": None, "albumCount": 2}
        ]
        assert artists["total"] == 1
        albums = await browse(api, "albums", artist=library["artist"], sort="title")
        assert albums["artistName"] == "Wtst Artist"
        assert ours(albums["items"]) == [("album", "Wtst Album Clean"), ("album", "Wtst Album Explicit")]
        assert (await api.get("/watch/browse/artists", params={"sort": "loudest"})).status_code == 422
    async with watchApi(pool, account, ALL, profileId=account["kidsId"]) as api:
        artists = (await api.get("/watch/browse/artists", params={"genre": ROCK})).json()
        assert [artist["albumCount"] for artist in artists["items"]] == [1]
        albums = await browse(api, "albums", artist=library["artist"])
        assert ours(albums["items"]) == [("album", "Wtst Album Clean")]
