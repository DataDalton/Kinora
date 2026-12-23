package com.kinora.tv.ui

import com.kinora.tv.FakeServer
import com.kinora.tv.MainThreadRule
import com.kinora.tv.RecordedIds.EPISODE_ONE
import com.kinora.tv.RecordedIds.EPISODE_TWO
import com.kinora.tv.RecordedIds.MOVIE_NEW
import com.kinora.tv.RecordedIds.SHOW
import com.kinora.tv.await
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.BrowseSections
import com.kinora.tv.core.model.CatchupPlan
import com.kinora.tv.core.model.MediaInfo
import com.kinora.tv.core.model.ShowPreferences
import com.kinora.tv.core.model.WatchDetail
import com.kinora.tv.core.model.WatchDetailActions
import com.kinora.tv.fixture
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.WatchDates
import com.kinora.tv.ui.detail.DetailActions
import com.kinora.tv.ui.detail.DetailDialog
import com.kinora.tv.ui.detail.DetailViewModel
import com.kinora.tv.ui.detail.InfoPart
import com.kinora.tv.ui.detail.MenuAction
import com.kinora.tv.ui.detail.MenuTarget
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.util.Date

class DetailMenusTest {
    @get:Rule
    val main = MainThreadRule()
    private val server = FakeServer()
    private val queue = PlayQueue()
    private val everything = WatchDetailActions(canDelete = true, canDownload = true, canAnalyze = true, canEditCollections = true)

    @After
    fun close() = server.close()

    private fun detail(name: String) = KinoraJson.decodeFromString(WatchDetail.serializer(), fixture(name))

    /** The recorded answer as an account that may manage the library would see it. */
    private fun managing(name: String): String = fixture(name).replace(Regex(""""(can\w+)": false"""), """"$1": true""")

    private fun body(path: String, method: String): JsonObject =
        Json.parseToJsonElement(server.requestsTo(path).last { it.method == method }.body!!.utf8()).jsonObject

    private fun movieModel(): DetailViewModel {
        server.on("GET", "/watch/item/movie/$MOVIE_NEW") { managing("watch_item_movie") }
        val viewModel = DetailViewModel(server.api, queue, "movie", MOVIE_NEW)
        viewModel.uiState.await { it.detail is LoadState.Ready }
        return viewModel
    }

    private fun showModel(): DetailViewModel {
        server.on("GET", "/watch/item/show/$SHOW") { managing("watch_item_show") }
        val viewModel = DetailViewModel(server.api, queue, "show", SHOW)
        viewModel.uiState.await { it.detail is LoadState.Ready }
        return viewModel
    }

    @Test
    fun theTitleMenuFollowsTheWebOrderAndItsPermissions() {
        val movie = detail("watch_item_movie")
        assertEquals(listOf("tracks", "info"), DetailActions.titleEntries(movie).map { it.key })
        val managed = movie.copy(actions = everything)
        assertEquals(
            listOf("Add to collection", "Audio and subtitles", "Media info", "Find intro and credits", "Delete"),
            DetailActions.titleEntries(managed).map { it.label },
        )
        assertTrue(DetailActions.titleEntries(managed).last().danger)
        // An album's menu holds only the music entry, whatever the account may manage.
        val album = detail("watch_item_album").copy(actions = everything)
        assertEquals(listOf("Add to playlist"), DetailActions.titleEntries(album).map { it.label })
        assertEquals("Delete movie", DetailActions.deleteTitle(movie))
        assertEquals("Delete show", DetailActions.deleteTitle(detail("watch_item_show")))
    }

    @Test
    fun anEpisodeMenuOffersWatchedVersionsAndItsExtras() {
        val show = detail("watch_item_show").copy(actions = everything)
        val episodes = show.seasons.first().episodes
        val watched = episodes.first { it.id == EPISODE_ONE }
        assertEquals("Mark as unwatched", DetailActions.episodeEntries(show, watched).first().label)
        assertTrue("the first episode has nothing before it to mark", DetailActions.episodeEntries(show, watched).none { it.mark != null })
        val second = episodes.first { it.id == EPISODE_TWO }
        val entries = DetailActions.episodeEntries(show, second)
        assertEquals(
            listOf(
                MenuAction.Watched,
                MenuAction.MarkWatched,
                MenuAction.MarkUnwatched,
                MenuAction.PlayFromStart,
                MenuAction.MediaInfo,
                MenuAction.Version,
                MenuAction.Extra,
                MenuAction.Markers,
            ),
            entries.map { it.action },
        )
        assertEquals("Mark as watched", entries.first().label)
        assertEquals(second.extras.single(), entries.first { it.action == MenuAction.Extra }.extra)
        val missing = episodes.first { !it.playable }
        assertEquals(
            listOf(MenuAction.Watched, MenuAction.MarkWatched, MenuAction.MarkUnwatched),
            DetailActions.episodeEntries(show, missing).map { it.action },
        )
    }

