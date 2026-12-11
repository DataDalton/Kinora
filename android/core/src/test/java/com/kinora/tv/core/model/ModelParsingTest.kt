package com.kinora.tv.core.model

import com.kinora.tv.core.Fixtures
import com.kinora.tv.core.RecordedIds.EPISODE_THREE
import com.kinora.tv.core.RecordedIds.EPISODE_TWO
import com.kinora.tv.core.RecordedIds.MOVIE_NEW
import com.kinora.tv.core.RecordedIds.PINNED_COLLECTION
import com.kinora.tv.core.RecordedIds.SHOW
import com.kinora.tv.core.RecordedIds.TRACK_ONE
import com.kinora.tv.core.RecordedIds.TRACK_TWO
import com.kinora.tv.core.api.KinoraJson
import kotlinx.serialization.DeserializationStrategy
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Parses answers recorded from the real endpoints by backend/tests/integration/api/test_android_fixtures.py.
 * The strict pass refuses unknown keys, so every field the server sends has a matching model property
 * with the same name.
 */
class ModelParsingTest {
    private val strict = Json(from = KinoraJson) { ignoreUnknownKeys = false }

    private fun <T> parse(name: String, serializer: DeserializationStrategy<T>): T {
        val text = Fixtures.read(name)
        val strictResult = strict.decodeFromString(serializer, text)
        val lenientResult = KinoraJson.decodeFromString(serializer, text)
        assertEquals(strictResult, lenientResult)
        return lenientResult
    }

    @Test
    fun homeRowsKeepTheirKindsCardsAndProgress() {
        val home = parse("watch_home", WatchHome.serializer())
        val ids = home.rows.map { it.id }
        assertEquals(
            listOf("continue", "nextup", "coming", "recent-movies", "recent-shows", "recent-anime", "recent-albums"),
            ids.take(7),
        )
        assertTrue("collection:$PINNED_COLLECTION" in ids)
        assertTrue("genre:Wtst Action" in ids)
        val resume = home.rows.first().items.single()
        assertEquals(MOVIE_NEW, resume.id)
        assertEquals(CardProgress(600.0, 6000.0, false), resume.progress)
        assertEquals(0.1f, resume.progress!!.fraction()!!, 0.0001f)
        val nextUp = home.rows[1].items.single()
        assertEquals("S1E2 Wtst Episode 2", nextUp.subtitle)
        assertEquals(ShowRef("show", SHOW, "Wtst Show One"), nextUp.show)
        assertEquals("show" to SHOW, nextUp.detailTarget())
        val coming = home.rows[2].items.single()
        assertFalse(coming.playable)
        assertTrue(coming.badge!!.endsWith("day"))
        assertEquals("https://cdn.example/clean.jpg", home.rows.first { it.id == "recent-albums" }.items.single().posterPath)
    }

    @Test
    fun rowPagesParse() {
        val page = parse("watch_row_genre", WatchRowPage.serializer())
        assertEquals(2, page.items.size)
        assertTrue(page.more)
    }

    @Test
    fun movieDetailCarriesCastProgressAndCollections() {
        val movie = parse("watch_item_movie", WatchDetail.serializer())
        assertEquals("movie", movie.mediaType)
        assertEquals(101, movie.runtime)
        assertEquals(8.1, movie.rating!!, 0.0)
        assertEquals("Hero", movie.topCast.single().character)
        assertNull(movie.directors.single().profilePath)
        assertTrue(CollectionRef(PINNED_COLLECTION, "Wtst Pinned") in movie.collections)
        assertEquals("wtstTrailer", movie.trailerKey)
        assertEquals(600.0, movie.progress!!.position, 0.0)
    }

    @Test
    fun movieDetailCarriesExtrasVersionsAndActions() {
        val movie = parse("watch_item_movie", WatchDetail.serializer())
        val trailer = movie.extras.first { it.kind == WatchExtra.KIND_TRAILER }
        assertEquals(trailer.id, movie.trailerExtraId)
        assertEquals(listOf("Trailers", "Featurettes"), WatchExtra.groups(movie.extras).map { it.first })
        assertEquals(2, movie.versions.size)
        assertEquals(1, movie.versions.count { it.recorded })
        assertTrue(movie.actions.canDownload)
        assertTrue(movie.badges.isNotEmpty())
        val show = parse("watch_item_show", WatchDetail.serializer())
        val seasonExtra = show.seasons.first().extras.single()
        assertEquals(1, seasonExtra.seasonNumber)
        assertEquals(listOf("Season 1"), WatchExtra.groups(show.extras.filter { it.seasonNumber != null }).map { it.first })
    }

    @Test
    fun versionAnswersParse() {
        val versions = parse("playback_versions", PlaybackVersions.serializer())
        assertEquals(2, versions.versions.size)
        assertTrue(versions.defaultFileId in versions.versions.map { it.fileId })
        assertNull(versions.rememberedFileId)
        val choice = parse("playback_version_choice", VersionChoice.serializer())
        assertEquals(choice.rememberedFileId, versions.versions.first { it.resolution == choice.remembered!!.resolution }.fileId)
    }

