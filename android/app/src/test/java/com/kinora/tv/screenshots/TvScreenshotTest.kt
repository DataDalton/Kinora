package com.kinora.tv.screenshots

import android.app.Application
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Shader
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isFocused
import androidx.compose.ui.test.junit4.ComposeContentTestRule
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performKeyInput
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.pressKey
import coil3.SingletonImageLoader
import coil3.asImage
import coil3.decode.DataSource
import coil3.intercept.Interceptor
import coil3.request.SuccessResult
import com.github.takahirom.roborazzi.ExperimentalRoborazziApi
import com.github.takahirom.roborazzi.captureRoboImage
import com.github.takahirom.roborazzi.captureScreenRoboImage
import com.kinora.tv.FakeServer
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.Bookmark
import com.kinora.tv.core.model.BrowseFilters
import com.kinora.tv.core.model.BrowseSections
import com.kinora.tv.core.model.BrowseSettings
import com.kinora.tv.core.model.PlaybackAudioTrack
import com.kinora.tv.core.model.PlaybackChapter
import com.kinora.tv.core.model.PlaybackMediaInfo
import com.kinora.tv.core.model.PlaybackNextItem
import com.kinora.tv.core.model.PlaybackSession
import com.kinora.tv.core.model.PlaybackSubtitleTrack
import com.kinora.tv.core.model.PlaybackVersions
import com.kinora.tv.core.model.PlaybackVideoInfo
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.core.playback.PlaybackApi
import com.kinora.tv.core.playback.SleepTimer
import com.kinora.tv.player.ControlsBar
import com.kinora.tv.player.MenuPage
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.player.PlaybackTime
import com.kinora.tv.player.PlayerMenuActions
import com.kinora.tv.player.PlayerMenuPanel
import com.kinora.tv.player.PlayerUiState
import com.kinora.tv.player.PlayerViewModel
import com.kinora.tv.player.menuItems
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.browse.ArtistAlbumsScreen
import com.kinora.tv.ui.browse.ArtistsViewModel
import com.kinora.tv.ui.browse.BrowseSettingsStore
import com.kinora.tv.ui.browse.BrowseViewModel
import com.kinora.tv.ui.browse.LibraryScreen
import com.kinora.tv.ui.browse.MusicScreen
import com.kinora.tv.ui.browse.Noun
import com.kinora.tv.ui.browse.PlaylistScreen
import com.kinora.tv.ui.browse.PlaylistViewModel
import com.kinora.tv.ui.browse.PlaylistsViewModel
import com.kinora.tv.ui.collections.CollectionsScreen
import com.kinora.tv.ui.collections.CollectionsViewModel
import com.kinora.tv.ui.components.LibraryAccess
import com.kinora.tv.ui.components.LocalLibraryAccess
import com.kinora.tv.ui.components.LocalWatchChrome
import com.kinora.tv.ui.components.RemoteImage
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.WatchChrome
import com.kinora.tv.ui.detail.DetailScreen
import com.kinora.tv.ui.detail.DetailViewModel
import com.kinora.tv.ui.detail.VersionSource
import com.kinora.tv.ui.discovery.BookmarksScreen
import com.kinora.tv.ui.discovery.BookmarksViewModel
import com.kinora.tv.ui.discovery.ClipsScreen
import com.kinora.tv.ui.discovery.ClipsViewModel
import com.kinora.tv.ui.discovery.LaterScreen
import com.kinora.tv.ui.discovery.LaterViewModel
import com.kinora.tv.ui.discovery.PickerScreen
import com.kinora.tv.ui.discovery.PickerViewModel
import com.kinora.tv.ui.discovery.QuotesScreen
import com.kinora.tv.ui.discovery.QuotesViewModel
import com.kinora.tv.ui.discovery.RecentQuoteStore
import com.kinora.tv.ui.discovery.ReviewScreen
import com.kinora.tv.ui.discovery.ReviewViewModel
import com.kinora.tv.ui.home.HomeScreen
import com.kinora.tv.ui.home.HomeViewModel
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.person.PersonScreen
import com.kinora.tv.ui.person.PersonViewModel
import com.kinora.tv.ui.profiles.ManageProfilesScreen
import com.kinora.tv.ui.profiles.ManageProfilesViewModel
import com.kinora.tv.ui.search.SearchScreen
import com.kinora.tv.ui.search.SearchViewModel
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.KinoraTheme
import kotlin.math.absoluteValue
import okhttp3.OkHttpClient
import okhttp3.Request
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import org.robolectric.shadows.ShadowLooper
import java.io.IOException

/** Keeps browse settings in memory, by profile and page. */
internal class ShotSettings(private val saved: Map<String, BrowseSettings> = emptyMap()) : BrowseSettingsStore {
    override suspend fun read(profileId: Long?, page: String, defaults: BrowseSettings) = saved[page] ?: defaults

    override suspend fun write(profileId: Long?, page: String, settings: BrowseSettings) = Unit
}

/**
 * Recording runs draw TMDB posters, fetched over the network, so the saved images show real
 * artwork. Every other image, and every image in plain test runs, is a two color gradient picked
 * from its address, so the tests never need the network.
 */
internal val artworkInterceptor = Interceptor { chain ->
    val url = chain.request.data.toString()
    val poster = if (recording && url.startsWith(TMDB_IMAGES)) downloadImage(url) else null
    if (poster != null) return@Interceptor SuccessResult(image = poster.asImage(), request = chain.request, dataSource = DataSource.NETWORK)
    // Neighbouring addresses differ by one character, so the hash is spread before it picks a hue.
    val hue = ((url.hashCode() * HUE_SPREAD).absoluteValue % 360).toFloat()
    val bitmap = Bitmap.createBitmap(ART_WIDTH, ART_HEIGHT, Bitmap.Config.ARGB_8888)
    val paint = Paint().apply {
        shader = LinearGradient(
            0f,
            0f,
            ART_WIDTH.toFloat(),
            ART_HEIGHT.toFloat(),
            android.graphics.Color.HSVToColor(floatArrayOf(hue, 0.65f, 0.75f)),
            android.graphics.Color.HSVToColor(floatArrayOf((hue + 60f) % 360f, 0.8f, 0.25f)),
            Shader.TileMode.CLAMP,
        )
    }
    Canvas(bitmap).drawRect(0f, 0f, ART_WIDTH.toFloat(), ART_HEIGHT.toFloat(), paint)
    SuccessResult(image = bitmap.asImage(), request = chain.request, dataSource = DataSource.MEMORY)
}

internal val recording = System.getProperty("roborazzi.test.record") == "true"
internal val imageClient by lazy { OkHttpClient() }

internal fun downloadImage(url: String): Bitmap? = try {
    imageClient.newCall(Request.Builder().url(url).build()).execute().use { response ->
        if (response.isSuccessful) response.body.byteStream().use(BitmapFactory::decodeStream) else null
    }
} catch (_: IOException) {
    null
}

