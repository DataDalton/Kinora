package com.kinora.tv.ui

import com.kinora.tv.FakeServer
import com.kinora.tv.MainThreadRule
import com.kinora.tv.RecordedIds
import com.kinora.tv.await
import com.kinora.tv.core.model.BrowseAgeRating
import com.kinora.tv.core.model.BrowseFilters
import com.kinora.tv.core.model.BrowseSections
import com.kinora.tv.core.model.BrowseSettings
import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.ui.browse.ArtistsViewModel
import com.kinora.tv.ui.browse.BrowseChoices
import com.kinora.tv.ui.browse.BrowseLink
import com.kinora.tv.ui.browse.BrowseSettingsStore
import com.kinora.tv.ui.browse.BrowseViewModel
import com.kinora.tv.ui.browse.PlaylistViewModel
import com.kinora.tv.ui.browse.bannerStatsLine
import com.kinora.tv.ui.browse.decodeStoredSettings
import com.kinora.tv.ui.components.LibraryAccess
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.util.concurrent.ConcurrentHashMap

/** Keeps browse settings in memory, by profile and page. */
private class MemorySettings : BrowseSettingsStore {
    val saved = ConcurrentHashMap<String, BrowseSettings>()

    override suspend fun read(profileId: Long?, page: String, defaults: BrowseSettings) = saved["$profileId.$page"] ?: defaults

    override suspend fun write(profileId: Long?, page: String, settings: BrowseSettings) {
        saved["$profileId.$page"] = settings
    }
}

private fun cards(type: String, from: Int, count: Int): String =
    (from until from + count).joinToString(",") { """{"mediaType":"$type","id":$it,"title":"Title $it","playable":true}""" }

class BrowseViewModelTest {
    @get:Rule
    val main = MainThreadRule()
    private val server = FakeServer()
    private val settings = MemorySettings()
    private val playQueue = PlayQueue()

    @After
    fun close() = server.close()

    private fun movies(artistId: Long? = null, section: String = BrowseSections.MOVIES) =
        BrowseViewModel(server.api, playQueue, settings, 5, section, artistId)

    @Test
    fun startsWithTheProfilesSavedSortAndFilters() {
        settings.saved["5.movies"] = BrowseSettings(
            "title",
            BrowseFilters(genres = listOf("Drama", "Crime"), watch = "unwatched", decade = 1990, kind = "anime", maxAge = 12),
        )
        server.on("GET", "/watch/browse/movies") { """{"items":[${cards("movie", 1, 2)}],"more":false,"total":2}""" }
        server.on("GET", "/watch/browse/movies/options") { """{"genres":[{"name":"Drama","count":2}],"decades":[1990,2000]}""" }
        val state = movies().uiState.await { it.items is LoadState.Ready && it.options.decades.isNotEmpty() }
        assertEquals(2, state.total)
        val url = server.requestsTo("/watch/browse/movies").single().url
        assertEquals("title", url.queryParameter("sort"))
        assertEquals(listOf("Drama", "Crime"), url.queryParameterValues("genre"))
        assertEquals("unwatched", url.queryParameter("watch"))
        assertEquals("12", url.queryParameter("maxAge"))
        // Decade belongs to music and kind to shows, so a stored value of either is never sent for movies.
        assertNull(url.queryParameter("decade"))
        assertNull(url.queryParameter("kind"))
        assertNull(url.queryParameter("artist"))
        assertNull(url.queryParameter("keyword"))
    }

    @Test
    fun aChangedFilterReloadsAndIsKeptForTheProfile() {
        server.on("GET", "/watch/browse/movies") { """{"items":[${cards("movie", 1, 1)}],"more":false,"total":1}""" }
        server.on("GET", "/watch/browse/movies/options") { """{"genres":[],"decades":[1980,1990]}""" }
        val viewModel = movies()
        viewModel.uiState.await { it.items is LoadState.Ready && it.options.decades.isNotEmpty() }
        viewModel.toggleGenre("Crime")
        viewModel.setFilters { it.copy(picture = "dv", runtime = "short", minRating = 7) }
        viewModel.setSort("title")
        val state = viewModel.uiState.await {
            it.items is LoadState.Ready && server.requestsTo("/watch/browse/movies").last().url.queryParameter("sort") == "title"
        }
        assertEquals(BrowseFilters(genres = listOf("Crime"), picture = "dv", runtime = "short", minRating = 7), state.filters)
        assertEquals("title", state.settings.sort)
        val last = server.requestsTo("/watch/browse/movies").last().url
        assertEquals(listOf("Crime"), last.queryParameterValues("genre"))
        assertEquals("dv", last.queryParameter("picture"))
        assertEquals("short", last.queryParameter("runtime"))
        assertEquals("7", last.queryParameter("minRating"))
        runBlocking { withTimeout(5000) { while (settings.saved["5.movies"] != state.settings) delay(20) } }
        viewModel.clearFilters()
        assertTrue(viewModel.uiState.value.filters.isEmpty)
    }