    @Test
    fun showDetailListsSeasonsWithSpecialsLast() {
        val show = parse("watch_item_show", WatchDetail.serializer())
        assertEquals(listOf(1, 0), show.seasons.map { it.seasonNumber })
        val first = show.seasons.first().episodes.first()
        assertTrue(first.progress!!.watched)
        assertEquals("2020-01-01", first.airDate)
        assertEquals(WatchNext("episode", EPISODE_TWO, "S1E2 Wtst Episode 2", 0.0), show.next)
        assertFalse(show.seasons.first().episodes.last().playable)
        assertFalse(show.seasons.last().episodes.single().playable)
    }

    @Test
    fun animeAndAlbumDetailsParse() {
        val anime = parse("watch_item_anime", WatchDetail.serializer())
        assertEquals("anime_episode", anime.seasons.single().episodes.single().mediaType)
        assertEquals("anime_episode", anime.next!!.mediaType)
        val album = parse("watch_item_album", WatchDetail.serializer())
        assertEquals("Wtst Artist", album.artist)
        assertEquals(listOf(TRACK_ONE, TRACK_TWO), album.tracks.map { it.id })
        assertEquals(300, album.tracks.first().duration)
    }

    @Test
    fun summaryFormFillsTheRestWithDefaults() {
        val summary = parse("watch_item_summary", WatchDetail.serializer())
        assertEquals("Wtst Alpha Action", summary.title)
        assertTrue(summary.seasons.isEmpty())
        assertTrue(summary.playable)
    }

    @Test
    fun searchSplitsLibraryAndRequestable() {
        val results = parse("watch_search", WatchSearchResults.serializer())
        assertEquals("Wtst Alpha Action", results.library.single().title)
        val pending = results.requestable.first()
        assertEquals("pending", pending.requestStatus)
        assertFalse(pending.canRequestAgain())
        assertTrue(results.requestable[1].canRequestAgain())
        assertEquals("album", results.requestable.last().mediaType)
    }

    @Test
    fun randomAndShuffleParse() {
        assertEquals(EPISODE_TWO, parse("watch_random", WatchCard.serializer()).id)
        assertEquals(3, parse("watch_shuffle", WatchShuffle.serializer()).items.size)
    }

    @Test
    fun collectionsKeepRulesAndSeasons() {
        val list = parse("watch_collections", WatchCollectionList.serializer()).collections
        assertTrue(list.first().pinned)
        val seasonal = list[1]
        assertEquals("seasonal", seasonal.kind)
        assertEquals("01-01", seasonal.seasonalStart)
        assertEquals("all", seasonal.rules!!["match"].toString().trim('"'))
        val items = parse("watch_collection_items", WatchCollectionItems.serializer())
        assertEquals(PINNED_COLLECTION, items.collection!!.id)
        assertEquals(1, items.items.size)
        assertTrue(items.more)
    }

    @Test
    fun profilesAndTheActiveProfileParse() {
        val profiles = parse("profiles", ListSerializer(ViewerProfile.serializer()))
        assertEquals(3, profiles.size)
        assertTrue(profiles[1].hasPin)
        assertEquals("large", profiles[1].subtitleStyle["size"])
        assertEquals("21:00", profiles[1].bedtimeStart)
        assertEquals(90, profiles[2].dailyMinutes)
        assertNull(profiles[0].chosen)
        val active = parse("profiles_active", ViewerProfile.serializer())
        assertEquals(false, active.chosen)
        assertEquals(3, active.profileCount)
        assertEquals(42, active.minutesWatchedToday)
        val kids = parse("profiles_active_kids", ViewerProfile.serializer())
        assertTrue(kids.isKids)
        assertEquals("Kid has used up today's watch time. It resets at midnight.", kids.blockedReason)
        assertTrue(parse("profiles_select", ViewerProfile.serializer()).active)
    }

    @Test
    fun deviceSignInAnswersParse() {
        val started = parse("device_start", DeviceStartResponse.serializer())
        assertEquals(8, started.userCode.length)
        assertEquals(600, started.expiresIn)
        assertTrue(started.qrCode!!.startsWith("data:image/png;base64,"))
        assertEquals("pending", parse("device_poll_pending", DevicePollResponse.serializer()).status)
        assertEquals("slow_down", parse("device_poll_slow_down", DevicePollResponse.serializer()).status)
        assertEquals("expired", parse("device_poll_expired", DevicePollResponse.serializer()).status)
        val approved = parse("device_poll_approved", DevicePollResponse.serializer())
        assertEquals("approved", approved.status)
        assertTrue(approved.accessToken!!.isNotEmpty() && approved.refreshToken!!.isNotEmpty())
    }

    @Test
    fun tokenPairUsesTheServerSnakeCaseNames() {
        val pair = parse("auth_refresh", TokenPair.serializer())
        assertTrue(pair.accessToken.isNotEmpty() && pair.refreshToken.isNotEmpty())
        assertEquals("bearer", pair.tokenType)
        val encoded = KinoraJson.encodeToString(RefreshRequest.serializer(), RefreshRequest("r"))
        assertEquals("""{"refresh_token":"r"}""", encoded)
    }