internal const val TMDB_IMAGES = "https://image.tmdb.org/"
internal const val HUE_SPREAD = 47
internal const val ART_WIDTH = 200
internal const val ART_HEIGHT = 300
internal const val ART_BASE = "https://art.test"
internal const val WAIT_MILLIS = 15_000L

/**
 * Waits for the condition, running the main looper before each check. A loading spinner keeps
 * the test clock busy, and without this the view model work posted to the main thread does not
 * run until the wait times out.
 */
internal fun ComposeContentTestRule.waitForState(condition: () -> Boolean) = waitUntil(WAIT_MILLIS) {
    ShadowLooper.idleMainLooper()
    condition()
}

// Presses from the first hero button to the first extra of the Sintel page, one for the version
// dropdown on the second button line, one for the cast, one for each Crew row with a person in it,
// one for More Like This and one for the extras.
internal const val EXTRAS_DOWN_PRESSES = 6

internal const val SINTEL_VERSIONS =
    """{"fileId":71,"label":"4K Dolby Vision · TrueHD 7.1 Atmos · 41.8 GB","resolution":"4K","hdr":"Dolby Vision",
       "audio":"TrueHD 7.1 Atmos","edition":null,"sizeBytes":44882903040,"recorded":true},
      {"fileId":72,"label":"1080p · AAC Stereo · 2.1 GB","resolution":"1080p","hdr":null,"audio":"AAC Stereo",
       "edition":null,"sizeBytes":2254857830,"recorded":false}"""
internal const val FOCUS_SETTLE_MILLIS = 600L

/** A film of the library pages. posterPath and backdropPath are the film's TMDB artwork. */
internal data class Film(
    val title: String,
    val year: Int,
    val posterPath: String,
    val backdropPath: String,
    val runtime: Int,
    val genres: List<String>,
    val overview: String,
)

// Blender Foundation open films, licensed CC-BY, the same films the README's web gallery shows.
internal val films = listOf(
    Film(
        "Sprite Fright", 2024, "/AjWJQOogG4Irpff6K49tzrUTb1s.jpg", "/aCMT1okuiKFnyKHdCOez66rJKyT.jpg", 11,
        listOf("Animation", "Horror", "Comedy"),
        "A group of rowdy teenagers trek into an isolated forest and discover peaceful mushroom creatures.",
    ),
    Film(
        "Charge", 2022, "/nei66j5yYOsXzX71BUSnzv9kFlZ.jpg", "/6ffNzFFj63zrxFUBM9rvvfJ4Qoz.jpg", 4, listOf("Animation", "Action"),
        "An old man breaks into a heavily guarded energy facility.",
    ),
    Film(
        "Spring", 2019, "/g5dSJtpoXYCSVx70srSAc3wqNFc.jpg", "/lL04DVOu1b64Xoj1EuWHZdtcfaZ.jpg", 8,
        listOf("Fantasy", "Animation", "Adventure"),
        "A shepherd girl and her dog face ancient spirits in order to continue the cycle of life.",
    ),
    Film(
        "Agent 327: Operation Barbershop", 2017, "/tSIMZK9XZSIb1dL3iQeTESEZvHw.jpg", "/aupI9kV5CawUp02XWnI2l7Ym9SH.jpg", 4,
        listOf("Action", "Animation", "Comedy"),
        "Agent 327 follows a clue to a shady barbershop in Amsterdam, tailed by the mercenary Boris Kloris.",
    ),
    Film(
        "Cosmos Laundromat", 2015, "/5ZXi0oitpEgAdoJglFTc5SZF9nt.jpg", "/f2wABsgj2lIR2dkDEfBZX8p4Iyk.jpg", 12,
        listOf("Animation", "Fantasy"),
        "On a desolate island a sheep named Franck meets a quirky salesman who offers him many lifetimes.",
    ),
    Film(
        "Tears of Steel", 2012, "/8qy3jRmaHR7f8VZh3iXCqCWfFsH.jpg", "/fOy6SL5Zs2PFcNXwqEPIDPrLB1q.jpg", 12,
        listOf("Science Fiction", "Animation"),
        "Warriors and scientists gather in Amsterdam to stage a crucial event from the past and save the world from robots.",
    ),
    Film(
        "Sintel", 2010, "/l98Zns4oQe1BSvbF4hJ8oL6VSf0.jpg", "/msqeiEyIRpPAtrCeRGFNZQ9tkJL.jpg", 14,
        listOf("Animation", "Fantasy", "Adventure"),
        "A wandering warrior finds an unlikely friend in a young dragon, and sets out to reclaim him when he is snatched away.",
    ),
    Film(
        "Big Buck Bunny", 2008, "/i9jJzvoXET4D9pOkoEwncSdNNER.jpg", "/xtdybjRRZ15mCrPOvEld305myys.jpg", 8,
        listOf("Animation", "Comedy", "Family"),
        "A day in the life of Big Buck Bunny, who meets three bullying rodents.",
    ),
    Film(
        "Elephants Dream", 2006, "/9zROtU9TkpZQrOuEaMAp68FOWLK.jpg", "/9bJDwuhza19HQcYA99FeslLYmUm.jpg", 11,
        listOf("Animation", "Science Fiction"),
        "Two strange characters explore a capricious and seemingly infinite machine.",
    ),
)

internal fun film(title: String) = films.first { it.title == title }

/** The Sintel detail page, with extra fields such as actions spliced in before the closing brace. */
internal fun sintelItem(extraFields: String = ""): String {
    val sintel = film("Sintel")
    return """{"mediaType":"movie","id":7,"title":"Sintel","overview":"${sintel.overview}","year":2010,
               "backdropPath":"${sintel.backdropPath}","posterPath":"${sintel.posterPath}","logoPath":null,"runtime":14,
               "genres":["Animation","Fantasy","Adventure"],"keywords":["dragon"],"certification":"PG","rating":7.3,"trailerKey":null,
               "tagline":"Looking for a friend she lost.","badges":["4K","Dolby Vision","Atmos"],"duration":888.0,
               "topCast":[{"id":1,"name":"Halina Reijn","character":"Sintel (voice)","profilePath":"/su9FMcM5wKfZiSNs35OLlot4hLd.jpg"},
                 {"id":2,"name":"Thom Hoffman","character":"Shaman (voice)","profilePath":"/9idfzAANRjFDPnPHsRVVBb2LbNR.jpg"}],
               "writers":[{"id":8,"name":"Esther Wouda","character":null,"profilePath":null}],
               "directors":[{"id":3,"name":"Colin Levy","character":null,"profilePath":"/aGFVsKopffZafgZjeF7GLlUvxO7.jpg"}],
               "studios":["Blender Foundation"],"seasons":[],"tracks":[],"artist":null,
               "progress":{"position":312.0,"duration":888.0,"watched":false},"next":null,
               "collections":[{"id":1,"name":"Blender open films"}],"playable":true,"inLibrary":true,
               "versions":[$SINTEL_VERSIONS],"trailerExtraId":31,
               "extras":[{"id":31,"kind":"trailer","title":"Sintel trailer","seasonNumber":null,"durationSeconds":52.0},
                 {"id":32,"kind":"featurette","title":"Making of Sintel","seasonNumber":null,"durationSeconds":1475.0},
                 {"id":33,"kind":"featurette","title":"Dragon animation","seasonNumber":null,"durationSeconds":320.0},
                 {"id":34,"kind":"deletedScene","title":"The longer hunt","seasonNumber":null,"durationSeconds":95.0}]$extraFields}"""
}