    @Test
    fun focusNearTheEndReadsTheNextPage() {
        server.on("GET", "/watch/browse/shows") { """{"items":[${cards("show", 1, 60)}],"more":true,"total":61}""" }
        server.on("GET", "/watch/browse/shows/options") { """{"genres":[],"decades":[]}""" }
        val viewModel = movies(section = BrowseSections.SHOWS)
        viewModel.uiState.await { it.items is LoadState.Ready }
        server.on("GET", "/watch/browse/shows") { """{"items":[${cards("anime", 61, 1)}],"more":false}""" }
        viewModel.onCardFocused(10)
        assertEquals(1, server.requestsTo("/watch/browse/shows").size)
        viewModel.onCardFocused(55)
        val state = viewModel.uiState.await { (it.items as? LoadState.Ready)?.value?.size == 61 }
        assertFalse(state.more)
        assertEquals(61, state.total)
        assertEquals("60", server.requestsTo("/watch/browse/shows").last().url.queryParameter("offset"))
    }

    @Test
    fun shuffleCoversShowsAndAnimeAndQueuesWhatPlays() {
        server.on("GET", "/watch/browse/shows") { """{"items":[],"more":false,"total":0}""" }
        server.on("GET", "/watch/browse/shows/options") { """{"genres":[],"decades":[]}""" }
        server.on("GET", "/watch/shuffle") {
            """{"items":[
              {"mediaType":"episode","id":7,"title":"One","playable":true},
              {"mediaType":"anime_episode","id":8,"title":"Two","playable":true}]}"""
        }
        val viewModel = movies(section = BrowseSections.SHOWS)
        val target = runBlocking {
            viewModel.shuffle()
            withTimeout(5000) { viewModel.navigation.first() }
        }
        assertEquals(NavTarget.Play(com.kinora.tv.player.PlayerRequest("episode", 7), keepQueue = true), target)
        assertEquals(2, playQueue.entries.value.size)
        val url = server.requestsTo("/watch/shuffle").single().url
        assertEquals("library", url.queryParameter("scope"))
        assertEquals("show,anime", url.queryParameter("mediaType"))
    }

    @Test
    fun anArtistsAlbumsAreNamedAndShuffledByArtist() {
        server.on("GET", "/watch/browse/albums") { """{"items":[${cards("album", 4, 1)}],"more":false,"total":1,"artistName":"The Tides"}""" }
        server.on("GET", "/watch/browse/albums/options") { """{"genres":[],"decades":[]}""" }
        server.on("GET", "/watch/shuffle") { """{"items":[]}""" }
        val viewModel = movies(artistId = 9, section = BrowseSections.ALBUMS)
        assertEquals("The Tides", viewModel.uiState.await { it.artistName != null }.artistName)
        assertEquals("9", server.requestsTo("/watch/browse/albums").single().url.queryParameter("artist"))
        assertFalse(viewModel.isVideo)
        assertFalse(viewModel.sorts.any { it.key == "rating" })
        viewModel.shuffle()
        assertEquals("Nothing here can play yet.", viewModel.uiState.await { it.message != null }.message)
        val shuffle = server.requestsTo("/watch/shuffle").single().url
        assertEquals("artist" to "9", shuffle.queryParameter("scope") to shuffle.queryParameter("value"))
    }