    @Test
    fun manyEpisodesAreMarkedInOneRequest() {
        val viewModel = showModel()
        server.on("POST", "/playback/watched/series") { """{"episodes": 2}""" }
        val show = (viewModel.uiState.value.detail as LoadState.Ready).value
        val second = show.seasons.first().episodes.first { it.id == EPISODE_TWO }
        val season = show.seasons.first().seasonNumber

        fun mark(target: MenuTarget, label: String): JsonObject {
            val sent = server.requestsTo("/playback/watched/series").size
            viewModel.select(target, viewModel.menuEntries(target).first { it.label == label })
            viewModel.uiState.await { server.requestsTo("/playback/watched/series").size > sent && !it.busy }
            return body("/playback/watched/series", "POST")
        }

        val all = mark(MenuTarget.Title, "Mark all as watched")
        assertEquals("show", all["showType"]!!.jsonPrimitive.content)
        assertEquals("$SHOW", all["showId"]!!.jsonPrimitive.content)
        assertTrue(all["watched"]!!.jsonPrimitive.boolean)
        assertTrue("seasonNumber" !in all && "upToEpisodeId" !in all)
        assertEquals("$season", mark(MenuTarget.Season, "Mark season as unwatched")["seasonNumber"]!!.jsonPrimitive.content)
        val upTo = mark(MenuTarget.Episode(second), "Mark watched up to here")
        assertEquals("$EPISODE_TWO", upTo["upToEpisodeId"]!!.jsonPrimitive.content)
    }

    @Test
    fun aMarkThatWouldChangeNothingIsLeftOut() {
        val show = detail("watch_item_show")
        val season = show.seasons.first()
        val fresh = season.copy(episodes = season.episodes.map { it.copy(progress = null) })
        assertEquals(listOf(MenuAction.MarkWatched), DetailActions.seasonEntries(show, fresh).map { it.action })
        val upcoming = season.copy(episodes = season.episodes.map { it.copy(progress = null, playable = false, airDate = "2999-01-01") })
        assertTrue(DetailActions.seasonEntries(show, upcoming).isEmpty())
    }

    @Test
    fun theInfoLineAndEndsAtFollowTheWeb() {
        val movie = detail("watch_item_movie")
        assertEquals(
            listOf(
                InfoPart("1995"),
                InfoPart("PG", boxed = true),
                InfoPart("1h 41m"),
                InfoPart("8.1", star = true),
                InfoPart("720p", boxed = true),
                InfoPart("Stereo", boxed = true),
            ),
            DetailActions.infoParts(movie),
        )
        val now = 1_800_000_000_000L
        val left = (movie.duration!! - movie.progress!!.position) * 1000
        assertEquals("Ends at " + WatchDates.formatInstant(Date(now + left.toLong()), "h:mm a"), DetailActions.endsAt(movie, now))
        assertNull(DetailActions.endsAt(movie.copy(playable = false), now))
    }

    @Test
    fun catchupDaysAreSortedAndIncludeThePremiere() {
        val plan = KinoraJson.decodeFromString(CatchupPlan.serializer(), fixture("watch_catchup_show"))
        val today = WatchDates.day("2026-12-06")!!
        val days = DetailActions.planDays(plan, today)
        assertEquals(days.sorted(), days)
        assertTrue("2026-12-08" in days)
        assertTrue("2026-12-13" in days)
        assertEquals("Tuesday, December 8", DetailActions.planDate("2026-12-08"))
        assertTrue(DetailActions.showsPlanner(plan))
        assertEquals("2 episodes left, about 1 episode a day.", DetailActions.planSummary(plan))
    }

    @Test
    fun keywordsOpenBrowseForTheirSection() = runBlocking {
        val viewModel = movieModel()
        viewModel.openKeyword("heist")
        assertEquals(
            NavTarget.Browse(BrowseSections.MOVIES, keyword = "heist"),
            withTimeout(5000) { viewModel.navigation.first() },
        )
    }