// Pioneer One, an open drama series released under CC-BY-NC-SA.
internal const val PIONEER_POSTER = "/p53wbsukyhJ8TieisoeU1zZr9iA.jpg"
internal const val PIONEER_BACKDROP = "/aMUc1h3nXYZnou7P9HRdJgW2zw2.jpg"
// TMDB has no episode stills for the series. Its second backdrop is the title card of the second
// episode, and the other episodes show the series backdrop.
internal const val PIONEER_EPISODE_TWO = "/lHxXshZSRWsCniRcNWLUoQHO1aT.jpg"
internal val pioneerEpisodes = listOf(
    "Earthfall", "The Man From Mars", "Alone in the Night", "Triangular Diplomacy", "Sea Change", "War of the World",
)

/** A watch card JSON object. progress is the share watched, or null for none. */
internal fun filmCard(film: Film, id: Int, progress: Double? = null): String {
    val watched = progress?.let { """{"position":${it * film.runtime * 60},"duration":${film.runtime * 60},"watched":false}""" } ?: "null"
    return """{"mediaType":"movie","id":$id,"title":"${film.title}","year":${film.year},"posterPath":"${film.posterPath}",
       "backdropPath":"${film.backdropPath}","progress":$watched,"playable":true}"""
}

internal fun episodeCard(number: Int, progress: Double? = null): String {
    val watched = progress?.let { """{"position":${it * 2100},"duration":2100,"watched":false}""" } ?: "null"
    val name = pioneerEpisodes[number - 1]
    return """{"mediaType":"episode","id":${700 + number},"title":"$name","subtitle":"S1E$number $name",
       "year":2010,"posterPath":"$PIONEER_POSTER","backdropPath":"$PIONEER_BACKDROP","progress":$watched,"playable":true,
       "show":{"type":"show","id":70,"title":"Pioneer One"}}"""
}

internal const val PIONEER_CARD = """{"mediaType":"show","id":70,"title":"Pioneer One","year":2010,"posterPath":"$PIONEER_POSTER",
    "backdropPath":"$PIONEER_BACKDROP","playable":true}"""

internal fun row(id: String, title: String, kind: String, items: List<String>) =
    """{"id":"$id","title":"$title","kind":"$kind","items":[${items.joinToString(",")}],"more":false}"""

internal fun filmCards(list: List<Film>): String = list.mapIndexed { index, film -> filmCard(film, index + 1) }.joinToString(",")
internal val showTitles = listOf(
    "Station Days", "The Orchard", "Blue Meridian", "Small Hours", "Fault Lines", "Wild Acre",
    "Pioneer Valley", "Neon District", "The Keepers", "Starling", "Mountain Post", "Tidewater",
)
internal val albumTitles = listOf(
    "Low Water", "Open Air", "Summer Static", "Field Notes", "Paper Lanterns", "Heavy Weather",
    "Glasshouse", "Northern Lines", "Weekend Signals", "Slow Bloom", "Coastline", "Night Shift",
)

internal fun cards(type: String, titles: List<String>, years: Int = 1994): String = titles.mapIndexed { index, title ->
    """{"mediaType":"$type","id":${index + 1},"title":"$title","year":${years + index * 2},
       "posterPath":"$ART_BASE/$type/${index + 1}","playable":true}"""
}.joinToString(",")

internal const val FILM_GENRES = """[{"name":"Animation","count":9},{"name":"Fantasy","count":4},{"name":"Comedy","count":3},
    {"name":"Science Fiction","count":2},{"name":"Adventure","count":2},{"name":"Family","count":1},{"name":"Horror","count":1},
    {"name":"Action","count":1}]"""

internal const val GENRES = """[{"name":"Drama","count":40},{"name":"Comedy","count":31},{"name":"Thriller","count":22},
    {"name":"Science Fiction","count":18},{"name":"Animation","count":12},{"name":"Documentary","count":9},
    {"name":"Family","count":8},{"name":"Romance","count":6}]"""