    @Test
    fun artistsKeepTheirSortAndGenres() {
        server.on("GET", "/watch/browse/artists") {
            """{"items":[{"id":9,"name":"The Tides","imageUrl":null,"albumCount":3}],"more":false,"total":1}"""
        }
        server.on("GET", "/watch/browse/albums/options") { """{"genres":[{"name":"Rock","count":3}],"decades":[]}""" }
        val viewModel = ArtistsViewModel(server.api, settings, 5)
        val state = viewModel.uiState.await { it.items is LoadState.Ready && it.genres.isNotEmpty() }
        assertEquals("name", server.requestsTo("/watch/browse/artists").single().url.queryParameter("sort"))
        assertEquals(3, (state.items as LoadState.Ready).value.single().albumCount)
        viewModel.setSort("added")
        viewModel.toggleGenre("Rock")
        viewModel.uiState.await {
            it.items is LoadState.Ready && server.requestsTo("/watch/browse/artists").last().url.queryParameterValues("genre") == listOf("Rock")
        }
        val last = server.requestsTo("/watch/browse/artists").last().url
        assertEquals("added", last.queryParameter("sort"))
        assertEquals(listOf("Rock"), last.queryParameterValues("genre"))
        runBlocking { withTimeout(5000) { while (settings.saved["5.artists"]?.filters?.genres != listOf("Rock")) delay(20) } }
    }

    @Test
    fun aPlaylistPlaysFromTheChosenSongAndSkipsSongsWithoutAFile() {
        server.on("GET", "/music/playlists/1") {
            """{"id":1,"name":"Road trip","trackCount":3,"durationSeconds":600,"isOwner":true,"owner":{"username":"sam"},"tracks":[
              {"entryId":1,"track":{"id":11,"title":"Shore","hasFile":true,"durationSeconds":200}},
              {"entryId":2,"track":{"id":12,"title":"Missing","hasFile":false}},
              {"entryId":3,"track":{"id":13,"title":"Pier","hasFile":true}}]}"""
        }
        val viewModel = PlaylistViewModel(server.api, playQueue, 1)
        val playlist = (viewModel.uiState.await { it is LoadState.Ready } as LoadState.Ready).value
        assertEquals(listOf("Shore", "Missing", "Pier"), playlist.songs.map { it.title })
        val target = runBlocking {
            viewModel.play(playlist.songs[2])
            withTimeout(5000) { viewModel.navigation.first() }
        }
        assertEquals(NavTarget.Play(com.kinora.tv.player.PlayerRequest(MediaTypes.TRACK, 13), keepQueue = true), target)
        assertEquals(listOf(11L, 13L), playQueue.entries.value.map { it.mediaId })
    }

    @Test
    fun smartPlaylistsListTheirSongsDirectly() {
        server.on("GET", "/music/playlists/2") {
            """{"id":2,"name":"Most played","kind":"smart","tracks":[{"id":21,"title":"Tide","hasFile":true}]}"""
        }
        val viewModel = PlaylistViewModel(server.api, playQueue, 2)
        val playlist = (viewModel.uiState.await { it is LoadState.Ready } as LoadState.Ready).value
        assertEquals(21L, playlist.songs.single().id)
    }

    @Test
    fun theTopBarListsOnlyLibrariesTheAccountMayView() {
        assertEquals(LibraryAccess(movies = true, shows = true, music = false), LibraryAccess.from(setOf("movies.view", "anime.view")))
        assertEquals(LibraryAccess.None, LibraryAccess.from(emptySet()))
    }

    @Test
    fun aGenreLinkShowsThatGenreAloneAndIsKeptForTheProfile() {
        settings.saved["5.shows"] = BrowseSettings("rating", BrowseFilters(genres = listOf("Drama"), watch = "watched"))
        server.on("GET", "/watch/browse/shows") { """{"items":[],"more":false,"total":0}""" }
        server.onFixture("GET", "/watch/browse/shows/options", "watch_browse_movies_options")
        server.onFixture("GET", "/watch/browse/shows/summary", "watch_browse_shows_summary")
        val viewModel = BrowseViewModel(server.api, playQueue, settings, 5, BrowseSections.SHOWS, link = BrowseLink(genre = "Comedy"))
        val state = viewModel.uiState.await { it.items is LoadState.Ready && it.summary != null && it.options.ageRatings.isNotEmpty() }
        assertEquals(BrowseSettings("rating", BrowseFilters(genres = listOf("Comedy"))), state.settings)
        assertEquals(listOf("Comedy"), server.requestsTo("/watch/browse/shows").single().url.queryParameterValues("genre"))
        runBlocking { withTimeout(5000) { while (settings.saved["5.shows"] != state.settings) delay(20) } }
        assertEquals(listOf("2 shows", "1 in progress"), bannerStatsLine(BrowseSections.SHOWS, state.summary!!.stats))
        assertEquals(10, state.options.ageRatings.single().age)
    }

