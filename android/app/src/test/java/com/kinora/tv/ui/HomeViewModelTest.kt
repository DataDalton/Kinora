package com.kinora.tv.ui

import com.kinora.tv.FakeServer
import com.kinora.tv.MainThreadRule
import com.kinora.tv.RecordedIds.ANIME_EPISODE
import com.kinora.tv.RecordedIds.EPISODE_TWO
import com.kinora.tv.RecordedIds.MOVIE_NEW
import com.kinora.tv.RecordedIds.MOVIE_OLD
import com.kinora.tv.RecordedIds.SHOW
import com.kinora.tv.await
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.BrowseSections
import com.kinora.tv.core.model.WatchCard
import com.kinora.tv.core.model.WatchHome
import com.kinora.tv.core.model.WatchRow
import com.kinora.tv.fixture
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.player.PlayerRequest
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.home.HomeRow
import com.kinora.tv.ui.home.HomeViewModel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

class HomeViewModelTest {
    @get:Rule
    val main = MainThreadRule()
    private val server = FakeServer()
    private val queue = PlayQueue()

    @After
    fun close() = server.close()

    private fun loaded(viewModel: HomeViewModel) = (viewModel.uiState.await { it.rows is LoadState.Ready }.rows as LoadState.Ready).value

    @Test
    fun rowsLoadAndPageWhenTheFocusNearsTheEnd() {
        // The recorded rows all fit on the first page, so this row is marked as having more to page.
        val home = KinoraJson.decodeFromString(WatchHome.serializer(), fixture("watch_home"))
        val paging = home.copy(rows = home.rows.map { if (it.id == "recent-movies") it.copy(more = true) else it })
        server.on("GET", "/watch/home") { KinoraJson.encodeToString(WatchHome.serializer(), paging) }
        // The page repeats the row's last card and adds a card from another row.
        val recent = home.rows.first { it.id == "recent-movies" }
        val added = home.rows.flatMap { it.items }.first { card -> recent.items.none { it.id == card.id } }
        val page = WatchRow(id = recent.id, items = listOf(recent.items.last(), added), more = true)
        server.on("GET", "/watch/rows/recent-movies") { KinoraJson.encodeToString(WatchRow.serializer(), page) }
        val viewModel = HomeViewModel(server.api, queue)
        val rows = loaded(viewModel)
        assertEquals(home.rows.size, rows.size)
        assertEquals("genre" to "Wtst Action", rows.first { it.id == "genre:Wtst Action" }.shuffleScope)

        viewModel.onCardFocused("recent-movies", 0)
        val paged = viewModel.uiState.await { state ->
            (state.rows as LoadState.Ready).value.first { it.id == "recent-movies" }.items.size == 3
        }
        // The page repeats one card the row already shows, which is dropped.
        val row = (paged.rows as LoadState.Ready).value.first { it.id == "recent-movies" }
        assertEquals(true, row.more)
        val pageUrl = server.requestsTo("/watch/rows/recent-movies").single().url
        assertEquals("2", pageUrl.queryParameter("offset"))
        assertEquals("${HomeViewModel.ROW_PAGE_SIZE}", pageUrl.queryParameter("limit"))
    }

    @Test
    fun aFailedHomeShowsTheServerMessage() {
        server.on("GET", "/watch/home", code = 403) { """{"detail":"No media view permission"}""" }
        val viewModel = HomeViewModel(server.api, queue)
        val failed = viewModel.uiState.await { it.rows is LoadState.Failed }
        assertEquals("No media view permission", (failed.rows as LoadState.Failed).message)
    }

    @Test
    fun continueCardsPlayAndTitlesOpenTheirPage() = runBlocking {
        server.onFixture("GET", "/watch/home", "watch_home")
        val viewModel = HomeViewModel(server.api, queue)
        val rows = loaded(viewModel)
        viewModel.open(rows[0].items.single(), rows[0].kind)
        assertEquals(NavTarget.Play(PlayerRequest("movie", MOVIE_NEW)), withTimeout(5000) { viewModel.navigation.first() })
        viewModel.open(rows[3].items.first(), rows[3].kind)
        assertEquals(NavTarget.Detail("movie", MOVIE_NEW), withTimeout(5000) { viewModel.navigation.first() })
        viewModel.open(rows[2].items.single(), rows[2].kind)
        assertEquals(NavTarget.Detail("show", SHOW), withTimeout(5000) { viewModel.navigation.first() })
    }

