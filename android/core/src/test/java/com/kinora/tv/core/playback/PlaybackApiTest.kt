package com.kinora.tv.core.playback

import com.kinora.tv.core.RecordedIds
import com.kinora.tv.core.TestServer
import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.api.ApiTransport
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.api.ServerProvider
import com.kinora.tv.core.model.DeviceCapabilities
import com.kinora.tv.core.model.ProgressReport
import com.kinora.tv.core.model.ShowPreferencesUpdate
import com.kinora.tv.core.model.ShowSubtitleChoice
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import mockwebserver3.Dispatcher
import mockwebserver3.MockResponse
import mockwebserver3.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.TimeUnit

class PlaybackApiTest {
    private val test = TestServer()
    private val api = PlaybackApi(ApiTransport(test.signedInClient, ServerProvider { test.root }))
    private val caps =
        DeviceCapabilities(videoCodecs = listOf("h264"), audioCodecs = listOf("aac"), containers = listOf("mp4"), nativeHls = true)

    @After
    fun tearDown() = test.close()

    private fun body(request: RecordedRequest): JsonObject = KinoraJson.parseToJsonElement(request.body!!.utf8()).jsonObject

    @Test
    fun versionsSendsTheCapabilitiesAndChoiceSendsTheFile() = runBlocking {
        test.fixture("playback_versions")
        val versions = api.versions("movie", 40, caps)
        val request = test.server.takeRequest()
        assertEquals("POST", request.method)
        assertEquals("/api/v1/playback/versions", request.url.encodedPath)
        val sent = body(request)
        assertEquals("movie", sent["mediaType"]!!.jsonPrimitive.content)
        assertEquals("40", sent["mediaId"]!!.jsonPrimitive.content)
        assertFalse("hdrMode" in sent)
        assertTrue("capabilities" in sent)
        assertEquals(2, versions.versions.size)

        test.fixture("playback_version_choice")
        api.saveVersionChoice("movie", 40, null)
        val choice = test.server.takeRequest()
        assertEquals("PUT", choice.method)
        assertEquals("/api/v1/playback/versions/movie/40/choice", choice.url.encodedPath)
        assertEquals(JsonNull, body(choice)["fileId"])
    }

    @Test
    fun rememberVersionIsSentOnlyWithAFile() {
        val plain = SessionRequest("movie", 40, rememberVersion = true, capabilities = caps).toJson()
        assertFalse("rememberVersion" in plain)
        val picked = SessionRequest("movie", 40, fileId = 7, rememberVersion = true, capabilities = caps).toJson()
        assertEquals("true", picked["rememberVersion"]!!.jsonPrimitive.content)
    }

    @Test
    fun createSessionSendsTheRequestAndReadsEveryField() = runBlocking {
        test.fixture("playback_session")
        val session = api.createSession(SessionRequest("episode", 501, startPosition = 30.0, capabilities = caps))
        val request = test.server.takeRequest()
        assertEquals("POST", request.method)
        assertEquals("/api/v1/playback/sessions", request.url.encodedPath)
        assertEquals("Bearer access-1", request.headers["Authorization"])
        val sent = body(request)
        assertEquals("episode", sent["mediaType"]!!.jsonPrimitive.content)
        assertEquals("30.0", sent["startPosition"]!!.jsonPrimitive.content)
        assertFalse("subtitleStreamIndex" in sent)
        assertFalse("audioStreamIndex" in sent)
        assertTrue(sent["capabilities"]!!.jsonObject["nativeHls"]!!.jsonPrimitive.content.toBoolean())

        assertTrue(session.streamUrl.startsWith("/stream/${session.playSessionId}/file?t="))
        assertEquals("direct", session.method)
        assertFalse(session.isHls)
        assertEquals(12.5, session.startPosition, 0.0)
        assertEquals(1, session.audioTracks.size)
        assertEquals(4, session.subtitleTracks.size)
        assertTrue(session.subtitleTracks.all { it.drawnByPlayer })
        val ass = session.subtitleTracks[1]
        assertEquals("/stream/${session.playSessionId}/subs/${ass.index}.ass", ass.assUrl!!.substringBefore('?'))
        assertEquals(250, ass.offsetMs)
        assertTrue(session.subtitleTracks[2].supUrl != null)
        assertEquals(listOf("intro", "credits"), session.markers.map { it.kind })
        assertEquals(2.0, session.thumbnails!!.interval, 0.0)
        assertEquals(RecordedIds.EPISODE_THREE, session.next!!.mediaId)
        assertEquals(true, session.autoplayNext)
        assertEquals(RecordedIds.SHOW, session.showPreferences!!.showId)
        assertEquals(3, session.chapters.size)
        assertEquals(240, session.quality!!.source.height)
        assertEquals("Body.ttf", session.fonts.single().name)
        assertEquals("medium", session.subtitleStyle!!["size"]!!.jsonPrimitive.content)
    }