    @Test
    fun aSortLinkKeepsTheSortOnlyAndAnUnknownSortChangesNothing() {
        assertEquals(BrowseSettings("added"), BrowseLink(sort = "added").applyTo(BrowseSettings("title", BrowseFilters(watch = "watched"))))
        assertNull(BrowseLink(sort = "loudest").applyTo(BrowseSettings("title")))
        assertNull(BrowseLink(keyword = "heist").applyTo(BrowseSettings("title")))
    }

    @Test
    fun aKeywordNarrowsThePageUntilItIsCleared() {
        server.onFixture("GET", "/watch/browse/movies", "watch_browse_movies")
        server.on("GET", "/watch/browse/movies/options") { """{"genres":[],"decades":[]}""" }
        val viewModel = BrowseViewModel(server.api, playQueue, settings, 5, BrowseSections.MOVIES, link = BrowseLink(keyword = " heist "))
        val state = viewModel.uiState.await { it.items is LoadState.Ready }
        assertEquals("heist", state.keyword)
        // The recorded page lists the one unwatched movie rated 5 and up.
        assertEquals(RecordedIds.MOVIE_OLD, (state.items as LoadState.Ready).value.single().id)
        assertEquals("heist", server.requestsTo("/watch/browse/movies").single().url.queryParameter("keyword"))
        viewModel.clearKeyword()
        viewModel.uiState.await { it.items is LoadState.Ready && server.requestsTo("/watch/browse/movies").size == 2 }
        assertNull(server.requestsTo("/watch/browse/movies").last().url.queryParameter("keyword"))
        assertNull(settings.saved["5.movies"])
    }

    @Test
    fun storedFiltersOfOlderVersionsMoveToTheNewOnes() {
        val old = """{"sort":"title","filters":{"genres":["Drama"],"decade":1990,"resolution":"2160p","hdr":false,"unwatched":true}}"""
        assertEquals(
            BrowseSettings("title", BrowseFilters(genres = listOf("Drama"), decade = 1990, watch = "unwatched", picture = "4k")),
            decodeStoredSettings(old, BrowseSettings()),
        )
        val hdr = """{"sort":"added","filters":{"resolution":"1080p","hdr":true}}"""
        assertEquals(BrowseSettings("added", BrowseFilters(picture = "hdr")), decodeStoredSettings(hdr, BrowseSettings()))
        val dropped = """{"sort":"added","filters":{"resolution":"720p"}}"""
        assertEquals(BrowseSettings("added"), decodeStoredSettings(dropped, BrowseSettings()))
        assertEquals(BrowseSettings("year"), decodeStoredSettings("not json", BrowseSettings("year")))
    }

    @Test
    fun theFilterChoicesUseTheWebLabels() {
        assertEquals(listOf("All movies", "Unwatched", "In progress", "Watched"), BrowseChoices.watch(BrowseSections.MOVIES).map { it.label })
        assertEquals("All shows", BrowseChoices.watch(BrowseSections.SHOWS).first().label)
        assertEquals(listOf("Any decade", "2020s", "1990s"), BrowseChoices.decades(listOf(1990, 2020)).map { it.label })
        val ages = BrowseChoices.ages(listOf(BrowseAgeRating(13, "PG-13", 4), BrowseAgeRating(18, null, 2)))
        assertEquals(listOf("Any age rating", "PG-13 and under", "Age 18 and under"), ages.map { it.label })
        assertEquals(
            listOf("1,204 movies"),
            bannerStatsLine(BrowseSections.MOVIES, mapOf("total" to 1204, "unwatched" to 3, "inProgress" to 0, "uhd" to 12, "hdr" to 2)),
        )
        assertEquals(listOf("0 movies", "1 in progress"), bannerStatsLine(BrowseSections.MOVIES, mapOf("inProgress" to 1)))
        assertEquals(
            listOf("42 shows", "3 in progress"),
            bannerStatsLine(BrowseSections.SHOWS, mapOf("shows" to 40, "anime" to 2, "continuing" to 5, "unwatched" to 1207, "inProgress" to 3)),
        )
        assertEquals(
            listOf("12 albums", "4 artists", "140 songs"),
            bannerStatsLine(BrowseSections.ALBUMS, mapOf("albums" to 12, "artists" to 4, "tracks" to 140)),
        )
        assertEquals(listOf("0 albums"), bannerStatsLine(BrowseSections.ALBUMS, emptyMap()))
        assertTrue(BrowseFilters(decade = 1990).isFilteringIn(BrowseSections.ALBUMS))
        assertFalse(BrowseFilters(decade = 1990).isFilteringIn(BrowseSections.MOVIES))
    }
}