    @Test
    fun removingAContinueCardTellsTheServerAndReadsTheHomeAgain() {
        server.onFixture("GET", "/watch/home", "watch_home")
        val viewModel = HomeViewModel(server.api, queue)
        val rows = loaded(viewModel)
        val card = rows.first { it.id == "continue" }.items.single()
        server.on("DELETE", "/playback/continue/movie/${card.id}", code = 204) { "" }
        val home = KinoraJson.decodeFromString(WatchHome.serializer(), fixture("watch_home"))
        val without = home.copy(rows = home.rows.map { if (it.id == "continue") it.copy(items = emptyList()) else it })
        server.on("GET", "/watch/home") { KinoraJson.encodeToString(WatchHome.serializer(), without) }

        viewModel.removeFromContinue(card)
        // The row had one card, so the row leaves with it. The title stays in the other rows.
        assertEquals(listOf<String>(), loaded(viewModel).map { it.id }.filter { it == "continue" })
        assertTrue(loaded(viewModel).first { it.id == "recent-movies" }.items.any { it.id == card.id })
        val deadline = System.nanoTime() + 5_000_000_000L
        while (server.requestsTo("/watch/home").size < 2 && System.nanoTime() < deadline) Thread.sleep(10)
        assertEquals("DELETE", server.requestsTo("/playback/continue/movie/${card.id}").single().method)
        assertEquals(2, server.requestsTo("/watch/home").size)
    }

    @Test
    fun aCardTheServerKeepsComesBackWithAMessage() {
        server.onFixture("GET", "/watch/home", "watch_home")
        val viewModel = HomeViewModel(server.api, queue)
        val before = loaded(viewModel)
        val card = before.first { it.id == "continue" }.items.single()
        server.on("DELETE", "/playback/continue/movie/${card.id}", code = 403) { """{"detail":"No permission to view movies"}""" }
        viewModel.removeFromContinue(card)
        val state = viewModel.uiState.await { it.message != null }
        assertEquals("No permission to view movies", state.message)
        assertEquals(before, (state.rows as LoadState.Ready).value)
    }

    @Test
    fun shuffleQueuesThePlayableCards() = runBlocking {
        server.onFixture("GET", "/watch/home", "watch_home")
        server.onFixture("GET", "/watch/shuffle", "watch_shuffle")
        val viewModel = HomeViewModel(server.api, queue)
        val genre = loaded(viewModel).first { it.id == "genre:Wtst Action" }
        viewModel.shuffle(genre)
        val target = withTimeout(5000) { viewModel.navigation.first() } as NavTarget.Play
        assertTrue(target.keepQueue)
        assertEquals(PlayerRequest("anime_episode", ANIME_EPISODE), target.request)
        assertEquals(listOf(ANIME_EPISODE, MOVIE_NEW, MOVIE_OLD), queue.entries.value.map { it.mediaId })
        assertEquals(MOVIE_NEW, queue.next("anime_episode", ANIME_EPISODE)!!.mediaId)
        val sent = server.requestsTo("/watch/shuffle").single().url
        assertEquals("genre", sent.queryParameter("scope"))
        assertEquals("Wtst Action", sent.queryParameter("value"))
    }