    @Test
    fun markingAnEpisodeWatchedPostsItAndReloads() {
        val viewModel = showModel()
        server.on("POST", "/playback/watched") { "{}" }
        val episode = (viewModel.uiState.value.detail as LoadState.Ready).value.seasons.first().episodes.first { it.id == EPISODE_TWO }
        val loads = server.requestsTo("/watch/item/show/$SHOW").size
        viewModel.toggleEpisodeWatched(episode)
        viewModel.uiState.await { server.requestsTo("/watch/item/show/$SHOW").size > loads && it.markingEpisode == null }
        val sent = body("/playback/watched", "POST")
        assertEquals("$EPISODE_TWO", sent["mediaId"]!!.jsonPrimitive.content)
        assertTrue(sent["watched"]!!.jsonPrimitive.boolean)
    }

    @Test
    fun deletingAsksFirstThenRemovesTheFilesAndGoesHome() = runBlocking {
        val viewModel = movieModel()
        server.on("DELETE", "/movies/$MOVIE_NEW/delete") { "{}" }
        val delete = viewModel.menuEntries(MenuTarget.Title).first { it.action == MenuAction.Delete }
        viewModel.select(MenuTarget.Title, delete)
        assertEquals(DetailDialog.Delete(), viewModel.uiState.value.dialog)
        assertTrue(server.requestsTo("/movies/$MOVIE_NEW/delete").isEmpty())
        viewModel.setDeleteFiles(true)
        viewModel.confirmDelete()
        assertEquals(NavTarget.Section(TopSection.Home), withTimeout(5000) { viewModel.navigation.first() })
        val url = server.requestsTo("/movies/$MOVIE_NEW/delete").single().url
        assertEquals("true", url.queryParameter("delete_files"))
        assertNull(viewModel.uiState.value.dialog)
    }

    @Test
    fun collectionsToggleAndANewOneHoldsTheTitle() {
        val viewModel = movieModel()
        server.on("GET", "/watch/collections") {
            """{"collections": [
                {"id": 5, "name": "Mine", "kind": "manual", "canEdit": true},
                {"id": 6, "name": "Smart", "kind": "smart", "canEdit": true},
                {"id": 9100006, "name": "Wtst Holidays", "kind": "manual", "canEdit": true}
            ]}"""
        }
        server.on("POST", "/watch/collections/5/items") { "{}" }
        server.on("DELETE", "/watch/collections/9100006/items/movie/$MOVIE_NEW") { "{}" }
        server.on("POST", "/watch/collections") { """{"id": 7, "name": "Fresh", "kind": "manual", "canEdit": true}""" }
        viewModel.select(MenuTarget.Title, viewModel.menuEntries(MenuTarget.Title).first { it.action == MenuAction.Collections })
        val opened = viewModel.uiState.await { (it.dialog as? DetailDialog.Collections)?.collections is LoadState.Ready }
        val dialog = opened.dialog as DetailDialog.Collections
        assertEquals(listOf(5L, 9100006L), (dialog.collections as LoadState.Ready).value.map { it.id })
        assertTrue(9100006L in dialog.inside)

        viewModel.toggleCollection(5)
        viewModel.uiState.await { (it.dialog as DetailDialog.Collections).let { open -> 5L in open.inside && open.busyId == null } }
        assertEquals("movie", body("/watch/collections/5/items", "POST")["mediaType"]!!.jsonPrimitive.content)

        viewModel.toggleCollection(9100006)
        viewModel.uiState.await { (it.dialog as DetailDialog.Collections).let { open -> 9100006L !in open.inside && open.busyId == null } }

        viewModel.createCollection("  Fresh ")
        val created = viewModel.uiState.await { (it.dialog as DetailDialog.Collections).let { open -> 7L in open.inside && !open.creating } }
        assertEquals(listOf(5L, 9100006L, 7L), ((created.dialog as DetailDialog.Collections).collections as LoadState.Ready).value.map { it.id })
        val sent = body("/watch/collections", "POST")
        assertEquals("Fresh", sent["name"]!!.jsonPrimitive.content)
        assertEquals("manual", sent["kind"]!!.jsonPrimitive.content)
    }

