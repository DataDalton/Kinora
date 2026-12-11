package com.kinora.tv.core.playback

import com.kinora.tv.core.Fixtures
import com.kinora.tv.core.TestServer
import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.api.ApiTransport
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.api.ServerProvider
import com.kinora.tv.core.model.DeviceCapabilities
import com.kinora.tv.core.model.SubtitleSyncAnswer
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import mockwebserver3.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/** The calls of the stats overlay, cinema mode, online subtitles and playing while downloading. */
class PlayerExtrasApiTest {
    private val test = TestServer()
    private val api = PlaybackApi(ApiTransport(test.signedInClient, ServerProvider { test.root }))
    private val caps =
        DeviceCapabilities(videoCodecs = listOf("h264"), audioCodecs = listOf("aac"), containers = listOf("mp4"), nativeHls = true)

    @After
    fun tearDown() = test.close()

    private fun body(request: RecordedRequest): JsonObject = KinoraJson.parseToJsonElement(request.body!!.utf8()).jsonObject

    @Test
    fun sessionStatsReadTheSourceAndOutput() = runBlocking {
        test.fixture("playback_session_stats")
        val stats = api.sessionStats("abc")
        assertEquals("/api/v1/playback/sessions/abc/stats", test.server.takeRequest().url.encodedPath)
        assertEquals("direct", stats.method)
        assertEquals(1080, stats.video?.height)
        assertEquals("copy", stats.output.videoAction)
        assertNull(stats.encoder)
    }

    @Test
    fun cinemaTrailersNameTheirYouTubeKeys() = runBlocking {
        test.fixture("playback_cinema")
        val trailers = api.cinemaTrailers(9_100_041)
        assertEquals("/api/v1/playback/cinema/9100041", test.server.takeRequest().url.encodedPath)
        assertEquals(listOf("wtstTrailer"), trailers.map { it.trailerKey })
        assertEquals("Wtst Alpha Action", trailers.single().title)
    }

    @Test
    fun searchSendsTheLanguageAndDownloadNamesTheSession() = runBlocking {
        test.fixture("subtitles_search")
        val results = api.searchSubtitles("movie", 40, "fr")
        val search = test.server.takeRequest()
        assertEquals("/api/v1/subtitles/search", search.url.encodedPath)
        assertEquals("fr", search.url.queryParameter("language"))
        assertEquals("movie", search.url.queryParameter("mediaType"))
        assertEquals("Wtst.Alpha.Action.1995.1080p", results.single().releaseName)

        test.fixture("subtitles_download")
        val track = api.downloadSubtitle("movie", 40, results.single().id, "play-1")
        val sent = body(test.server.takeRequest())
        assertEquals(results.single().id, sent["resultId"]!!.jsonPrimitive.content)
        assertEquals("play-1", sent["playSessionId"]!!.jsonPrimitive.content)
        assertEquals("fr", track.language)
        assertTrue(track.external)
    }

    @Test
    fun syncStartsWithTheTrackAndFollowsTheTask() = runBlocking {
        test.fixture("subtitles_sync_start", code = 202)
        val started = api.startSubtitleSync(OffsetTarget("episode", 902, 800, "play-1"), 10_000)
        val sent = body(test.server.takeRequest())
        assertEquals("10000", sent["track"]!!.jsonPrimitive.content)
        assertEquals("800", sent["fileId"]!!.jsonPrimitive.content)
        val job = SubtitleSyncJob.of(started, "")
        assertEquals(SyncState.RUNNING, job.state)
        assertTrue(job.taskId.isNotEmpty())

        test.fixture("subtitles_sync_status")
        val status = SubtitleSyncJob.of(api.subtitleSyncStatus(job.taskId), job.taskId)
        assertEquals("/api/v1/subtitles/sync/${job.taskId}", test.server.takeRequest().url.encodedPath)
        assertEquals(job.taskId, status.taskId)
        assertEquals(0.0, status.progress!!, 0.0)
        assertNull(status.track)
    }

