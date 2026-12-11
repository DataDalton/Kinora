package com.kinora.tv.screenshots

import android.app.Application
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasScrollToIndexAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.performScrollToNode
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.requestFocus
import coil3.SingletonImageLoader
import com.github.takahirom.roborazzi.ExperimentalRoborazziApi
import com.github.takahirom.roborazzi.captureScreenRoboImage
import com.kinora.tv.FakeServer
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.PlaybackVersions
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.core.playback.PlaybackApi
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.components.LibraryAccess
import com.kinora.tv.ui.components.LocalLibraryAccess
import com.kinora.tv.ui.components.LocalWatchChrome
import com.kinora.tv.ui.components.WatchChrome
import com.kinora.tv.ui.detail.DetailDialog
import com.kinora.tv.ui.detail.DetailScreen
import com.kinora.tv.ui.detail.DetailViewModel
import com.kinora.tv.ui.detail.MenuAction
import com.kinora.tv.ui.detail.MenuTarget
import com.kinora.tv.ui.detail.VersionSource
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.KinoraTheme
import org.junit.After
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import org.robolectric.shadows.ShadowLooper

private const val MANAGING = ""","actions":{"canDelete":true,"canDownload":true,"canAnalyze":true,"canEditCollections":true}"""

// The two files of Sintel as GET /watch/media-info lists them, the main one first.
private const val SINTEL_MEDIA_INFO = """{"mediaType":"movie","id":7,"files":[
    {"fileId":71,"fileName":"Sintel (2010) - 2160p.mkv","path":"/media/movies/Sintel (2010)/Sintel (2010) - 2160p.mkv",
     "container":"MKV","size":44882903040,"duration":888.0,"bitrate":404000000,"badges":["4K","Dolby Vision","Atmos"],
     "video":{"codec":"HEVC","profile":"Main 10","width":3840,"height":2160,"resolution":"4K","hdr":"Dolby Vision",
       "dolbyVisionProfile":8,"bitDepth":10,"frameRate":24.0,"bitrate":380000000},
     "audioTracks":[{"index":1,"language":"eng","title":"TrueHD Atmos","codec":"TRUEHD","profile":null,"channels":8,
       "channelLayout":"7.1","bitrate":5200000,"default":true},
       {"index":2,"language":"eng","title":"Commentary","codec":"AAC","profile":"LC","channels":2,"channelLayout":"Stereo",
       "bitrate":160000,"default":false}],
     "subtitleTracks":[{"index":3,"language":"eng","title":null,"codec":"SUBRIP","forced":false,"hearingImpaired":false,
       "default":true,"external":false},
       {"index":4,"language":"spa","title":null,"codec":"SUBRIP","forced":false,"hearingImpaired":false,"default":false,
       "external":true}]},
    {"fileId":72,"fileName":"Sintel (2010) - 1080p.mp4","path":"/media/movies/Sintel (2010)/Sintel (2010) - 1080p.mp4",
     "container":"MP4","size":2254857830,"duration":888.0,"bitrate":20300000,"badges":["1080p","Stereo"],
     "video":{"codec":"H264","profile":"High","width":1920,"height":1080,"resolution":"1080p","hdr":null,
       "dolbyVisionProfile":null,"bitDepth":8,"frameRate":24.0,"bitrate":20000000},
     "audioTracks":[{"index":1,"language":"eng","title":null,"codec":"AAC","profile":"LC","channels":2,"channelLayout":"Stereo",
       "bitrate":192000,"default":true}],
     "subtitleTracks":[]}]}"""