    @Test
    fun accountRequestAndRegistrationParse() {
        val user = parse("auth_me", CurrentUser.serializer())
        assertEquals("watch-viewer", user.username)
        assertTrue(user.canRequestMedia)
        assertEquals("requester", user.groups.single().name)
        assertEquals("movies", user.mediaPermissionPrefixes["movie"])
        val request = parse("request", MediaRequest.serializer())
        assertEquals("pending", request.status)
        assertEquals(880003L, request.externalId)
        assertTrue(parse("registration_status", RegistrationStatus.serializer()).enabled)
    }

    @Test
    fun playSessionCarriesEveryTrackFormatFontsAndAnalysis() {
        val session = parse("playback_session", PlaybackSession.serializer())
        assertEquals("direct", session.method)
        assertEquals(listOf("text", "ass", "pgs", "text"), session.subtitleTracks.map { it.format })
        val ass = session.subtitleTracks.first { it.format == "ass" }
        assertEquals(250, ass.offsetMs)
        assertEquals("s:${ass.index}", ass.trackKey)
        assertTrue(ass.assUrl != null && ass.drawnByPlayer)
        assertTrue(session.subtitleTracks.first { it.format == "pgs" }.supUrl != null)
        val sidecar = session.subtitleTracks.last()
        assertTrue(sidecar.external)
        assertEquals(sidecar.index, session.selectedSubtitleIndex)
        assertEquals("Body.ttf", session.fonts.single().name)
        assertEquals(listOf("Opening", "Part one", "Credits"), session.chapters.map { it.title })
        assertEquals(listOf("intro", "credits"), session.markers.map { it.kind })
        assertEquals(1, session.thumbnails!!.sheets.size)
        assertEquals(EPISODE_THREE, session.next!!.mediaId)
        assertEquals(SHOW, session.showPreferences!!.showId)
    }

    @Test
    fun savedSubtitleOffsetParses() {
        val saved = parse("subtitle_offset", SavedSubtitleOffset.serializer())
        assertEquals(250, saved.offsetMs)
        assertEquals("s:${saved.track}", saved.trackKey)
    }

    @Test
    fun requestBodyUsesTheServerFieldNames() {
        val body = KinoraJson.encodeToString(
            MediaRequestCreate.serializer(),
            MediaRequestCreate("movie", 880003, "Wtst Brand New", year = 2024),
        )
        assertEquals(
            """{"mediaType":"movie","externalId":880003,"title":"Wtst Brand New","year":2024,"autoSearch":true}""",
            body,
        )
    }

    @Test
    fun rowShuffleScopesComeFromRowIds() {
        assertEquals("genre" to "Wtst Action", RandomScopes.forRow("genre:Wtst Action"))
        assertEquals("collection" to "5", RandomScopes.forRow("collection:5"))
        assertNull(RandomScopes.forRow("recent-movies"))
        assertNull(RandomScopes.forRow("continue"))
    }

    @Test
    fun discoveryRowsParseWithTheirKinds() {
        val card = """{"mediaType": "episode", "id": 5, "title": "Show", "subtitle": "S1E2 Two", "year": 2020,
            "posterPath": null, "backdropPath": null, "stillPath": "/s.jpg", "progress": null, "playable": true,
            "badge": "2 episodes today", "show": {"type": "show", "id": 9, "title": "Show"}}"""
        val movie = """{"mediaType": "movie", "id": 7, "title": "Film", "subtitle": null, "year": 1999,
            "posterPath": "/p.jpg", "backdropPath": null, "stillPath": null, "progress": null, "playable": false,
            "badge": "Coming"}"""
        val rows = listOf(
            Triple("catchup", "Catch Up Today", card),
            Triple("later", "Up Later", movie),
            Triple("because:movie:7", "Because You Watched Film", movie),
            Triple("quick:short", "Something Under 90 Minutes", movie),
            Triple("quick:unseen:Drama", "A Drama Title You Have Not Seen", movie),
        )
        val kinds = listOf(
            WatchRow.KIND_CATCH_UP,
            WatchRow.KIND_LATER,
            WatchRow.KIND_BECAUSE,
            WatchRow.KIND_PICK,
            WatchRow.KIND_PICK,
        )
        val text = rows.zip(kinds).joinToString(prefix = """{"rows": [""", postfix = "]}") { (row, kind) ->
            """{"id": "${row.first}", "title": "${row.second}", "kind": "$kind", "items": [${row.third}], "more": false}"""
        }
        val home = strict.decodeFromString(WatchHome.serializer(), text)
        assertEquals(kinds, home.rows.map { it.kind })
        assertEquals("2 episodes today", home.rows.first().items.single().badge)
        assertEquals("show" to 9L, home.rows.first().items.single().detailTarget())
        assertFalse(home.rows[1].items.single().playable)
        assertNull(RandomScopes.forRow("quick:unseen:Drama"))
    }
}
