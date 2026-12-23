package com.kinora.tv.ui

import com.kinora.tv.FakeServer
import com.kinora.tv.MainThreadRule
import com.kinora.tv.RecordedIds.ALBUM
import com.kinora.tv.RecordedIds.EPISODE_ONE
import com.kinora.tv.RecordedIds.EPISODE_TWO
import com.kinora.tv.RecordedIds.MOVIE_NEW
import com.kinora.tv.RecordedIds.SHOW
import com.kinora.tv.RecordedIds.TRACK_ONE
import com.kinora.tv.RecordedIds.TRACK_TWO
import com.kinora.tv.await
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.CardProgress
import com.kinora.tv.core.model.WatchDetail
import com.kinora.tv.core.model.WatchNext
import com.kinora.tv.fixture
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.player.PlayerRequest
import com.kinora.tv.ui.detail.DetailViewModel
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

class DetailViewModelTest {
    @get:Rule
    val main = MainThreadRule()
    private val server = FakeServer()
    private val queue = PlayQueue()

    @After
    fun close() = server.close()

    private fun detail(name: String) = KinoraJson.decodeFromString(WatchDetail.serializer(), fixture(name))

    @Test
    fun aMovieWithProgressOffersResumeAndPlayFromStart() {
        val actions = DetailViewModel.playActions(detail("watch_item_movie"))
        assertEquals(listOf("Resume from 10:00", "Play from start"), actions.map { it.label })
        assertEquals(PlayerRequest("movie", MOVIE_NEW, 600.0), actions[0].request)
        assertEquals(PlayerRequest("movie", MOVIE_NEW, 0.0), actions[1].request)
    }

    @Test
    fun aSeriesPlaysItsNextEpisode() {
        val show = detail("watch_item_show")
        assertEquals(PlayerRequest("episode", EPISODE_TWO, 0.0), DetailViewModel.playActions(show).single().request)
        assertEquals("Play S1E2 Wtst Episode 2", DetailViewModel.playActions(show).single().label)
        val anime = DetailViewModel.playActions(detail("watch_item_anime")).single()
        assertEquals("Play S1E1", anime.label)
        assertEquals(0.0, anime.request.startPosition!!, 0.0)
        assertEquals(0, DetailViewModel.startSeason(show))
    }

    @Test
    fun aFullyWatchedSeriesPlaysAgainFromItsFirstEpisode() {
        val done = detail("watch_item_show").copy(next = null, again = WatchNext("episode", EPISODE_ONE, "S1E1"))
        val again = DetailViewModel.playActions(done).single()
        assertEquals("Play again", again.label)
        assertEquals(PlayerRequest("episode", EPISODE_ONE, 0.0), again.request)
    }

    @Test
    fun episodesResumeUnlessFinished() {
        assertEquals(0.0, DetailViewModel.startFor(CardProgress(2500.0, 2600.0, true))!!, 0.0)
        assertEquals(120.0, DetailViewModel.startFor(CardProgress(120.0, 2600.0, false))!!, 0.0)
        // A watched episode played again continues, and one barely started begins again.
        assertEquals(120.0, DetailViewModel.startFor(CardProgress(120.0, 2600.0, true))!!, 0.0)
        assertEquals(0.0, DetailViewModel.startFor(CardProgress(59.0, 2600.0, false))!!, 0.0)
        assertNull(DetailViewModel.startFor(null))
        assertEquals("1:02:03", DetailViewModel.formatClock(3723.0))
    }

    @Test
    fun loadsTheItemAndPlaysAnEpisodeFromItsProgress() = runBlocking {
        server.onFixture("GET", "/watch/item/show/$SHOW", "watch_item_show")
        val viewModel = DetailViewModel(server.api, queue, "show", SHOW)
        val state = viewModel.uiState.await { it.detail is LoadState.Ready }
        val episodes = (state.detail as LoadState.Ready).value.seasons.first().episodes
        viewModel.playEpisode(episodes[0])
        assertEquals(
            NavTarget.Play(PlayerRequest("episode", EPISODE_ONE, 0.0)),
            withTimeout(5000) { viewModel.navigation.first() },
        )
    }

    @Test
    fun albumTracksQueueFromTheChosenOne() = runBlocking {
        server.onFixture("GET", "/watch/item/album/$ALBUM", "watch_item_album")
        val viewModel = DetailViewModel(server.api, queue, "album", ALBUM)
        val album = (viewModel.uiState.await { it.detail is LoadState.Ready }.detail as LoadState.Ready).value
        viewModel.playTrack(album.tracks.first())
        val target = withTimeout(5000) { viewModel.navigation.first() } as NavTarget.Play
        assertTrue(target.keepQueue)
        assertEquals(PlayerRequest("track", TRACK_ONE), target.request)
        assertEquals(listOf(TRACK_ONE, TRACK_TWO), queue.entries.value.map { it.mediaId })
    }

    @Test
    fun shuffleAsksTheServerForTheSeries() = runBlocking {
        server.onFixture("GET", "/watch/item/show/$SHOW", "watch_item_show")
        server.onFixture("GET", "/watch/shuffle", "watch_shuffle")
        val viewModel = DetailViewModel(server.api, queue, "show", SHOW)
        viewModel.uiState.await { it.detail is LoadState.Ready }
        viewModel.shuffle()
        withTimeout(5000) { viewModel.navigation.first() }
        val url = server.requestsTo("/watch/shuffle").single().url
        assertEquals("show", url.queryParameter("scope"))
        assertEquals("$SHOW", url.queryParameter("value"))
    }

    @Test
    fun aMissingItemShowsTheServerMessage() {
        server.on("GET", "/watch/item/movie/9", code = 404) { """{"detail":"Item not found"}""" }
        val viewModel = DetailViewModel(server.api, queue, "movie", 9)
        val failed = viewModel.uiState.await { it.detail is LoadState.Failed }.detail as LoadState.Failed
        assertEquals("Item not found", failed.message)
    }

    @Test
    fun arrivingDownloadsLoadForTheItemAndPlayWhileDownloading() = runBlocking {
        server.onFixture("GET", "/watch/item/show/$SHOW", "watch_item_show")
        // The recorded library has no download in progress, so the answer is written here.
        server.on("GET", "/library-tie-ins/arriving") {
            """{"entries":[{"hash":"h","mediaType":"show","mediaId":$SHOW,"title":"Show","progress":0.4,"state":"downloading",""" +
                """"episodes":[{"id":$EPISODE_TWO,"mediaType":"episode","season":1,"episode":2,"title":"Two","hasFile":false}]}],""" +
                """"playWhileDownloading":true}"""
        }
        assertFalse(DetailViewModel(server.api, queue, "show", SHOW).showsArriving)
        val viewModel = DetailViewModel(server.api, queue, "show", SHOW, playback = server.playback)
        assertTrue(viewModel.showsArriving)
        val list = viewModel.arriving()
        assertEquals(EPISODE_TWO, list.entries.single().episodes.single().id)
        val sent = server.requestsTo("/library-tie-ins/arriving").last().url
        assertEquals("show", sent.queryParameter("mediaType"))
        assertEquals(SHOW.toString(), sent.queryParameter("mediaId"))
        val request = PlayerRequest("episode", EPISODE_TWO, whileDownloading = true)
        viewModel.playWhileDownloading(request)
        assertEquals(NavTarget.Play(request), withTimeout(5000) { viewModel.navigation.first() })
    }
}