/**
 * The detail page's More menus and the dialogs they open, and a series with specials, season
 * extras and an episode with versions and extras, drawn the same way as TvScreenshotTest.
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(application = Application::class, sdk = [36], qualifiers = "w960dp-h540dp-land-television-xxxhdpi")
class DetailScreenshotTest {
    @get:Rule
    val compose = createComposeRule()
    private val server = FakeServer()
    private val playQueue = PlayQueue()
    private val profile = ViewerProfile(id = 1, name = "Alex", avatar = "rocket", color = "#3b82f6")

    @Before
    fun artwork() {
        SingletonImageLoader.setUnsafe { context ->
            coil3.ImageLoader.Builder(context).components { add(artworkInterceptor) }.build()
        }
    }

    @After
    fun close() = server.close()

    private fun show(content: @Composable () -> Unit) {
        compose.setContent {
            KinoraTheme {
                CompositionLocalProvider(
                    LocalLibraryAccess provides LibraryAccess(movies = true, shows = true, music = true),
                    LocalWatchChrome provides WatchChrome(profile),
                ) {
                    Box(Modifier.fillMaxSize().background(KinoraColors.Background)) { content() }
                }
            }
        }
    }

    /** Saves the whole screen, so menus and dialogs drawn in popups are part of the picture. */
    @OptIn(ExperimentalRoborazziApi::class)
    private fun saveScreen(name: String) {
        compose.waitForIdle()
        compose.mainClock.advanceTimeBy(FOCUS_SETTLE_MILLIS)
        compose.waitForIdle()
        captureScreenRoboImage("build/outputs/roborazzi/$name.png")
    }

    private val sintelVersions = object : VersionSource {
        override suspend fun versions(mediaType: String, mediaId: Long): PlaybackVersions = KinoraJson.decodeFromString(
            PlaybackVersions.serializer(),
            """{"mediaType":"movie","mediaId":7,"versions":[$SINTEL_VERSIONS],"defaultFileId":71,"rememberedFileId":72}""",
        )

        override suspend fun choose(mediaType: String, mediaId: Long, fileId: Long?) = Unit
    }

    /** Sintel as an account that may manage the library sees it. */
    private fun sintel(): DetailViewModel {
        server.on("GET", "/watch/item/movie/7") { sintelItem(MANAGING) }
        server.on("GET", "/watch/similar/movie/7") { """{"items":[${filmCards(films.filter { it.title != "Sintel" })}]}""" }
        server.on("GET", "/watch/later/state") { """{"listed":false}""" }
        server.on("GET", "/watch/media-info/movie/7") { SINTEL_MEDIA_INFO }
        val viewModel = DetailViewModel(server.api, playQueue, "movie", 7, sintelVersions)
        show { DetailScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.detail is LoadState.Ready }
        compose.waitForState { viewModel.uiState.value.version?.fileId != null }
        return viewModel
    }

    /** Scrolls the page until a node matching the target is composed, then focuses it so the page brings it into view. */
    private fun focus(target: SemanticsMatcher) {
        val page = SemanticsMatcher.keyIsDefined(SemanticsProperties.VerticalScrollAxisRange) and hasScrollToIndexAction()
        compose.onAllNodes(page)[0].performScrollToNode(target)
        compose.onNode(target).requestFocus()
        compose.waitForIdle()
    }

    private fun click(label: String) {
        val button = hasContentDescription(label) and hasClickAction()
        focus(button)
        compose.onNode(button).performSemanticsAction(SemanticsActions.OnClick)
        compose.waitForIdle()
    }

    /**
     * Waits for the view model to take in a server answer. While a loading indicator spins the
     * compose clock keeps drawing frames without running the main looper, so each check runs it
     * first and the view model's coroutine can resume with the answer.
     */
    private fun waitForAnswer(condition: () -> Boolean) = compose.waitForState {
        ShadowLooper.idleMainLooper()
        condition()
    }

    private fun openEntry(viewModel: DetailViewModel, target: MenuTarget, action: MenuAction) {
        compose.runOnUiThread { viewModel.select(target, viewModel.menuEntries(target).first { it.action == action }) }
        compose.waitForIdle()
    }

    @Test
    fun titleMenu() {
        sintel()
        click("More for Sintel")
        saveScreen("tv-detail-menu")
    }

    @Test
    fun mediaInfo() {
        val viewModel = sintel()
        openEntry(viewModel, MenuTarget.Title, MenuAction.MediaInfo)
        waitForAnswer { (viewModel.uiState.value.dialog as? DetailDialog.Info)?.info is LoadState.Ready }
        saveScreen("tv-detail-media-info")
    }

    @Test
    fun tracks() {
        val viewModel = sintel()
        server.on("GET", "/playback/show-preferences/movie/7") {
            """{"showType":"movie","showId":7,"autoplayNext":null,"profileAutoplayNext":true,"effectiveAutoplayNext":true,
               "audioLanguage":"eng","subtitle":{"enabled":true,"language":"spa","forced":false,"hearingImpaired":false}}"""
        }
        openEntry(viewModel, MenuTarget.Title, MenuAction.Tracks)
        waitForAnswer { (viewModel.uiState.value.dialog as? DetailDialog.Tracks)?.loading == false }
        saveScreen("tv-detail-tracks")
    }

    @Test
    fun addToCollection() {
        val viewModel = sintel()
        server.on("GET", "/watch/collections") {
            val names = listOf("Blender open films", "Short and sweet", "Family night", "Dragons")
            val items = names.mapIndexed { index, name ->
                """{"id":${index + 1},"name":"$name","kind":"manual","itemCount":${4 + index},"canEdit":true,"isSystem":false}"""
            }
            """{"collections":[${items.joinToString(",")},{"id":9,"name":"Recently added","kind":"smart","canEdit":true}]}"""
        }
        openEntry(viewModel, MenuTarget.Title, MenuAction.Collections)
        waitForAnswer { (viewModel.uiState.value.dialog as? DetailDialog.Collections)?.collections is LoadState.Ready }
        saveScreen("tv-detail-collections")
    }

    @Test
    fun deleteConfirm() {
        val viewModel = sintel()
        openEntry(viewModel, MenuTarget.Title, MenuAction.Delete)
        saveScreen("tv-detail-delete")
    }

    /** Pioneer One with a season of specials after the first, season extras and a second episode with two files and an extra. */
    private fun pioneer(playback: PlaybackApi? = null): DetailViewModel {
        server.on("GET", "/watch/item/show/70") {
            val episodes = pioneerEpisodes.mapIndexed { index, name ->
                val number = index + 1
                val progress = when (number) {
                    1 -> """{"position":2100,"duration":2100,"watched":true}"""
                    2 -> """{"position":630,"duration":2100,"watched":false}"""
                    else -> "null"
                }
                val versions = if (number == 2) "[$SINTEL_VERSIONS]" else "[]"
                val extras = if (number == 2) {
                    """[{"id":51,"kind":"deletedScene","title":"The longer debrief","seasonNumber":1,"episodeId":702,
                        "durationSeconds":140.0}]"""
                } else {
                    "[]"
                }
                """{"id":${700 + number},"mediaType":"episode","seasonNumber":1,"episodeNumber":$number,"title":"$name",
                   "overview":"${if (number == 2) "The crew questions the cosmonaut about where he came from." else ""}",
                   "stillPath":"${if (number == 2) PIONEER_EPISODE_TWO else PIONEER_BACKDROP}","frameUrl":null,
                   "runtime":35,"airDate":"2010-06-${10 + number}","progress":$progress,"playable":true,
                   "versions":$versions,"extras":$extras}"""
            }
            val special = """{"id":790,"mediaType":"episode","seasonNumber":0,"episodeNumber":1,"title":"Making Pioneer One",
                "overview":null,"stillPath":"$PIONEER_BACKDROP","frameUrl":null,"runtime":22,"airDate":"2010-12-01",
                "progress":null,"playable":true}"""
            // The server lists season extras in their season and again after the title's own extras.
            val seasonExtras = """{"id":61,"kind":"featurette","title":"Season 1 recap","seasonNumber":1,"durationSeconds":300.0},
                {"id":62,"kind":"featurette","title":"Building the capsule","seasonNumber":1,"group":"Behind the scenes",
                 "durationSeconds":410.0},
                {"id":63,"kind":"featurette","title":"Shooting on a budget","seasonNumber":1,"group":"Behind the scenes",
                 "durationSeconds":380.0}"""
            """{"mediaType":"show","id":70,"title":"Pioneer One",
               "overview":"A Cold War relic returns amid fears of terrorism but turns out to be a forgotten Soviet space mission.",
               "tagline":"The first man to come home.",
               "year":2010,"backdropPath":"$PIONEER_BACKDROP","posterPath":"$PIONEER_POSTER","logoPath":null,"runtime":35,
               "genres":["Drama","Science Fiction"],"keywords":["cosmonaut","cold war","space","conspiracy","mars","border",
                 "soviet union","government","independent film","crowdfunding"],
               "certification":"TV-14","rating":6.9,"trailerKey":null,"badges":["1080p","Stereo"],
               "topCast":[{"id":4,"name":"James Rich","character":"Tom Taylor","profilePath":"/oF7kZnQ0HgqXVCPFmU1t03quHr2.jpg"},
                 {"id":5,"name":"Jack Haley","character":"Dr. Zachary Walzer","profilePath":"/mnH1MyyWZOogI5X6JHMnoEAkxyq.jpg"}],
               "directors":[{"id":9,"name":"Bracey Smith","character":null,"profilePath":null}],
               "writers":[{"id":10,"name":"Josh Bernhard","character":null,"profilePath":null}],"studios":["VODO"],
               "seasons":[{"seasonNumber":1,"title":"Season 1","episodes":[${episodes.joinToString(",")}],"extras":[$seasonExtras]},
                 {"seasonNumber":0,"title":"Specials","episodes":[$special]}],
               "tracks":[],"artist":null,"progress":null,
               "next":{"mediaType":"episode","id":702,"title":"S1E2 The Man From Mars","resumePosition":630.0},
               "collections":[],"playable":true,"inLibrary":true,"trailerExtraId":60,
               "extras":[{"id":60,"kind":"trailer","title":"Pioneer One trailer","seasonNumber":null,"durationSeconds":95.0},
                 $seasonExtras]$MANAGING}"""
        }
        server.on("GET", "/watch/later/state") { """{"listed":true}""" }
        server.on("GET", "/watch/catchup/show/70") {
            """{"seriesType":"show","seriesId":70,"title":"Pioneer One","premiere":{"date":"2027-01-15","season":2,"episode":1},
               "targetDate":"2027-01-15","daysLeft":41,"episodesLeft":4,"episodesAired":5,"missingFiles":0,"perDay":1,
               "dueToday":1,"watchedToday":0,
               "nextEpisodes":[{"mediaType":"episode","id":702,"code":"S1E2","title":"The Man From Mars"}],
               "done":false,"planned":true}"""
        }
        server.on("GET", "/playback/show-preferences/show/70") {
            """{"showType":"show","showId":70,"autoplayNext":false,"profileAutoplayNext":true,"effectiveAutoplayNext":false,
               "audioLanguage":"eng","subtitle":{"enabled":true,"language":"eng","forced":false,"hearingImpaired":true}}"""
        }
        val viewModel = DetailViewModel(server.api, playQueue, "show", 70, playback = playback)
        show { DetailScreen(viewModel) {} }
        waitForAnswer {
            val state = viewModel.uiState.value
            state.detail is LoadState.Ready && state.catchup != null && state.preferences != null
        }
        return viewModel
    }

    @Test
    fun showArriving() {
        // Two episodes still downloading, which the hero offers to play while they download.
        server.on("GET", "/library-tie-ins/arriving") {
            """{"entries":[{"hash":"h","mediaType":"show","mediaId":70,"title":"Pioneer One","progress":0.38,"state":"downloading",
               "secondsLeft":1260.0,"episodes":[{"id":705,"mediaType":"episode","season":1,"episode":5,"title":"${pioneerEpisodes[4]}"},
               {"id":706,"mediaType":"episode","season":1,"episode":6,"title":"${pioneerEpisodes[5]}"}]}],"playWhileDownloading":true}"""
        }
        pioneer(server.playback)
        waitForAnswer { compose.onAllNodes(hasText("Play episode 5 while downloading", substring = true)).fetchSemanticsNodes().isNotEmpty() }
        saveScreen("tv-show-arriving")
    }

    @Test
    fun showWithPlanner() {
        pioneer()
        saveScreen("tv-show-planner")
    }

    @Test
    fun showSeasonExtras() {
        pioneer()
        focus(hasContentDescription("Shooting on a budget") and hasClickAction())
        saveScreen("tv-show-season-extras")
    }

    @Test
    fun showSpecialsLast() {
        val viewModel = pioneer()
        compose.runOnUiThread { viewModel.selectSeason(1) }
        focus(hasContentDescription("Making Pioneer One") and hasClickAction())
        saveScreen("tv-show-specials")
    }

    @Test
    fun episodeMenu() {
        pioneer()
        click("More for episode 2, The Man From Mars")
        saveScreen("tv-detail-episode-menu")
    }

    /** Low Water by The Tides, liked and rated four stars by the profile. */
    private fun lowWater(): DetailViewModel {
        server.on("GET", "/watch/item/album/80") {
            val songs = listOf("Undertow", "Low Water", "Harbour Lights", "Salt Lines", "Slack Tide", "Drift")
            val tracks = songs.mapIndexed { index, title ->
                """{"id":${801 + index},"title":"$title","trackNumber":${index + 1},"discNumber":1,"duration":${200 + index * 17},
                   "artist":"The Tides","explicit":false,"playable":true}"""
            }
            """{"mediaType":"album","id":80,"title":"Low Water","overview":null,"year":2014,"backdropPath":null,
               "posterPath":"$ART_BASE/album/1","logoPath":null,"runtime":24,"genres":["Rock","Folk"],"keywords":[],
               "certification":null,"rating":null,"trailerKey":null,"topCast":[],"directors":[],"writers":[],"studios":[],
               "seasons":[],"tracks":[${tracks.joinToString(",")}],"artist":"The Tides","progress":null,"next":null,
               "collections":[],"playable":true,"inLibrary":true,"tagline":null,"badges":["FLAC"],"extras":[]}"""
        }
        server.on("GET", "/music/listening") {
            """{"tracks":{},"albums":{"80":{"liked":true,"rating":4,"playCount":12,"lastPlayedAt":null}}}"""
        }
        server.on("GET", "/music/albums/80/soundtrack-for") { """{"titles":[]}""" }
        server.on("GET", "/watch/later/state") { """{"listed":false}""" }
        val viewModel = DetailViewModel(server.api, playQueue, "album", 80)
        show { DetailScreen(viewModel) {} }
        waitForAnswer { viewModel.uiState.value.detail is LoadState.Ready && viewModel.uiState.value.listening != null }
        return viewModel
    }

    @Test
    fun albumMenu() {
        lowWater()
        // The hero and the listening panel each hold a More button with the web's label, and the hero's comes first.
        val hero = compose.onAllNodes(hasContentDescription("More for Low Water") and hasClickAction())[0]
        hero.requestFocus()
        hero.performSemanticsAction(SemanticsActions.OnClick)
        saveScreen("tv-album-menu")
    }

    @Test
    fun albumListening() {
        lowWater()
        focus(hasContentDescription("4 stars") and hasClickAction())
        saveScreen("tv-album-listening")
    }

    @Test
    fun albumPlaylists() {
        val viewModel = lowWater()
        server.on("GET", "/music/playlists") {
            val names = listOf("Morning commute", "Long drives", "Rainy days")
            val own = names.mapIndexed { index, name ->
                """{"id":${index + 1},"name":"$name","kind":"manual","trackCount":${9 + index * 7},"canEdit":true}"""
            }
            """{"own":[${own.joinToString(",")},{"id":9,"name":"Most played","kind":"smart","trackCount":50,"canEdit":true}],
               "shared":[{"id":10,"name":"Office radio","kind":"manual","trackCount":31,"canEdit":false}]}"""
        }
        openEntry(viewModel, MenuTarget.Listening, MenuAction.Playlist)
        waitForAnswer { (viewModel.uiState.value.dialog as? DetailDialog.Playlists)?.playlists is LoadState.Ready }
        saveScreen("tv-album-playlists")
    }
}