    @Test
    fun aChosenSubtitleOfNoneIsSentAsNull() = runBlocking {
        test.fixture("playback_session")
        val choice = StreamChoice(audioIndex = 2, subtitleChosen = true, maxHeight = 720, hdrMode = "alwaysSdr")
        api.createSession(SessionRequest("movie", 3, fileId = 9, choice = choice, capabilities = caps))
        val sent = body(test.server.takeRequest())
        assertEquals(JsonNull, sent["subtitleStreamIndex"])
        assertEquals("2", sent["audioStreamIndex"]!!.jsonPrimitive.content)
        assertEquals("720", sent["maxHeight"]!!.jsonPrimitive.content)
        assertEquals("alwaysSdr", sent["hdrMode"]!!.jsonPrimitive.content)
        assertEquals("9", sent["fileId"]!!.jsonPrimitive.content)
        assertFalse("startPosition" in sent)
    }

    @Test
    fun streamChoicesMergeLikeTheWebPlayer() {
        val first = StreamChoice(audioIndex = 1, maxHeight = 1080)
        val merged = first.merge(StreamChoice(subtitleIndex = 4, subtitleChosen = true))
        assertEquals(StreamChoice(audioIndex = 1, subtitleIndex = 4, subtitleChosen = true, maxHeight = 1080), merged)
        val off = merged.merge(StreamChoice(subtitleIndex = null, subtitleChosen = true))
        assertNull(off.subtitleIndex)
        assertTrue(off.subtitleChosen)
    }

    @Test
    fun refusedSessionsCarryTheServerReason() = runBlocking {
        test.json("""{"detail":"Bedtime started at 20:00."}""", code = 403)
        try {
            api.createSession(SessionRequest("movie", 3, capabilities = caps))
            fail("Expected a refusal")
        } catch (error: ApiException) {
            assertEquals(403, error.status)
            assertEquals("Bedtime started at 20:00.", error.detail)
        }
    }

    @Test
    fun progressAnswersNothingOrAStop() = runBlocking {
        test.server.enqueue(MockResponse.Builder().code(204).build())
        assertNull(api.reportProgress("abc", ProgressReport(10.0, paused = false)))
        val first = test.server.takeRequest()
        assertEquals("/api/v1/playback/sessions/abc/progress", first.url.encodedPath)
        assertEquals("""{"position":10.0,"paused":false,"ended":false}""", first.body!!.utf8())

        test.json("""{"stop":true,"reason":"Daily watch time is used up."}""")
        val answer = api.reportProgress("abc", ProgressReport(20.0, paused = true, ended = true))
        assertEquals("Daily watch time is used up.", answer!!.reason)
    }

    @Test
    fun stopAndShowPreferencesUseTheirRoutes() = runBlocking {
        test.server.enqueue(MockResponse.Builder().code(204).build())
        api.stopSession("abc", 42.5)
        val stop = test.server.takeRequest()
        assertEquals("/api/v1/playback/sessions/abc/stop", stop.url.encodedPath)
        assertEquals("""{"position":42.5}""", stop.body!!.utf8())

        test.json("""{"showType":"show","showId":77,"profileAutoplayNext":true,"effectiveAutoplayNext":true,"audioLanguage":"jpn"}""")
        api.saveShowPreferences(
            "show",
            77,
            ShowPreferencesUpdate(subtitle = ShowSubtitleChoice(true, "eng", forced = false, hearingImpaired = true)),
        )
        val put = test.server.takeRequest()
        assertEquals("PUT", put.method)
        assertEquals("/api/v1/playback/show-preferences/show/77", put.url.encodedPath)
        assertEquals("""{"subtitle":{"enabled":true,"language":"eng","forced":false,"hearingImpaired":true}}""", put.body!!.utf8())
    }