/**
 * Draws the browse pages as a 4K Android TV shows them, the 960 by 540 dp layout at four pixels a dp, and saves each one
 * when run with recordRoborazziDebug. Plain test runs draw them without saving, which still
 * catches a screen that fails to compose.
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(application = Application::class, sdk = [36], qualifiers = "w960dp-h540dp-land-television-xxxhdpi")
class TvScreenshotTest {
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

    private fun save(name: String) {
        compose.waitForIdle()
        // Lets the focus scale and colors finish animating before the frame is saved.
        compose.mainClock.advanceTimeBy(FOCUS_SETTLE_MILLIS)
        compose.onRoot().captureRoboImage("build/outputs/roborazzi/$name.png")
    }

    /** The text of the item that has the focus. */
    private fun focusedText(): String =
        compose.onNode(isFocused()).fetchSemanticsNode().config.getOrNull(SemanticsProperties.Text).orEmpty().joinToString(" ") { it.text }

    private fun browse(section: String, settings: Map<String, BrowseSettings> = emptyMap(), artistId: Long? = null): BrowseViewModel {
        summaries()
        return BrowseViewModel(server.api, playQueue, ShotSettings(settings), 1, section, artistId)
    }

    private fun summaries() {
        val backdrops = films.joinToString(",") { "\"${it.backdropPath}\"" }
        server.on("GET", "/watch/browse/movies/summary") {
            """{"stats":{"total":${films.size},"unwatched":6,"inProgress":2,"uhd":4,"hdr":3},"images":[$backdrops]}"""
        }
        server.on("GET", "/watch/browse/shows/summary") {
            """{"stats":{"total":12,"shows":10,"anime":2,"continuing":5,"unwatched":7,"inProgress":3,"uhd":2},
               "images":["$PIONEER_BACKDROP","$PIONEER_EPISODE_TWO",$backdrops]}"""
        }
        val covers = (1..8).joinToString(",") { "\"$ART_BASE/album/$it\"" }
        server.on("GET", "/watch/browse/albums/summary") { """{"stats":{"albums":12,"artists":8,"tracks":146},"images":[$covers]}""" }
    }

    private fun waitForItems(viewModel: BrowseViewModel) =
        compose.waitForState {
            val state = viewModel.uiState.value
            state.items is LoadState.Ready && state.options.genres.isNotEmpty() && (viewModel.artistId != null || state.summary != null)
        }

    @Test
    fun movies() {
        server.on("GET", "/watch/browse/movies") { """{"items":[${filmCards(films)}],"more":false,"total":${films.size}}""" }
        server.on("GET", "/watch/browse/movies/options") { """{"genres":$FILM_GENRES,"decades":[2000,2010,2020]}""" }
        val viewModel = browse(BrowseSections.MOVIES)
        show {
            LibraryScreen(viewModel, TopSection.Movies, "Movies", LucideIcons.Film, Noun("movie", "movies")) {}
        }
        waitForItems(viewModel)
        save("tv-movies")
        // The page opens on the sort dropdown under the banner, and Up from there reaches the top bar.
        assertEquals("Recently added", focusedText())
        val sortTop = compose.onNode(isFocused()).fetchSemanticsNode().boundsInRoot.top
        compose.onRoot().performKeyInput { pressKey(Key.DirectionUp) }
        compose.waitForIdle()
        assertTrue(compose.onNode(isFocused()).fetchSemanticsNode().boundsInRoot.bottom < sortTop / 2)
    }

    @Test
    fun moviesFiltered() {
        val saved = mapOf(
            BrowseSections.MOVIES to BrowseSettings(
                "yearDesc",
                BrowseFilters(genres = listOf("Animation"), watch = "unwatched", picture = "4k"),
            ),
        )
        val decade = films.filter { it.year >= 2010 && it.year < 2020 }
        server.on("GET", "/watch/browse/movies") { """{"items":[${filmCards(decade)}],"more":false,"total":${decade.size}}""" }
        server.on("GET", "/watch/browse/movies/options") { """{"genres":$FILM_GENRES,"decades":[2000,2010,2020]}""" }
        val viewModel = browse(BrowseSections.MOVIES, saved)
        show {
            LibraryScreen(viewModel, TopSection.Movies, "Movies", LucideIcons.Film, Noun("movie", "movies")) {}
        }
        waitForItems(viewModel)
        save("tv-movies-filtered")
    }

    @Test
    fun shows() {
        server.on("GET", "/watch/browse/shows") { """{"items":[${cards("show", showTitles, 2008)}],"more":false,"total":12}""" }
        server.on("GET", "/watch/browse/shows/options") { """{"genres":$GENRES,"decades":[2000,2010,2020]}""" }
        val viewModel = browse(BrowseSections.SHOWS)
        show { LibraryScreen(viewModel, TopSection.Shows, "Shows", LucideIcons.MonitorPlay, Noun("show", "shows")) {} }
        waitForItems(viewModel)
        save("tv-shows")
        assertEquals("Recently added", focusedText())
    }

    private fun musicServer() {
        server.on("GET", "/watch/browse/albums") { """{"items":[${cards("album", albumTitles, 2012)}],"more":false,"total":12}""" }
        server.on("GET", "/watch/browse/albums/options") {
            """{"genres":[{"name":"Rock","count":20},{"name":"Electronic","count":14},{"name":"Jazz","count":6},{"name":"Folk","count":4}],
               "decades":[1970,1990,2010,2020]}"""
        }
        server.on("GET", "/watch/browse/artists") {
            val names = listOf("The Tides", "Marlow Grey", "Kite Club", "Juno Vale", "North Arcade", "Sol Rivera", "Glasshouse Six", "Ada Moss")
            val items = names.mapIndexed { index, name ->
                """{"id":${index + 1},"name":"$name","imageUrl":"$ART_BASE/artist/${index + 1}","albumCount":${index % 4 + 1}}"""
            }
            """{"items":[${items.joinToString(",")}],"more":false,"total":${names.size}}"""
        }
        server.on("GET", "/music/playlists") {
            """{"own":[
                 {"id":1,"name":"Road trip","trackCount":42,"coverUrls":["$ART_BASE/playlist/1"]},
                 {"id":2,"name":"Focus","trackCount":18,"coverUrls":["$ART_BASE/playlist/2"]},
                 {"id":3,"name":"Most played","kind":"smart","trackCount":50,"coverUrls":[]}],
               "shared":[{"id":4,"name":"Kitchen radio","trackCount":27,"isOwner":false,"owner":{"username":"sam","profileName":"Sam"},
                 "coverUrls":["$ART_BASE/playlist/4"]}]}"""
        }
    }

    private fun showMusic(): Triple<BrowseViewModel, ArtistsViewModel, PlaylistsViewModel> {
        musicServer()
        val albums = browse(BrowseSections.ALBUMS)
        val artists = ArtistsViewModel(server.api, ShotSettings(), 1)
        val playlists = PlaylistsViewModel(server.api)
        show { MusicScreen(albums, artists, playlists, {}, {}, {}) }
        waitForItems(albums)
        return Triple(albums, artists, playlists)
    }

    @Test
    fun musicAlbums() {
        showMusic()
        save("tv-music-albums")
        assertEquals("Albums", focusedText())
    }

    @Test
    fun musicArtists() {
        val (_, artists, _) = showMusic()
        compose.onNode(hasText("Artists") and hasClickAction()).performSemanticsAction(SemanticsActions.OnClick)
        compose.waitForState { artists.uiState.value.items is LoadState.Ready }
        save("tv-music-artists")
    }

    @Test
    fun musicPlaylists() {
        val (_, _, playlists) = showMusic()
        compose.onNode(hasText("Playlists") and hasClickAction()).performSemanticsAction(SemanticsActions.OnClick)
        compose.waitForState { playlists.uiState.value is LoadState.Ready }
        save("tv-music-playlists")
    }

    @Test
    fun artistAlbums() {
        server.on("GET", "/watch/browse/albums") {
            """{"items":[${cards("album", albumTitles.take(4), 2014)}],"more":false,"total":4,"artistName":"The Tides"}"""
        }
        server.on("GET", "/watch/browse/albums/options") { """{"genres":[{"name":"Rock","count":4}],"decades":[2010]}""" }
        val viewModel = browse(BrowseSections.ALBUMS, artistId = 1)
        show { ArtistAlbumsScreen(viewModel, "The Tides", {}, {}) }
        waitForItems(viewModel)
        save("tv-artist-albums")
    }

    @Test
    fun playlist() {
        val songs = listOf(
            Triple("Shoreline", "The Tides", true), Triple("Open Air", "Marlow Grey", true), Triple("Static", "Juno Vale", false),
            Triple("Paper Moons", "North Arcade", true), Triple("Kite Season", "Ada Moss", true), Triple("Lowlands", "Sol Rivera", true),
        )
        server.on("GET", "/music/playlists/1") {
            val tracks = songs.mapIndexed { index, (title, artist, hasFile) ->
                """{"entryId":${index + 1},"track":{"id":${index + 1},"title":"$title","artistName":"$artist","albumTitle":"Low Water",
                   "durationSeconds":${180 + index * 17},"hasFile":$hasFile,"explicit":${index == 3}}}"""
            }
            """{"id":1,"name":"Road trip","description":"Songs for the long drive north.","trackCount":${songs.size},
               "durationSeconds":1335,"coverUrls":["$ART_BASE/playlist/1"],"isOwner":true,"owner":{"username":"alex"},
               "tracks":[${tracks.joinToString(",")}]}"""
        }
        val viewModel = PlaylistViewModel(server.api, playQueue, 1)
        show { PlaylistScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value is LoadState.Ready }
        save("tv-playlist")
    }

    @Test
    fun home() {
        val viewModel = homeWithRows()
        show { HomeScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.rows is LoadState.Ready }
        save("tv-home")
    }

    @Test
    fun homeArriving() {
        // A movie and two episodes still downloading come first, as the web home's Arriving soon row.
        server.on("GET", "/library-tie-ins/arriving") {
            """{"entries":[
                 {"hash":"a","mediaType":"movie","mediaId":4,"title":"Sintel","posterPath":"${film("Sintel").posterPath}",
                  "progress":0.62,"state":"downloading","secondsLeft":540.0},
                 {"hash":"b","mediaType":"show","mediaId":70,"title":"Pioneer One","posterPath":"$PIONEER_POSTER","progress":0.38,
                  "state":"downloading","secondsLeft":1260.0,"episodes":[{"id":705,"season":1,"episode":5},{"id":706,"season":1,"episode":6}]},
                 {"hash":"c","mediaType":"movie","mediaId":5,"title":"Tears of Steel","posterPath":"${film("Tears of Steel").posterPath}",
                  "progress":1.0,"state":"importing"}],"playWhileDownloading":true}"""
        }
        val viewModel = homeWithRows(server.playback)
        show { HomeScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.rows is LoadState.Ready && viewModel.uiState.value.arriving.isNotEmpty() }
        save("tv-home-arriving")
    }

    @OptIn(ExperimentalRoborazziApi::class)
    @Test
    fun profileMenu() {
        val viewModel = homeWithRows()
        show { HomeScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.rows is LoadState.Ready }
        compose.onNode(hasContentDescription("Profile Alex") and hasClickAction()).performSemanticsAction(SemanticsActions.OnClick)
        compose.waitForState { compose.onAllNodes(hasText("Switch profile")).fetchSemanticsNodes().isNotEmpty() }
        compose.waitForIdle()
        compose.mainClock.advanceTimeBy(FOCUS_SETTLE_MILLIS)
        captureScreenRoboImage("build/outputs/roborazzi/tv-profile-menu.png")
    }

    private fun homeWithRows(playback: PlaybackApi? = null): HomeViewModel {
        val animation = films.filter { "Animation" in it.genres }
        val rows = listOf(
            row("continue", "Continue Watching", "continue", listOf(filmCard(film("Tears of Steel"), 6, 0.45), episodeCard(2, 0.3))),
            row("nextup", "Next Up", "nextup", listOf(episodeCard(3))),
            row("recent-movies", "Recently Added Movies", "recent", films.mapIndexed { index, film -> filmCard(film, index + 1) }),
            row("recent-shows", "Recently Added Shows", "recent", listOf(PIONEER_CARD)),
            row("genre:Animation", "Animation", "genre", animation.map { filmCard(it, films.indexOf(it) + 1) }),
        )
        server.on("GET", "/watch/home") { """{"rows":[${rows.joinToString(",")}]}""" }
        return HomeViewModel(server.api, playQueue, playback)
    }

    @Test
    fun search() {
        server.on("GET", "/watch/search") {
            val library = films.filter { it.year >= 2010 }.mapIndexed { index, film -> filmCard(film, index + 1) } + PIONEER_CARD
            """{"library":[${library.joinToString(",")}],"requestable":[
                 {"mediaType":"movie","externalId":1177628,"title":"Wing It!","year":2023,"posterPath":"/kVRGAgqUC2u75pLsXgDj14tOsRJ.jpg",
                  "overview":"An uptight engineer gets an unwelcome visit from a farm animal.","requestStatus":null,"requestable":true},
                 {"mediaType":"movie","externalId":717986,"title":"Coffee Run","year":2020,"posterPath":"/tFaE5KZOzTTTaNAEDD8CY1ZBjei.jpg",
                  "overview":"Fueled by caffeine, a young woman runs through the bittersweet memories of her past.",
                  "requestStatus":"pending","requestable":true}]}"""
        }
        val viewModel = SearchViewModel(server.api)
        viewModel.setQuery("Blender")
        viewModel.searchNow()
        show { SearchScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.searched && !viewModel.uiState.value.searching }
        save("tv-search")
    }

    @Test
    fun collections() {
        server.on("GET", "/watch/collections") {
            val entries = listOf(
                Triple("Blender open films", film("Sintel"), 9),
                Triple("Short and sweet", film("Big Buck Bunny"), 5),
                Triple("Science fiction", film("Tears of Steel"), 2),
                Triple("Family night", film("Spring"), 4),
            )
            val items = entries.mapIndexed { index, (name, film, count) ->
                """{"id":${index + 1},"name":"$name","description":null,"kind":"manual","itemCount":$count,"pinned":${index == 0},
                   "posterPath":"${film.posterPath}","backdropPath":"${film.backdropPath}","isSystem":false,"sort":"manual",
                   "rules":null,"seasonalStart":null,"seasonalEnd":null,"canEdit":false}"""
            }
            """{"collections":[${items.joinToString(",")}]}"""
        }
        val viewModel = CollectionsViewModel(server.api)
        show { CollectionsScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value is LoadState.Ready }
        save("tv-collections")
    }

    private fun sintelDetail(): DetailViewModel {
        server.on("GET", "/watch/item/movie/7") { sintelItem() }
        server.on("GET", "/watch/similar/movie/7") { """{"items":[${filmCards(films.filter { it.title != "Sintel" })}]}""" }
        server.on("GET", "/watch/later/state") { """{"listed":false}""" }
        val viewModel = DetailViewModel(server.api, playQueue, "movie", 7, sintelVersions)
        show { DetailScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.detail is LoadState.Ready }
        return viewModel
    }

    @Test
    fun movieDetail() {
        val viewModel = sintelDetail()
        compose.waitForState { viewModel.uiState.value.version?.fileId != null }
        save("tv-movie")
    }

    @OptIn(ExperimentalTestApi::class)
    @Test
    fun movieDetailExtras() {
        val viewModel = sintelDetail()
        compose.waitForState { viewModel.uiState.value.similar.isNotEmpty() }
        // Down moves through the cast, the crew and More Like This to the first extra.
        repeat(EXTRAS_DOWN_PRESSES) {
            compose.onRoot().performKeyInput { pressKey(Key.DirectionDown) }
            compose.waitForIdle()
        }
        save("tv-movie-extras")
    }

    // The versions of Sintel the version dropdown offers, the remembered one picked.
    private val sintelVersions = object : VersionSource {
        override suspend fun versions(mediaType: String, mediaId: Long): PlaybackVersions =
            KinoraJson.decodeFromString(
                PlaybackVersions.serializer(),
                """{"mediaType":"movie","mediaId":7,"versions":[$SINTEL_VERSIONS],"defaultFileId":71,"rememberedFileId":72}""",
            )

        override suspend fun choose(mediaType: String, mediaId: Long, fileId: Long?) = Unit
    }

    @OptIn(ExperimentalTestApi::class)
    @Test
    fun movieDetailCast() {
        val viewModel = sintelDetail()
        compose.waitForState { viewModel.uiState.value.similar.isNotEmpty() }
        // Down from the hero buttons moves to the version dropdown on the second button line, then to
        // the nearest cast photo, which scrolls the page to it.
        repeat(2) {
            compose.onRoot().performKeyInput { pressKey(Key.DirectionDown) }
            compose.waitForIdle()
        }
        save("tv-movie-cast")
    }

    @Test
    fun showDetail() {
        server.on("GET", "/watch/item/show/70") {
            val episodes = pioneerEpisodes.mapIndexed { index, name ->
                val number = index + 1
                val progress = when {
                    number == 1 -> """{"position":2100,"duration":2100,"watched":true}"""
                    number == 2 -> """{"position":630,"duration":2100,"watched":false}"""
                    else -> "null"
                }
                """{"id":${700 + number},"mediaType":"episode","seasonNumber":1,"episodeNumber":$number,"title":"$name",
                   "overview":null,"stillPath":"${if (number == 2) PIONEER_EPISODE_TWO else PIONEER_BACKDROP}","frameUrl":null,
                   "runtime":35,"airDate":"2010-06-${10 + number}",
                   "progress":$progress,"playable":true}"""
            }
            """{"mediaType":"show","id":70,"title":"Pioneer One",
               "overview":"A Cold War relic returns amid fears of terrorism but turns out to be a forgotten Soviet space mission.",
               "year":2010,"backdropPath":"$PIONEER_BACKDROP","posterPath":"$PIONEER_POSTER","logoPath":null,"runtime":35,
               "genres":["Drama","Science Fiction"],"keywords":[],"certification":"TV-14","rating":6.9,"trailerKey":null,
               "topCast":[{"id":4,"name":"James Rich","character":"Tom Taylor","profilePath":"/oF7kZnQ0HgqXVCPFmU1t03quHr2.jpg"},
                 {"id":5,"name":"Jack Haley","character":"Dr. Zachary Walzer","profilePath":"/mnH1MyyWZOogI5X6JHMnoEAkxyq.jpg"},
                 {"id":6,"name":"Einar Gunn","character":"Secretary McClellan","profilePath":"/eV7WLsX07KLND9ZwpqHHEqG8iUl.jpg"}],
               "directors":[],"studios":[],"seasons":[{"seasonNumber":1,"title":"Season 1","episodes":[${episodes.joinToString(",")}]}],
               "tracks":[],"artist":null,"progress":null,
               "next":{"mediaType":"episode","id":702,"title":"S1E2 The Man From Mars","resumePosition":630.0},
               "collections":[],"playable":true,"inLibrary":true}"""
        }
        val viewModel = DetailViewModel(server.api, playQueue, "show", 70)
        show { DetailScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.detail is LoadState.Ready }
        save("tv-show")
    }

    private fun noFrames() = server.on("POST", "/playback/frames") { """{"frames":[]}""" }

    @Test
    fun picker() {
        server.on("GET", "/watch/picker/options") {
            """{"types":["movie","show"],"genres":["Animation","Comedy","Fantasy","Science Fiction"],
               "moods":[{"key":"light","label":"Light and fun"},{"key":"tense","label":"Tense"}],
               "keywords":["dragon","robots","space","friendship","forest"]}"""
        }
        server.on("GET", "/watch/picker") { """{"items":[${filmCards(films)}],"more":true}""" }
        val viewModel = PickerViewModel(server.api, playQueue)
        show { PickerScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.items is LoadState.Ready }
        save("tv-picker")
    }

    @Test
    fun quotes() {
        server.on("GET", "/watch/quotes") {
            val lines = listOf(
                Triple(film("Sintel"), "I'm looking for a dragon.", "08:12"),
                Triple(film("Tears of Steel"), "You're a dragon, Thom. Act like one.", "03:40"),
                Triple(film("Cosmos Laundromat"), "Every life ends with a dragon in the end.", "10:02"),
            )
            val results = lines.mapIndexed { index, (film, text, time) ->
                """{"card":${filmCard(film, index + 1)},"text":"$text","before":"Where are you going?","after":"Then I'll come along.",
                   "language":"en","startSeconds":${492 + index},"endSeconds":${495 + index},"position":${490 + index},"time":"$time"}"""
            }
            """{"query":"dragon","exact":true,"results":[${results.joinToString(",")}]}"""
        }
        noFrames()
        val recent = object : RecentQuoteStore {
            override suspend fun read(profileId: Long?) = listOf("dragon", "the cycle of life")

            override suspend fun write(profileId: Long?, searches: List<String>) = Unit
        }
        val viewModel = QuotesViewModel(server.api, recent, 1)
        viewModel.setQuery("dragon")
        viewModel.searchNow()
        show { QuotesScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.results.isNotEmpty() && !viewModel.uiState.value.searching }
        save("tv-quotes")
    }

    @Test
    fun later() {
        server.on("GET", "/watch/later") {
            val saved = listOf(film("Sintel"), film("Spring"), film("Charge")).mapIndexed { index, film ->
                """{"id":${index + 1},"mediaType":"movie","mediaId":${index + 1},"title":"${film.title}","year":${film.year},
                   "posterPath":"${film.posterPath}","addedAt":"2026-11-2${index}T20:00:00Z","card":${filmCard(film, index + 1)}}"""
            }
            val missing = """{"id":9,"mediaType":"movie","externalId":1177628,"title":"Wing It!","year":2023,
               "posterPath":"/kVRGAgqUC2u75pLsXgDj14tOsRJ.jpg","addedAt":"2026-11-18T20:00:00Z","card":null,"requestStatus":"pending"}"""
            """{"entries":[${(saved + missing).joinToString(",")}]}"""
        }
        server.on("GET", "/watch/catchup") {
            """{"plans":[{"seriesType":"show","seriesId":70,"title":"Pioneer One","posterPath":"$PIONEER_POSTER",
               "backdropPath":"$PIONEER_BACKDROP","premiere":{"date":"2027-01-15","season":2,"episode":1},"targetDate":"2027-01-14",
               "daysLeft":40,"episodesLeft":4,"episodesAired":6,"missingFiles":0,"perDay":1,"dueToday":1,"watchedToday":0,
               "nextEpisodes":[{"mediaType":"episode","id":703,"code":"S1E3","title":"Alone in the Night"}],"done":false,"planned":true}]}"""
        }
        val viewModel = LaterViewModel(server.api)
        show { LaterScreen(viewModel) {} }
        compose.waitForState {
            viewModel.uiState.value.entries is LoadState.Ready && viewModel.uiState.value.plans is LoadState.Ready
        }
        save("tv-later")
    }

    @Test
    fun review() {
        server.on("GET", "/watch/review") {
            val movies = listOf(film("Sintel"), film("Spring"), film("Tears of Steel")).mapIndexed { index, film ->
                """{"mediaType":"movie","id":${index + 1},"title":"${film.title}","posterPath":"${film.posterPath}","hours":${3 - index}.5}"""
            }
            val months = listOf(8.5, 6.0, 10.0, 12.5, 9.0, 7.5, 14.0, 16.5, 11.0, 13.0, 25.0, 4.0)
            val hours = (0 until 24).map { if (it in 18..23) (it - 15) * 2.0 else 0.5 }
            """{"year":2026,"hoursWatched":184.5,"hoursListened":62.0,"moviesFinished":41,"episodesFinished":212,"songsPlayed":930,
               "topShows":[{"mediaType":"show","id":70,"title":"Pioneer One","posterPath":"$PIONEER_POSTER","hours":21.0,"episodes":36}],
               "topMovies":[${movies.joinToString(",")}],
               "topGenres":[{"name":"Animation","hours":60.0,"share":0.33},{"name":"Drama","hours":40.0,"share":0.22},
                 {"name":"Science Fiction","hours":30.0,"share":0.16}],
               "topSongs":[{"id":1,"title":"Shoreline","artist":"The Tides","coverUrl":"$ART_BASE/album/1","plays":48},
                 {"id":2,"title":"Open Air","artist":"Marlow Grey","coverUrl":"$ART_BASE/album/2","plays":31}],
               "topArtists":[{"name":"The Tides","plays":120},{"name":"Marlow Grey","plays":77}],
               "months":$months,"busiestMonth":11,"hoursByHour":$hours,"hoursByWeekday":[20,18,22,19,30,40,35],
               "empty":false,"profileId":1,"profileName":"Alex","shared":false,"final":false,"years":[2025,2026]}"""
        }
        val viewModel = ReviewViewModel(server.api)
        show { ReviewScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.review is LoadState.Ready }
        save("tv-review")
    }

    @Test
    fun bookmarks() {
        server.on("GET", "/playback/bookmarks/recent") {
            val marks = listOf(
                """{"id":1,"mediaType":"episode","mediaId":702,"position":812,"note":"The capsule opens","createdAt":"2026-11-30T21:00:00Z",
                   "title":"The Man From Mars","showTitle":"Pioneer One","episodeCode":"S1E2","imagePath":"$PIONEER_EPISODE_TWO"}""",
                """{"id":2,"mediaType":"episode","mediaId":703,"position":1220,"createdAt":"2026-11-29T21:00:00Z",
                   "title":"Alone in the Night","showTitle":"Pioneer One","episodeCode":"S1E3","imagePath":"$PIONEER_BACKDROP"}""",
                """{"id":3,"mediaType":"movie","mediaId":7,"position":402,"note":"Dragon attack","createdAt":"2026-11-28T21:00:00Z",
                   "title":"Sintel","imagePath":"${film("Sintel").backdropPath}"}""",
            )
            """{"bookmarks":[${marks.joinToString(",")}],"more":false}"""
        }
        noFrames()
        val viewModel = BookmarksViewModel(server.api)
        show { BookmarksScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.bookmarks is LoadState.Ready }
        save("tv-bookmarks")
    }

    @Test
    fun clips() {
        server.on("GET", "/playback/clips") {
            val sintel = film("Sintel")
            """{"mine":[
                 {"id":1,"title":"The dragon wakes","mediaType":"movie","mediaId":7,"itemTitle":"Sintel","imagePath":"${sintel.backdropPath}",
                  "start":402,"duration":30,"status":"ready","progress":1,"sizeBytes":5200000,"createdAt":"2026-11-30T21:00:00Z","mine":true,
                  "sharedWith":[{"id":2,"username":"sam"}],"link":{"path":"/c/abc123","expiresAt":"2026-12-06T21:00:00Z"}},
                 {"id":2,"mediaType":"episode","mediaId":702,"itemTitle":"The Man From Mars","showTitle":"Pioneer One","episodeCode":"S1E2",
                  "imagePath":"$PIONEER_EPISODE_TWO","start":812,"duration":20,"status":"queued","progress":0.4,"mine":true}],
               "shared":[{"id":3,"title":"Robots in Amsterdam","mediaType":"movie","mediaId":6,"itemTitle":"Tears of Steel",
                  "imagePath":"${film("Tears of Steel").backdropPath}","start":200,"duration":15,"status":"ready","progress":1,
                  "owner":"sam","mine":false}],
               "maxSeconds":60,"canCreate":true}"""
        }
        server.on("GET", "/playback/clips/people") { """{"users":[{"id":2,"username":"sam"},{"id":3,"username":"jo"}]}""" }
        server.on("GET", "/playback/clips/2") {
            """{"id":2,"mediaType":"episode","mediaId":702,"start":812,"duration":20,"status":"queued","progress":0.4,"mine":true}"""
        }
        noFrames()
        val viewModel = ClipsViewModel(server.api)
        show { ClipsScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.clips is LoadState.Ready }
        save("tv-clips")
    }

    @Test
    fun person() {
        server.on("GET", "/watch/people/tmdb/1") {
            val sintel = film("Sintel")
            """{"person":{"source":"tmdb","id":1,"name":"Halina Reijn","profilePath":"/su9FMcM5wKfZiSNs35OLlot4hLd.jpg",
                 "biography":"Halina Reijn is a Dutch actress, writer and director, known for her work on stage in Amsterdam.",
                 "knownFor":"Acting","birthday":"1975-11-10"},
               "library":[${filmCard(sintel, 7)}],
               "filmography":[
                 {"mediaType":"movie","externalId":45745,"title":"Sintel","year":2010,"posterPath":"${sintel.posterPath}",
                  "role":"Sintel (voice)","libraryId":7},
                 {"mediaType":"movie","externalId":1177628,"title":"Wing It!","year":2023,"posterPath":"/kVRGAgqUC2u75pLsXgDj14tOsRJ.jpg",
                  "role":"Narrator","requestable":true},
                 {"mediaType":"movie","externalId":717986,"title":"Coffee Run","year":2020,"posterPath":"/tFaE5KZOzTTTaNAEDD8CY1ZBjei.jpg",
                  "role":"Runner","requestStatus":"pending","requestable":true}],
               "providerReached":true}"""
        }
        val viewModel = PersonViewModel(server.api, "tmdb", 1)
        show { PersonScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.page is LoadState.Ready }
        save("tv-person")
    }

    private fun profilesViewModel(): ManageProfilesViewModel {
        server.on("GET", "/profiles") {
            """[{"id":1,"name":"Alex","avatar":"rocket","color":"#3b82f6","hasPin":true,"isDefault":true,"active":true},
               {"id":2,"name":"Sam","avatar":"cat","color":"#ec4899","dailyMinutes":90,"startInWatchMode":true},
               {"id":3,"name":"Robin","avatar":"star","color":"#22c55e","isKids":true,"maxAge":9,"bedtimeStart":"19:30",
                "bedtimeEnd":"07:00"}]"""
        }
        val viewModel = ManageProfilesViewModel(server.api)
        show { ManageProfilesScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.profiles is LoadState.Ready }
        return viewModel
    }

    @Test
    fun manageProfiles() {
        profilesViewModel()
        save("tv-profiles")
    }

    @Test
    fun profileEditor() {
        val viewModel = profilesViewModel()
        val robin = (viewModel.uiState.value.profiles as LoadState.Ready).value.last()
        compose.runOnUiThread { viewModel.edit(robin) }
        save("tv-profile-editor")
    }

    /** A Pioneer One episode in the player, paused partway with a sleep timer and a faster speed. */
    private fun playerState(): PlayerUiState {
        val session = PlaybackSession(
            playSessionId = "shot",
            streamUrl = "/stream",
            duration = 2100.0,
            media = PlaybackMediaInfo("episode", 702, "The Man From Mars", "Pioneer One · S1E2", backdropUrl = "$TMDB_IMAGES$PIONEER_EPISODE_TWO"),
            video = PlaybackVideoInfo("h264", 1920, 1080, "SDR"),
            audioTracks = listOf(
                PlaybackAudioTrack(1, "eng", "Stereo", "aac", 2, default = true),
                PlaybackAudioTrack(2, "eng", "Commentary", "aac", 2),
                PlaybackAudioTrack(3, "spa", null, "ac3", 6),
            ),
            subtitleTracks = listOf(
                PlaybackSubtitleTrack(4, "eng", null, "subrip", url = "/subs/4.srt"),
                PlaybackSubtitleTrack(5, "eng", "SDH", "subrip", hearingImpaired = true, url = "/subs/5.srt"),
                PlaybackSubtitleTrack(6, "spa", null, "subrip", url = "/subs/6.srt"),
                PlaybackSubtitleTrack(7, "fra", null, "hdmv_pgs_subtitle", supUrl = "/subs/7.sup"),
            ),
            chapters = listOf(PlaybackChapter(0.0, 420.0, "Arrival"), PlaybackChapter(420.0, 1300.0, "The capsule")),
            selectedAudioIndex = 1,
            selectedSubtitleIndex = 4,
            next = PlaybackNextItem("episode", 703, "S1E3 Alone in the Night"),
        )
        return PlayerUiState(
            loading = false,
            session = session,
            playing = false,
            paused = true,
            textSubtitleIndex = 4,
            nextItem = session.next,
            speed = 1.25f,
            sleepTimer = SleepTimer.Minutes(30, 0L),
            bookmarks = emptyList(),
            clipMaxSeconds = 60,
        )
    }

    private val playerTime = PlaybackTime(position = 812.0, duration = 2100.0, buffered = 1100.0, sleepSecondsLeft = 1500.0)

    private val noActions = object : PlayerMenuActions {
        override fun selectAudio(index: Int) = Unit

        override fun selectSubtitle(index: Int?) = Unit

        override fun selectSecondSubtitle(index: Int?) = Unit

        override fun nudgeSubtitleDelay(deltaMs: Int) = Unit

        override fun resetSubtitleDelay() = Unit

        override fun setSubtitleStyle(key: String, value: String) = Unit

        override fun selectQuality(maxHeight: Int?) = Unit

        override fun selectVariant(trackIndex: Int?) = Unit

        override fun selectHdrMode(mode: String?) = Unit

        override fun setSpeed(speed: Float) = Unit

        override fun setLoop(loop: Boolean) = Unit

        override fun setListen(listen: Boolean) = Unit

        override fun seekTo(seconds: Double) = Unit

        override fun setShowAutoplay(autoplay: Boolean) = Unit

        override fun playNext() = Unit

        override fun setSleepMinutes(minutes: Int?) = Unit

        override fun setSleepAtItemEnd() = Unit

        override fun addBookmark() = Unit

        override fun removeBookmark(bookmark: Bookmark) = Unit

        override fun setClipAnchor(endsHere: Boolean) = Unit

        override fun clipSpan(seconds: Int) = PlayerViewModel.clipSpan(812.0, seconds, true, 2100.0)

        override fun createClip(seconds: Int) = Unit

        override fun sendReaction(kind: String) = Unit

        override fun leaveParty() = Unit
    }

    /** The player's picture, the controls along the bottom, and the menu page when one is given. */
    private fun showPlayer(page: MenuPage?) {
        val state = playerState()
        show {
            Box(Modifier.fillMaxSize()) {
                RemoteImage(state.session?.media?.backdropUrl, contentDescription = null, modifier = Modifier.fillMaxSize())
                ControlsBar(state, { playerTime }, server = null, modifier = Modifier.align(Alignment.BottomCenter))
                page?.let {
                    PlayerMenuPanel(it, menuItems(it, state, noActions, playerTime) {}, refocusKey = null, modifier = Modifier.align(Alignment.CenterEnd))
                }
            }
        }
    }

    @Test
    fun playerControls() {
        showPlayer(null)
        save("tv-player-controls")
    }

    @Test
    fun playerMenu() {
        showPlayer(MenuPage.MAIN)
        save("tv-player-menu")
    }

    @Test
    fun playerAudio() {
        showPlayer(MenuPage.AUDIO)
        save("tv-player-audio")
    }

    @Test
    fun playerSubtitles() {
        showPlayer(MenuPage.SUBTITLES)
        save("tv-player-subtitles")
    }
}