    @Test
    fun syncJobsReadEveryStatusTheWebPlayerReads() {
        assertEquals(SyncState.DONE, SubtitleSyncJob.of(SubtitleSyncAnswer(status = "SUCCESS"), "t").state)
        assertEquals(1.0, SubtitleSyncJob.of(SubtitleSyncAnswer(status = "done", progress = 0.2), "t").progress!!, 0.0)
        assertEquals(SyncState.FAILED, SubtitleSyncJob.of(SubtitleSyncAnswer(status = "revoked"), "t").state)
        assertEquals(0.45, SubtitleSyncJob.of(SubtitleSyncAnswer(status = "running", progress = 45.0), "t").progress!!, 1e-9)
        assertNull(SubtitleSyncJob.of(SubtitleSyncAnswer(status = "running", progress = Double.NaN), "t").progress)
        assertEquals("No audio", SubtitleSyncJob.of(SubtitleSyncAnswer(status = "failed", detail = "No audio"), "t").error)
        assertEquals("t", SubtitleSyncJob.of(SubtitleSyncAnswer(status = "queued"), "t").taskId)
    }

    @Test
    fun arrivingAsksForOneItem() = runBlocking {
        test.fixture("library_arriving")
        val list = api.arriving("show", 77)
        val request = test.server.takeRequest()
        assertEquals("/api/v1/library-tie-ins/arriving", request.url.encodedPath)
        assertEquals("77", request.url.queryParameter("mediaId"))
        assertTrue(list.entries.isEmpty())
        assertFalse(list.playWhileDownloading)

        test.fixture("library_arriving")
        api.arriving()
        assertNull(test.server.takeRequest().url.queryParameter("mediaType"))
    }

    @Test
    fun aPartialSessionWaitsWithAConflictAndReadsItsReadiness() = runBlocking {
        test.json("""{"detail":"Not enough of the file has arrived yet."}""", code = 409)
        try {
            api.createPartialSession(SessionRequest("movie", 40, capabilities = caps))
            fail("A partial session before enough arrived is a conflict")
        } catch (error: ApiException) {
            assertEquals(409, error.status)
        }
        assertEquals("/api/v1/library-tie-ins/partial/sessions", test.server.takeRequest().url.encodedPath)

        test.json(PREPARE)
        val readiness = api.preparePartial("episode", 902)
        val sent = body(test.server.takeRequest())
        assertEquals("episode", sent["mediaType"]!!.jsonPrimitive.content)
        assertFalse(readiness.ready)
        assertEquals(30.0, readiness.secondsUntilReady!!, 0.0)

        test.json("""{"imported":true,"status":"imported","progress":1.0}""")
        assertTrue(api.partialStatus("play-1").imported)
        assertEquals("/api/v1/library-tie-ins/partial/sessions/play-1", test.server.takeRequest().url.encodedPath)
    }

    @Test
    fun aPartOfAnEpisodeNamesTheNextPartWhichOpensAtTheStart() = runBlocking {
        // The recorded episode is a single file, so the next part is added to its session answer.
        val recorded = Fixtures.read("playback_session")
        assertTrue(recorded.contains(RECORDED_NO_NEXT_PART))
        test.json(recorded.replace(RECORDED_NO_NEXT_PART, "\"nextPartFileId\": 9100801"))
        val first = api.createSession(SessionRequest("episode", 902, capabilities = caps))
        test.server.takeRequest()
        assertEquals(9100801L, first.nextPartFileId)

        test.json(recorded)
        val second = api.createSession(SessionRequest("episode", 902, fileId = first.nextPartFileId, startPosition = 0.0, capabilities = caps))
        val sent = body(test.server.takeRequest())
        assertEquals("9100801", sent["fileId"]!!.jsonPrimitive.content)
        assertEquals(0.0, sent["startPosition"]!!.jsonPrimitive.content.toDouble(), 0.0)
        assertFalse(sent.containsKey("rememberVersion"))
        assertNull(second.nextPartFileId)
    }

    companion object {
        // Written by hand from the shape of the prepare route, since the recorded library has no download in progress.
        private const val PREPARE = """{"hash":"abc","ready":false,"complete":false,"size":1000,"presentBytes":100,
            "startBytes":400,"prefixBytes":100,"secondsUntilReady":30.0,"progress":0.1,"subtitleBytes":null}"""

        /** The recorded episode is a single file, so its session answer names no next part. */
        private const val RECORDED_NO_NEXT_PART = "\"nextPartFileId\": null"
    }
}
