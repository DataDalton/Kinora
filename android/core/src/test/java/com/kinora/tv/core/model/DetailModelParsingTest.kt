package com.kinora.tv.core.model

import com.kinora.tv.core.Fixtures
import com.kinora.tv.core.RecordedIds.MOVIE_NEW
import com.kinora.tv.core.RecordedIds.SHOW
import com.kinora.tv.core.api.KinoraJson
import kotlinx.serialization.DeserializationStrategy
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The answers the detail page's menus and sections read, parsed strictly so a renamed server field fails here. */
class DetailModelParsingTest {
    private val strict = Json(from = KinoraJson) { ignoreUnknownKeys = false }

    private fun <T> parse(name: String, serializer: DeserializationStrategy<T>): T {
        val text = Fixtures.read(name)
        val strictResult = strict.decodeFromString(serializer, text)
        assertEquals(strictResult, KinoraJson.decodeFromString(serializer, text))
        return strictResult
    }

    @Test
    fun mediaInfoListsEveryVersionWithItsTracks() {
        val info = parse("watch_media_info_movie", MediaInfo.serializer())
        assertEquals(MOVIE_NEW, info.id)
        assertEquals(2, info.files.size)
        val main = info.files.first()
        assertEquals("720p", main.video?.resolution)
        assertEquals("en", main.audioTracks.single().language)
        assertTrue(main.audioTracks.single().default)
        assertNull(main.path)
        assertEquals("1080p", info.files[1].video?.resolution)
        assertEquals("episode", parse("watch_media_info_episode", MediaInfo.serializer()).mediaType)
    }

    @Test
    fun momentsCarryBookmarksAndClips() {
        val moments = parse("watch_moments_movie", TitleMoments.serializer())
        assertEquals(61.5, moments.bookmarks.single().position, 0.0)
        assertEquals("Wtst detail moment", moments.bookmarks.single().note)
        assertTrue(moments.clips.isEmpty())
    }

    @Test
    fun showPreferencesAcceptMoviesAndKeepStoredTracks() {
        val movie = parse("show_preferences_movie", ShowPreferences.serializer())
        assertEquals("movie", movie.showType)
        assertNull(movie.audioLanguage)
        assertNull(movie.subtitle)
        val show = parse("show_preferences_show", ShowPreferences.serializer())
        assertEquals(SHOW, show.showId)
        assertEquals(false, show.autoplayNext)
        assertFalse(show.effectiveAutoplayNext)
        assertEquals("en", show.audioLanguage)
        assertEquals(ShowSubtitleChoice(enabled = true, language = "en"), show.subtitle)
    }

    @Test
    fun aCatchupPlanNamesThePremiereAndTheNextEpisodes() {
        val plan = parse("watch_catchup_show", CatchupPlan.serializer())
        assertEquals(SHOW, plan.seriesId)
        assertEquals(1, plan.premiere?.season)
        assertFalse(plan.planned)
        assertEquals("S1E2", plan.nextEpisodes.single().code)
    }

    @Test
    fun soundtracksParseEvenWhenNoneAreKnown() {
        assertTrue(parse("music_soundtracks_movie", SoundtrackAlbums.serializer()).albums.isEmpty())
    }

    @Test
    fun albumListeningAndRatingAnswersParse() {
        val stored = parse("music_listening_album", ListeningMap.serializer())
        assertTrue(stored.tracks.isEmpty())
        assertEquals(ListeningState(), stored.albums.values.single())
        val rated = parse("music_listening_album_rated", ListeningMap.serializer()).albums.values.single()
        assertTrue(rated.liked)
        assertEquals(4, rated.rating)
        assertEquals(RatingAnswer(liked = true, rating = 4), parse("music_rating_album", RatingAnswer.serializer()))
        assertEquals(PlaylistAddAnswer(added = 2, skipped = 0), parse("music_playlist_add_album", PlaylistAddAnswer.serializer()))
    }

    @Test
    fun editablePlaylistsCarryCanEdit() {
        // The list carries fields the TV does not read, so it parses leniently.
        val list = KinoraJson.decodeFromString(PlaylistList.serializer(), Fixtures.read("music_playlists_editable"))
        val playlist = list.own.single()
        assertTrue(playlist.canEdit)
        assertEquals("manual", playlist.kind)
        assertTrue(list.shared.isEmpty())
    }
}