    @Test
    fun trackDefaultsSaveLanguageCodesAndNullForTheProfile() {
        val viewModel = movieModel()
        server.onFixture("GET", "/playback/show-preferences/movie/$MOVIE_NEW", "show_preferences_movie")
        server.onFixture("GET", "/watch/media-info/movie/$MOVIE_NEW", "watch_media_info_movie")
        server.onFixture("PUT", "/playback/show-preferences/movie/$MOVIE_NEW", "show_preferences_movie")
        viewModel.select(MenuTarget.Title, viewModel.menuEntries(MenuTarget.Title).first { it.action == MenuAction.Tracks })
        val loaded = viewModel.uiState.await { (it.dialog as? DetailDialog.Tracks)?.loading == false }.dialog as DetailDialog.Tracks
        assertEquals(DetailActions.PROFILE_CHOICE, loaded.audio)
        assertEquals(listOf("Profile default", "English"), DetailActions.audioOptions(loaded.file, loaded.audio).map { it.label })
        viewModel.pickAudio("English")
        viewModel.pickSubtitle(DetailActions.SUBTITLES_OFF)
        viewModel.saveTracks()
        viewModel.uiState.await { it.dialog == null }
        val sent = body("/playback/show-preferences/movie/$MOVIE_NEW", "PUT")
        assertEquals("en", sent["audioLanguage"]!!.jsonPrimitive.content)
        assertFalse(sent["subtitle"]!!.jsonObject["enabled"]!!.jsonPrimitive.boolean)
        val cleared = DetailActions.trackUpdate(loaded.file, DetailActions.PROFILE_CHOICE, DetailActions.PROFILE_CHOICE, null)
        assertEquals(JsonNull, cleared["audioLanguage"])
        assertEquals(JsonNull, cleared["subtitle"])
    }

    @Test
    fun mediaInfoOpensForTheTitleAndForAnEpisode() {
        val viewModel = showModel()
        server.onFixture("GET", "/watch/media-info/episode/$EPISODE_TWO", "watch_media_info_episode")
        val episode = (viewModel.uiState.value.detail as LoadState.Ready).value.seasons.first().episodes.first { it.id == EPISODE_TWO }
        val target = MenuTarget.Episode(episode)
        viewModel.select(target, viewModel.menuEntries(target).first { it.action == MenuAction.MediaInfo })
        val shown = viewModel.uiState.await { (it.dialog as? DetailDialog.Info)?.info is LoadState.Ready }.dialog as DetailDialog.Info
        assertEquals("Wtst Show One, S1E2 Wtst Episode 2", shown.title)
        val expected = KinoraJson.decodeFromString(MediaInfo.serializer(), fixture("watch_media_info_episode"))
        assertEquals(expected, (shown.info as LoadState.Ready).value)
        viewModel.closeDialog()
        assertNull(viewModel.uiState.value.dialog)
    }

    @Test
    fun autoplayAndTheCatchupPlanSaveForTheShow() {
        server.onFixture("GET", "/watch/catchup/show/$SHOW", "watch_catchup_show")
        val viewModel = showModel()
        viewModel.uiState.await { it.catchup != null }
        server.onFixture("PUT", "/playback/show-preferences/show/$SHOW", "show_preferences_show")
        viewModel.setAutoplay(false)
        val saved = viewModel.uiState.await { it.preferences?.autoplayNext == false && !it.preferencesBusy }
        assertEquals(listOf("Audio English", "Subtitles English"), DetailActions.rememberedTracks(saved.preferences as ShowPreferences))
        assertFalse(body("/playback/show-preferences/show/$SHOW", "PUT")["autoplayNext"]!!.jsonPrimitive.boolean)
        viewModel.setAutoplay(null)
        val path = "/playback/show-preferences/show/$SHOW"
        viewModel.uiState.await { !it.preferencesBusy && server.requestsTo(path).count { request -> request.method == "PUT" } == 2 }
        assertEquals(JsonNull, body("/playback/show-preferences/show/$SHOW", "PUT")["autoplayNext"])

        server.on("PUT", "/watch/catchup/show/$SHOW") { fixture("watch_catchup_show").replace(""""planned": false""", """"planned": true""") }
        viewModel.pickCatchupDay("2026-12-20")
        viewModel.saveCatchup()
        viewModel.uiState.await { it.catchup?.planned == true && !it.catchupBusy }
        assertEquals("2026-12-20", body("/watch/catchup/show/$SHOW", "PUT")["targetDate"]!!.jsonPrimitive.content)
        assertNull(viewModel.uiState.value.catchupDay)
    }
}