    @Test
    fun eachRowKindOpensTheSamePageAsOnTheWeb() {
        server.onFixture("GET", "/watch/home", "watch_home")
        val rows = loaded(HomeViewModel(server.api, queue)).associateBy { it.id }
        assertEquals(NavTarget.Browse(BrowseSections.MOVIES, genre = "Wtst Action"), rows.getValue("genre:Wtst Action").pageTarget)
        val collection = rows.values.first { it.id.startsWith("collection:") }
        assertEquals(NavTarget.Collection(collection.id.substringAfter(':').toLong()), collection.pageTarget)
        assertEquals(null, rows.getValue("continue").pageTarget)
        assertEquals(null, rows.getValue("nextup").pageTarget)
        assertTrue(rows.getValue("genre:Wtst Action").canShuffle && collection.canShuffle)
        assertFalse(rows.getValue("continue").canShuffle)
        fun row(id: String, kind: String, items: List<WatchCard> = emptyList()) = HomeRow(id, "Row", kind, items, more = false)
        assertEquals(NavTarget.Browse(BrowseSections.SHOWS, sort = "added"), row("recent-anime", WatchRow.KIND_RECENT).pageTarget)
        assertEquals(NavTarget.Browse(BrowseSections.ALBUMS, sort = "added"), row("recent-albums", WatchRow.KIND_RECENT).pageTarget)
        assertEquals(NavTarget.Picker(row = "quick:short"), row("quick:short", WatchRow.KIND_PICK).pageTarget)
        assertTrue(row("quick:short", WatchRow.KIND_PICK).canShuffle)
        assertEquals(NavTarget.Section(TopSection.Later), row("later", WatchRow.KIND_LATER).pageTarget)
        assertEquals(NavTarget.Section(TopSection.Later), row("catchup", WatchRow.KIND_CATCH_UP).pageTarget)
        assertEquals(NavTarget.Detail("movie", 12), row("because:movie:12", WatchRow.KIND_BECAUSE).pageTarget)
        assertEquals(null, row("coming", WatchRow.KIND_COMING).pageTarget)
        assertFalse(row("because:movie:12", WatchRow.KIND_BECAUSE).canShuffle)
        val shows = listOf(WatchCard("show", 1), WatchCard("anime_episode", 2), WatchCard("movie", 3))
        assertEquals(NavTarget.Browse(BrowseSections.SHOWS, genre = "Drama"), row("genre:Drama", WatchRow.KIND_GENRE, shows).pageTarget)
    }

    @Test
    fun aQuickPickRowShufflesThePickersFilter() = runBlocking {
        server.onFixture("GET", "/watch/picker/shuffle", "watch_shuffle")
        val viewModel = HomeViewModel(server.api, queue)
        viewModel.shuffle(HomeRow("quick:unseen:Drama", "Unseen drama", WatchRow.KIND_PICK, emptyList(), more = false))
        assertTrue((withTimeout(5000) { viewModel.navigation.first() } as NavTarget.Play).keepQueue)
        val sent = server.requestsTo("/watch/picker/shuffle").single().url
        assertEquals("quick:unseen:Drama", sent.queryParameter("row"))
        assertEquals(null, sent.queryParameter("genre"))
    }

    @Test
    fun playSomethingSaysSoWhenNothingCanPlay() {
        server.onFixture("GET", "/watch/home", "watch_home")
        server.on("GET", "/watch/random", code = 404) { """{"detail":"Nothing here can play right now."}""" }
        val viewModel = HomeViewModel(server.api, queue)
        loaded(viewModel)
        viewModel.playSomething()
        val state = viewModel.uiState.await { it.message != null }
        assertEquals("Nothing new to play right now.", state.message)
    }

    @Test
    fun playSomethingPlaysTheRandomCard() = runBlocking {
        server.onFixture("GET", "/watch/home", "watch_home")
        server.onFixture("GET", "/watch/random", "watch_random")
        val viewModel = HomeViewModel(server.api, queue)
        loaded(viewModel)
        viewModel.playSomething()
        assertEquals(NavTarget.Play(PlayerRequest("episode", EPISODE_TWO)), withTimeout(5000) { viewModel.navigation.first() })
    }

    @Test
    fun downloadsOnTheirWayFillArrivingSoonAndOpenTheirItem() = runBlocking {
        server.onFixture("GET", "/watch/home", "watch_home")
        // The recorded library has no download in progress, so the answer is written here.
        server.on("GET", "/library-tie-ins/arriving") {
            """{"entries":[{"hash":"h","mediaType":"movie","mediaId":$MOVIE_NEW,"title":"Wtst Movie","progress":0.5,""" +
                """"state":"downloading","secondsLeft":600.0}],"playWhileDownloading":true}"""
        }
        assertTrue(HomeViewModel(server.api, queue).uiState.value.arriving.isEmpty())
        val viewModel = HomeViewModel(server.api, queue, server.playback)
        val entry = viewModel.uiState.await { it.arriving.isNotEmpty() }.arriving.single()
        assertEquals("", server.requestsTo("/library-tie-ins/arriving").last().url.query.orEmpty())
        viewModel.openArriving(entry)
        assertEquals(NavTarget.Detail("movie", MOVIE_NEW), withTimeout(5000) { viewModel.navigation.first() })
    }
}