    @Test
    fun subtitleOffsetsSaveWithTheWebPlayersBody() = runBlocking {
        test.fixture("subtitle_offset")
        val saved = api.saveSubtitleOffset(
            SubtitleOffsetRequest("episode", 501, track = 3, offsetMs = 250, fileId = 7, playSessionId = "abc"),
        )
        val put = test.server.takeRequest()
        assertEquals("PUT", put.method)
        assertEquals("/api/v1/subtitles/offset", put.url.encodedPath)
        assertEquals(
            """{"mediaType":"episode","mediaId":501,"track":3,"offsetMs":250,"fileId":7,"playSessionId":"abc"}""",
            put.body!!.utf8(),
        )
        assertEquals(250, saved.offsetMs)
        assertEquals(3, saved.track)

        test.fixture("subtitle_offset")
        api.saveSubtitleOffset(SubtitleOffsetRequest("movie", 9, track = 3, offsetMs = -100))
        assertEquals("""{"mediaType":"movie","mediaId":9,"track":3,"offsetMs":-100}""", test.server.takeRequest().body!!.utf8())
    }

    @Test
    fun meshSubtitleOffsetsAreReadByTrackKey() = runBlocking {
        test.server.enqueue(MockResponse.Builder().code(200).body("""{"tracks":{"text:eng:0":{"offsetMs":250,"members":3}}}""").build())
        val found = api.meshSubtitleOffsets("abc").tracks
        val request = test.server.takeRequest()
        assertEquals("/api/v1/library-tie-ins/subtitle-offsets", request.url.encodedPath)
        assertEquals("abc", request.url.queryParameter("playSessionId"))
        assertEquals(250, found.getValue("text:eng:0").offsetMs)
        assertEquals(3, found.getValue("text:eng:0").members)
    }

    /** A player position the reporter reads. */
    private class FakeMedia(@Volatile var position: Double = 0.0, @Volatile var paused: Boolean = false) : ReportedMedia {
        override fun position() = position

        override fun paused() = paused
    }

    private fun recordingServer(stopAfter: Int = Int.MAX_VALUE): CopyOnWriteArrayList<RecordedRequest> {
        val requests = CopyOnWriteArrayList<RecordedRequest>()
        test.server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                requests += request
                val reports = requests.count { it.url.encodedPath.endsWith("/progress") }
                return if (reports >= stopAfter) {
                    MockResponse.Builder().code(200).body("""{"stop":true,"reason":"Bedtime"}""").build()
                } else {
                    MockResponse.Builder().code(204).build()
                }
            }
        }
        return requests
    }

    private fun waitFor(condition: () -> Boolean) {
        val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5)
        while (!condition()) {
            if (System.nanoTime() > deadline) fail("Timed out")
            Thread.sleep(10)
        }
    }

    @Test
    fun reporterSendsTimedReportsAndEventsThenStops() {
        val requests = recordingServer()
        val media = FakeMedia(position = 5.0)
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        val reporter = ProgressReporter(api, "abc", media, scope, onStopped = {}, intervalMillis = 50, pausedIntervalMillis = 10_000)
        reporter.start()
        waitFor { requests.size >= 2 }
        // Paused, the timer skips reports until the paused interval passes, but the pause itself is sent.
        media.paused = true
        reporter.onPaused(ended = false)
        waitFor { requests.any { it.body!!.utf8().contains("\"paused\":true") } }
        val countWhilePaused = requests.size
        Thread.sleep(200)
        assertEquals(countWhilePaused, requests.size)

        media.position = 60.0
        reporter.onSeeked()
        reporter.onEnded()
        waitFor { requests.any { it.body!!.utf8().contains("\"ended\":true") } }
        reporter.stop()
        waitFor { requests.any { it.url.encodedPath.endsWith("/stop") } }
        val stop = requests.first { it.url.encodedPath.endsWith("/stop") }
        assertEquals("""{"position":60.0}""", stop.body!!.utf8())
        assertTrue(reporter.isStopped)
        scope.cancel()
    }

    @Test
    fun aStopAnswerEndsReportingWithoutAStopCall() {
        val requests = recordingServer(stopAfter = 1)
        val reasons = CopyOnWriteArrayList<String>()
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        val reporter = ProgressReporter(api, "abc", FakeMedia(), scope, onStopped = { reasons += it }, intervalMillis = 10_000)
        reporter.report()
        waitFor { reasons.isNotEmpty() }
        assertEquals(listOf("Bedtime"), reasons)
        reporter.stop()
        reporter.report()
        Thread.sleep(150)
        assertEquals(1, requests.size)
        scope.cancel()
    }
}
