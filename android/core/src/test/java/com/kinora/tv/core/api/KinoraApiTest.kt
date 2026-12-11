package com.kinora.tv.core.api

import com.kinora.tv.core.RecordedIds
import com.kinora.tv.core.TestServer
import com.kinora.tv.core.model.BrowseFilters
import com.kinora.tv.core.model.MediaRequestCreate
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class KinoraApiTest {
    private val test = TestServer()
    private val api = test.api

    @After
    fun close() = test.close()

    @Test
    fun homeSendsTheAccessTokenToTheWatchRoute() = runBlocking {
        test.fixture("watch_home")
        val home = api.home()
        assertEquals("continue", home.rows.first().id)
        val request = test.server.takeRequest()
        assertEquals("GET", request.method)
        assertEquals("/api/v1/watch/home", request.url.encodedPath)
        assertEquals("Bearer access-1", request.headers["Authorization"])
    }

    @Test
    fun rowPagesEncodeTheRowIdAsOnePathSegment() = runBlocking {
        test.fixture("watch_row_genre")
        api.rowPage("genre:Sci-Fi & Fantasy/Drama", 20, 20)
        val url = test.server.takeRequest().url
        assertEquals(listOf("api", "v1", "watch", "rows", "genre:Sci-Fi & Fantasy/Drama"), url.pathSegments)
        assertEquals("20", url.queryParameter("offset"))
        assertEquals("20", url.queryParameter("limit"))
    }

    @Test
    fun detailAndSummaryUseTheItemRoute() = runBlocking {
        test.fixture("watch_item_show")
        test.fixture("watch_item_summary")
        assertEquals(2, api.item("show", 77).seasons.size)
        assertEquals("Wtst Alpha Action", api.itemSummary("movie", 40).title)
        assertEquals("/api/v1/watch/item/show/77", test.server.takeRequest().url.encodedPath)
        val summary = test.server.takeRequest().url
        assertEquals("/api/v1/watch/item/movie/40", summary.encodedPath)
        assertEquals("summary", summary.queryParameter("fields"))
    }

    @Test
    fun searchSendsTheQuery() = runBlocking {
        test.fixture("watch_search")
        val results = api.search("Wtst Alpha")
        assertEquals(4, results.requestable.size)
        assertEquals("Wtst Alpha", test.server.takeRequest().url.queryParameter("q"))
    }

    @Test
    fun searchNarrowedToOneTypeSendsIt() = runBlocking {
        test.fixture("watch_search_movies")
        val results = api.search("Wtst", "movie")
        assertTrue(results.library.isNotEmpty() && results.library.all { it.mediaType == "movie" })
        assertEquals("movie", test.server.takeRequest().url.queryParameter("type"))
    }

    @Test
    fun browseReadsTheFilterOptionsAndTheBannerSummary() = runBlocking {
        test.fixture("watch_browse_movies_options")
        test.fixture("watch_browse_shows_summary")
        test.fixture("watch_browse_movies")
        val options = api.browseOptions("movies")
        assertEquals("PG", options.ageRatings.single().label)
        val summary = api.browseSummary("shows")
        assertEquals(1, summary.stats["shows"])
        assertTrue(summary.images.isNotEmpty())
        val page = api.browsePage("movies", "title", BrowseFilters(watch = "unwatched", minRating = 5), 0, 60)
        assertEquals(RecordedIds.MOVIE_OLD, page.items.single().id)
        test.server.takeRequest()
        assertEquals("/api/v1/watch/browse/shows/summary", test.server.takeRequest().url.encodedPath)
        assertEquals("5", test.server.takeRequest().url.queryParameter("minRating"))
    }

    @Test
    fun randomAnswersNullWhenNothingCanPlay() = runBlocking {
        test.json("""{"detail":"Nothing here can play right now."}""", code = 404)
        assertNull(api.random("library"))
        val url = test.server.takeRequest().url
        assertEquals("library", url.queryParameter("scope"))
        assertNull(url.queryParameter("value"))
    }

    @Test
    fun shuffleSendsScopeAndValue() = runBlocking {
        test.fixture("watch_shuffle")
        assertEquals(3, api.shuffle("genre", "Wtst Action").size)
        val url = test.server.takeRequest().url
        assertEquals("genre", url.queryParameter("scope"))
        assertEquals("Wtst Action", url.queryParameter("value"))
    }

    @Test
    fun browseSendsEachGenreAsItsOwnKeyAndLeavesUnsetFiltersOut() = runBlocking {
        test.json("""{"items":[{"mediaType":"movie","id":1,"title":"Harbor"}],"more":true,"total":40}""")
        test.json("""{"items":[{"id":9,"name":"The Tides","albumCount":2}],"more":false,"total":1}""")
        // decade belongs to music and kind to shows, so a movies page leaves both out.
        val filters = BrowseFilters(genres = listOf("Drama", "Crime"), picture = "hdr", watch = "unwatched", decade = 1990, kind = "anime")
        val page = api.browsePage("movies", "title", filters, 60, 60, keyword = "heist")
        assertEquals(40, page.total)
        assertEquals("The Tides", api.browseArtists("name", listOf("Rock"), 0, 60).items.single().name)
        val url = test.server.takeRequest().url
        assertEquals("/api/v1/watch/browse/movies", url.encodedPath)
        assertEquals(listOf("Drama", "Crime"), url.queryParameterValues("genre"))
        assertEquals("hdr", url.queryParameter("picture"))
        assertEquals("unwatched", url.queryParameter("watch"))
        assertEquals("heist", url.queryParameter("keyword"))
        assertEquals("60", url.queryParameter("offset"))
        assertNull(url.queryParameter("minRating"))
        assertNull(url.queryParameter("kind"))
        assertNull(url.queryParameter("decade"))
        assertNull(url.queryParameter("artist"))
        val artists = test.server.takeRequest().url
        assertEquals("/api/v1/watch/browse/artists", artists.encodedPath)
        assertEquals(listOf("Rock"), artists.queryParameterValues("genre"))
    }

    @Test
    fun playlistsListOwnAndShared() = runBlocking {
        test.json(
            """{"own":[{"id":1,"name":"Road trip","trackCount":12}],
              "shared":[{"id":2,"name":"Office","isOwner":false,"owner":{"username":"sam","profileName":"Kitchen"}}]}""",
        )
        val lists = api.playlists()
        assertEquals(12, lists.own.single().trackCount)
        assertEquals("Kitchen", lists.shared.single().owner.displayName)
        assertEquals("/api/v1/music/playlists", test.server.takeRequest().url.encodedPath)
    }

    @Test
    fun collectionsListItemsAndPins() = runBlocking {
        test.fixture("watch_collections")
        test.fixture("watch_collection_items")
        test.server.enqueue(mockwebserver3.MockResponse.Builder().code(204).build())
        test.server.enqueue(mockwebserver3.MockResponse.Builder().code(204).build())
        assertEquals(2, api.collections().size)
        assertEquals(1, api.collectionItems(5, 40, 40).items.size)
        api.setCollectionPinned(5, true)
        api.setCollectionPinned(5, false)
        assertNull(test.server.takeRequest().url.queryParameter("all"))
        val items = test.server.takeRequest().url
        assertEquals("/api/v1/watch/collections/5/items", items.encodedPath)
        assertEquals("40", items.queryParameter("offset"))
        val pin = test.server.takeRequest()
        assertEquals("POST" to "/api/v1/watch/collections/5/pin", pin.method to pin.url.encodedPath)
        val unpin = test.server.takeRequest()
        assertEquals("DELETE" to "/api/v1/watch/collections/5/pin", unpin.method to unpin.url.encodedPath)
    }

    @Test
    fun profilesAndSelectionWithPin() = runBlocking {
        test.fixture("profiles")
        test.fixture("profiles_active")
        test.fixture("profiles_select")
        assertEquals(3, api.profiles().size)
        assertFalse(api.activeProfile().chosen!!)
        assertTrue(api.selectProfile(11, "1234").active)
        test.server.takeRequest()
        test.server.takeRequest()
        val select = test.server.takeRequest()
        assertEquals("/api/v1/profiles/11/select", select.url.encodedPath)
        assertEquals("""{"pin":"1234"}""", select.body!!.utf8())
    }

    @Test
    fun wrongPinAndRateLimitsCarryDetailAndRetryAfter() = runBlocking {
        test.fixture("profile_wrong_pin", code = 403)
        test.json("""{"detail":"Too many tries."}""", code = 429, headers = mapOf("Retry-After" to "120"))
        try {
            api.selectProfile(11, "0000")
            fail("A wrong PIN must throw")
        } catch (error: ApiException) {
            assertEquals(403, error.status)
            assertEquals("The PIN is wrong.", error.detail)
        }
        try {
            api.selectProfile(11, "0000")
            fail("A rate limit must throw")
        } catch (error: ApiException) {
            assertTrue(error.isRateLimited)
            assertEquals(120L, error.retryAfterSeconds)
        }
    }

    @Test
    fun validationErrorsReadTheFirstMessage() = runBlocking {
        test.fixture("validation_error", code = 422)
        try {
            api.search("x")
            fail("A validation error must throw")
        } catch (error: ApiException) {
            assertEquals("String should have at most 100 characters", error.detail)
        }
    }

    @Test
    fun requestsPostToTheCollectionRouteWithTheServerFieldNames() = runBlocking {
        test.fixture("request", code = 201)
        val created = api.createRequest(MediaRequestCreate("movie", 880003, "Wtst Brand New", year = 2024))
        assertEquals("pending", created.status)
        val request = test.server.takeRequest()
        assertEquals("/api/v1/requests/", request.url.encodedPath)
        assertTrue(request.body!!.utf8().contains("\"externalId\":880003"))
    }

    @Test
    fun unexpectedBodiesBecomeUnexpectedResponse() = runBlocking {
        test.json("<html>proxy error page</html>")
        try {
            api.home()
            fail("HTML must not parse as the home")
        } catch (_: UnexpectedResponseException) {
        }
    }

    @Test
    fun serverAddressesNormalize() {
        assertEquals("http://192.168.1.20/", ServerAddress.normalize("192.168.1.20")!!.toString())
        assertEquals("http://kinora.lan:8080/", ServerAddress.normalize(" kinora.lan:8080 ")!!.toString())
        assertEquals("https://watch.example.com/", ServerAddress.normalize("https://watch.example.com/api/v1/")!!.toString())
        assertEquals("https://example.com/kinora", ServerAddress.normalize("https://example.com/kinora/?x=1")!!.toString())
        assertNull(ServerAddress.normalize(""))
        assertNull(ServerAddress.normalize("not an address"))
        val server = ServerAddress.normalize("https://example.com/kinora")!!
        assertEquals("https://example.com/kinora/api/v1/watch/home", ServerAddress.endpoint(server, "watch", "home").build().toString())
        assertEquals("https://example.com/kinora", ServerAddress.display(server))
    }

    @Test
    fun imageUrlsBuildTmdbPathsAndKeepAbsoluteOnes() {
        assertEquals("https://image.tmdb.org/t/p/w342/a.jpg", ImageUrls.watchImage("/a.jpg"))
        assertEquals("https://image.tmdb.org/t/p/w780/a.jpg", ImageUrls.watchImage("a.jpg", ImageUrls.STILL))
        assertEquals("https://cdn.example/x.jpg", ImageUrls.watchImage("https://cdn.example/x.jpg"))
        assertNull(ImageUrls.watchImage(null))
    }
}
