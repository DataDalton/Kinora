package com.kinora.tv.player

import com.kinora.tv.FakeServer
import com.kinora.tv.await
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.ArrivingEntry
import com.kinora.tv.core.model.ArrivingEpisode
import com.kinora.tv.core.model.ArrivingList
import com.kinora.tv.core.model.Bookmark
import com.kinora.tv.core.model.MeshSubtitleOffset
import com.kinora.tv.core.model.PartialReadiness
import com.kinora.tv.core.model.PartyClosing
import com.kinora.tv.core.model.PartyInfo
import com.kinora.tv.core.model.PartyItemCard
import com.kinora.tv.core.model.PartyMe
import com.kinora.tv.core.model.PartyQueueView
import com.kinora.tv.core.model.PartyRules
import com.kinora.tv.core.model.PartySnapshot
import com.kinora.tv.core.model.PartyState
import com.kinora.tv.core.model.PlaybackMediaInfo
import com.kinora.tv.core.model.PlaybackSession
import com.kinora.tv.core.model.PlaybackSubtitleTrack
import com.kinora.tv.core.model.PlaybackVideoInfo
import com.kinora.tv.core.model.PlaybackVersion
import com.kinora.tv.core.model.StoredReaction
import com.kinora.tv.core.model.SubtitleSearchResult
import com.kinora.tv.core.party.PartyRoomView
import com.kinora.tv.core.playback.OffsetTarget
import com.kinora.tv.core.playback.SubtitleSyncJob
import com.kinora.tv.core.playback.SyncState
import com.kinora.tv.fixture
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

class PlayerToolsTest {
    private val server = FakeServer()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    @After
    fun tearDown() {
        scope.cancel()
        server.close()
    }

    @Test
    fun searchLanguagesTakeTwoAndThreeLetterCodes() {
        assertEquals("en", SubtitleLanguages.searchCode(null))
        assertEquals("de", SubtitleLanguages.searchCode("de"))
        assertEquals("de", SubtitleLanguages.searchCode("deu"))
        assertEquals("fr", SubtitleLanguages.searchCode("fre"))
        assertEquals("en", SubtitleLanguages.searchCode("zzz"))
        assertEquals("French", SubtitleLanguages.name("fr"))
    }

    @Test
    fun replayShowsTheReactionsPassedAndSkipsSeeks() {
        val stored = listOf(StoredReaction("fire", 10.5), StoredReaction("heart", 11.0), StoredReaction("laugh", 40.0))
        assertEquals(listOf("fire", "heart"), ReactionReplay.due(stored, 10.0, 11.0).map { it.kind })
        assertTrue(ReactionReplay.due(stored, 11.0, 41.0).isEmpty())
        assertTrue(ReactionReplay.due(stored, 12.0, 10.0).isEmpty())
    }

    @Test
    fun partyPinsHaveFourToEightDigits() {
        assertTrue(isValidPartyPin("1234"))
        assertTrue(isValidPartyPin("12345678"))
        assertFalse(isValidPartyPin("123"))
        assertFalse(isValidPartyPin("123456789"))
        assertFalse(isValidPartyPin("12a4"))
    }

    @Test
    fun arrivingSentencesMatchTheWebParts() {
        assertEquals("a minute or less", ArrivingText.aboutTime(45.0))
        assertEquals("about 20 minutes", ArrivingText.aboutTime(1200.0))
        assertEquals("about 1.5 hours", ArrivingText.aboutTime(5400.0))
        assertEquals("about 2 days", ArrivingText.aboutTime(172_800.0))
        val episodes = (1..3).map { ArrivingEpisode(id = it.toLong(), season = 2, episode = it, title = "E$it", hasFile = it == 1) }
        val entry = ArrivingEntry(
            hash = "h",
            mediaType = "show",
            mediaId = 77,
            title = "Wtst Show One",
            episodes = episodes,
            progress = 0.4,
            state = "downloading",
            secondsLeft = 1200.0,
        )
        assertEquals("Season 2, episodes 1 to 3", ArrivingText.label(entry))
        assertEquals("Season 2, episodes 1 to 3 arriving in about 20 minutes", ArrivingText.text(entry))
        assertEquals("Downloading slowly, 40% so far", ArrivingText.status(entry.copy(state = "stalled")))
        assertEquals(listOf("Play episode 2 while downloading", "Play episode 3 while downloading"), ArrivingText.playTargets(entry).map { it.label })
        assertTrue(ArrivingText.canPlay(ArrivingList(listOf(entry), playWhileDownloading = true), entry))
        assertFalse(ArrivingText.canPlay(ArrivingList(listOf(entry), playWhileDownloading = false), entry))
        assertEquals("Starts once enough has arrived", ArrivingText.waitingNotice(PartialReadiness()))
    }

    @Test
    fun waitingForAPartialFileAsksUntilItIsReady() = runBlocking {
        var asks = 0
        val notices = mutableListOf<String>()
        var ready = false
        val failure = waitForPartial(
            prepare = { PartialReadiness(ready = ++asks > 1, secondsUntilReady = 30.0) },
            onWaiting = { notices += it },
            onReady = { ready = true },
        )
        assertNull(failure)
        assertTrue(ready)
        assertEquals(listOf("Starts once enough has arrived, in a minute or less"), notices)
    }

    @Test
    fun statsHistoryKeepsTheLastMinute() {
        var history = StatsHistory()
        repeat(StatsHistory.HISTORY_LENGTH + 5) { history = history.add(LocalStats(bufferSeconds = it.toDouble(), throughput = it.toLong())) }
        assertEquals(StatsHistory.HISTORY_LENGTH, history.buffer.size)
        assertEquals(5.0, history.buffer.first(), 0.0)
        assertEquals((StatsHistory.HISTORY_LENGTH + 4).toLong(), history.throughput.last())
    }

    @Test
    fun backReturnsToThePageThatOpenedAPage() {
        assertNull(parentPage(MenuPage.MAIN))
        assertEquals(MenuPage.MAIN, parentPage(MenuPage.VERSIONS))
        assertEquals(MenuPage.SUBTITLES, parentPage(MenuPage.SUBTITLE_SEARCH))
        assertEquals(MenuPage.SUBTITLE_SEARCH, parentPage(MenuPage.SUBTITLE_LANGUAGE))
        assertEquals(MenuPage.PARTY_PEOPLE, parentPage(MenuPage.PARTY_INVITE))
        assertEquals(MenuPage.PARTY_HOST, parentPage(MenuPage.PARTY_LEAVE))
        assertEquals(MenuPage.PARTY_START, parentPage(MenuPage.PARTY_START_LEAVE))
        assertTrue(isPartyPage(MenuPage.PARTY_LEAVE))
        assertFalse(isPartyPage(MenuPage.PARTY_START_LEAVE))
        assertFalse(isPartyPage(MenuPage.SUBTITLE_SYNC))
    }

    @Test
    fun menuTextForVersionsResultsSyncAndTheQueue() {
        assertEquals("4K · Extended", versionLabel(PlaybackVersion(7, resolution = "4K", edition = "Extended")))
        assertEquals("1080p remux", versionLabel(PlaybackVersion(7, label = "1080p remux")))
        val result = SubtitleSearchResult("r", "podnapisi", "fr", "Release", hearingImpaired = true, score = 42.0, matchesRelease = true)
        assertEquals("podnapisi · Matches this release · SDH · Score 42", resultDetail(result, added = false))
        assertTrue(resultDetail(result, added = true).startsWith("Added"))
        val running = SubtitleSyncState(SubtitleSyncJob("t", SyncState.RUNNING, 0.25, null, null))
        assertEquals("Matching the subtitles to the audio, 25%", syncStatus(running))
        assertEquals("Synced. The new track is showing.", syncStatus(SubtitleSyncState(SubtitleSyncJob("t", SyncState.DONE, 1.0, null, null))))
        assertEquals("The sync did not finish.", syncStatus(SubtitleSyncState(SubtitleSyncJob("t", SyncState.FAILED, null, null, null))))
        assertEquals("Nothing queued", queueSummary(PartyQueueView()))
        assertEquals("Up next: Wtst Episode 2", queueSummary(PartyQueueView(upNext = PartyItemCard(title = "Wtst Episode 2"))))
    }

    @Test
    fun searchAndDownloadHandTheTrackOver() {
        server.on("GET", "/subtitles/search") { fixture("subtitles_search") }
        server.on("POST", "/subtitles/download") { fixture("subtitles_download") }
        val tracks = CopyOnWriteArrayList<PlaybackSubtitleTrack>()
        val tools = SubtitleTools(server.playback, scope) { tracks += it }
        tools.search("movie", 40, "fr")
        val found = tools.search.await { it?.loading == false }!!
        assertEquals(1, found.results.size)
        tools.download("movie", 40, found.results.single(), "play-1")
        tools.search.await { it?.downloaded?.isNotEmpty() == true }
        assertEquals("fr", tracks.single().language)
        // A result already added is not downloaded twice.
        tools.download("movie", 40, found.results.single(), "play-1")
        assertEquals(1, server.requestsTo("/subtitles/download").size)
    }

    @Test
    fun syncFollowsTheTaskUntilItIsDone() {
        server.on("POST", "/subtitles/sync", code = 202) { """{"taskId":"t1","status":"queued"}""" }
        server.on("GET", "/subtitles/sync/t1") {
            """{"status":"done","progress":1.0,"track":{"index":10001,"language":"en","external":true,"format":"text"},"error":null}"""
        }
        val tracks = CopyOnWriteArrayList<PlaybackSubtitleTrack>()
        val tools = SubtitleTools(server.playback, scope) { tracks += it }
        tools.startSync("episode", OffsetTarget("episode", 902, 800, "play-1"), 3)
        val done = tools.sync.await { it.job?.state == SyncState.DONE }
        assertFalse(done.running)
        assertEquals(10001, tracks.single().index)
    }

    @Test
    fun syncOfAnExtraIsRefused() {
        val tools = SubtitleTools(server.playback, scope) {}
        tools.startSync("extra", OffsetTarget("extra", 1, null, null), 3)
        assertEquals("Sync is available for movies and episodes.", tools.sync.value.error)
    }

    @Test
    fun partyToolsMoveQueuedEntriesAndReportFailures() {
        server.on("GET", "/parties/1/queue") { fixture("party_queue") }
        server.on("PUT", "/parties/1/queue/order", code = 204) { "" }
        server.on("PATCH", "/parties/1", code = 403) { """{"detail":"Only the host can change the party."}""" }
        val tools = PartyTools(server.parties, scope) { 1L }
        tools.loadQueue()
        val loaded = tools.panel.await { it.queue != null }
        val ids = loaded.queue!!.queue.map { it.id }
        tools.moveQueued(ids.last(), -1)
        tools.panel.await { !it.busy && server.requestsTo("/parties/1/queue/order").isNotEmpty() }
        val sent = server.requestsTo("/parties/1/queue/order").single().body!!.utf8()
        assertEquals("""{"itemIds":[${ids.reversed().joinToString(",")}]}""", sent)
        tools.update(JsonObject(mapOf("locked" to JsonPrimitive(true))))
        assertEquals("Only the host can change the party.", tools.panel.await { it.error != null }.error)
    }

    @Test
    fun startingAPartySendsTheChoicesAndHandsTheSnapshotOver() {
        server.on("GET", "/parties") { fixture("party_list_hosting") }
        server.on("POST", "/parties", code = 201) { fixture("party_created") }
        val started = CopyOnWriteArrayList<PartySnapshot>()
        val starter = PartyStarter(server.parties, scope) { started += it }
        starter.open()
        assertTrue(starter.start.await { it.hosted.isNotEmpty() }.hosted.all { it.isHost })
        starter.change { it.copy(queueChoice = EpisodeChoice.NextThree, pin = "12") }
        starter.begin("episode", 9100901, 30.0, quality = null)
        // A PIN of two digits stops the start, as the web dialog's disabled button does.
        assertTrue(server.requestsTo("/parties").none { it.method == "POST" })
        starter.change { it.copy(pin = "") }
        starter.begin("episode", 9100901, 30.0, quality = null)
        starter.start.await { !it.starting && started.isNotEmpty() }
        val sent = KinoraJson.parseToJsonElement(server.requestsTo("/parties").single { it.method == "POST" }.body!!.utf8()).jsonObject
        // The defaults keep the host's quality, here the file's own, and end the party once the host leaves.
        assertEquals("null", sent["quality"].toString())
        assertEquals("true", sent["endWhenHostLeaves"].toString())
        assertFalse("maxGuests" in sent)
        assertFalse("durationMinutes" in sent)
        assertFalse("guestMaxQuality" in sent)
        assertEquals("3", sent["queueCount"]!!.jsonPrimitive.content)
        assertEquals(30.0, sent["position"]!!.jsonPrimitive.content.toDouble(), 0.0)
        assertEquals(9100901L, started.single().party.mediaId)
    }

    @Test
    fun aStartSendsTheHostsQualityAndLeaveChoice() {
        server.on("POST", "/parties", code = 201) { fixture("party_created") }
        val started = CopyOnWriteArrayList<PartySnapshot>()
        val starter = PartyStarter(server.parties, scope) { started += it }
        starter.change { it.copy(endWhenHostLeaves = false) }
        starter.begin("episode", 9100901, 0.0, quality = PartyQuality.valueFor(720))
        starter.start.await { !it.starting && started.isNotEmpty() }
        val sent = KinoraJson.parseToJsonElement(server.requestsTo("/parties").single().body!!.utf8()).jsonObject
        assertEquals("720", sent["quality"]!!.jsonPrimitive.content)
        assertEquals("false", sent["endWhenHostLeaves"].toString())
    }

    @Test
    fun partyQualityMatchesTheMenusHeightCaps() {
        assertEquals(720, PartyQuality.height("720"))
        assertEquals(1440, PartyQuality.height("1440"))
        assertNull(PartyQuality.height(null))
        assertNull(PartyQuality.height("999"))
        assertEquals("1080", PartyQuality.valueFor(1080))
        // A variant between two party qualities takes the one that lets it through.
        assertEquals("480", PartyQuality.valueFor(360))
        assertEquals("1440", PartyQuality.valueFor(1200))
        assertNull(PartyQuality.valueFor(null))
        assertNull(PartyQuality.valueFor(4320))
        assertTrue(PartyQuality.allows(null, null))
        assertTrue(PartyQuality.allows(720, 480))
        assertFalse(PartyQuality.allows(720, 1080))
        assertFalse(PartyQuality.allows(720, null))
    }

    @Test
    fun viewersFollowTheHostsQualityUnlessTheyPickedALowerOne() {
        // A viewer who never picked follows every change, up or down.
        assertEquals(720, PartyQuality.follow(720, 1080, pickedOwn = false))
        assertEquals(2160, PartyQuality.follow(2160, 720, pickedOwn = false))
        assertNull(PartyQuality.follow(null, 720, pickedOwn = false))
        // A viewer who picked keeps a pick at or below the cap and comes down from one above it.
        assertEquals(480, PartyQuality.follow(720, 480, pickedOwn = true))
        assertEquals(720, PartyQuality.follow(720, 1080, pickedOwn = true))
        assertEquals(720, PartyQuality.follow(720, null, pickedOwn = true))
        assertEquals(480, PartyQuality.follow(null, 480, pickedOwn = true))
    }

    @Test
    fun theDelayPageOffersTheDelayMeshMembersUse() {
        val tracks = listOf(PlaybackSubtitleTrack(index = 3, trackKey = "text:eng:0"), PlaybackSubtitleTrack(index = 4, trackKey = "text:deu:0"))
        val base = partyState(isHost = true, quality = null)
        val state = base.copy(
            session = base.session!!.copy(subtitleTracks = tracks),
            textSubtitleIndex = 3,
            // The delay of members can come from the web, whose values are not always on the player's steps.
            meshOffsets = mapOf("text:eng:0" to MeshSubtitleOffset(offsetMs = 260, members = 3)),
        )
        var applied: Int? = null
        val actions = object : PlayerMenuActions by RecordingActions() {
            override fun setSubtitleDelay(offsetMs: Int) {
                applied = offsetMs
            }
        }
        fun delayPage(current: PlayerUiState) = menuItems(MenuPage.SUBTITLE_DELAY, current, actions) {}
        val offer = delayPage(state).single { it.title.startsWith("Use ") }
        assertEquals("Use +0.25 s", offer.title)
        assertEquals("3 mesh members use this for this release", offer.description)
        assertFalse(offer.selected)
        offer.onClick()
        assertEquals(250, applied)
        assertTrue(delayPage(state.copy(subtitleOffsetMs = 250)).single { it.title.startsWith("Use ") }.selected)
        val one = state.copy(meshOffsets = mapOf("text:eng:0" to MeshSubtitleOffset(offsetMs = -500, members = 1)))
        assertEquals("A mesh member uses this for this release", delayPage(one).single { it.title == "Use -0.50 s" }.description)
        // A track no member moved has no offer.
        assertTrue(delayPage(state.copy(textSubtitleIndex = 4)).none { it.title.startsWith("Use ") })
    }

    @Test
    fun theQualityMenuOfAViewerOffersOnlyWhatTheHostsQualityAllows() {
        val viewer = partyState(isHost = false, quality = "720")
        val titles = menuItems(MenuPage.QUALITY, viewer, RecordingActions()) {}.map { it.title }
        assertEquals(listOf("The party plays up to 720p", "720p", "480p"), titles)
        assertEquals(720, partyQualityCap(viewer))
        // The host and a party at the file's quality see every choice.
        val host = partyState(isHost = true, quality = "720")
        assertNull(partyQualityCap(host))
        assertEquals(listOf("Original", "720p", "480p"), menuItems(MenuPage.QUALITY, host, RecordingActions()) {}.map { it.title })
        assertEquals(3, menuItems(MenuPage.QUALITY, partyState(isHost = false, quality = null), RecordingActions()) {}.size)
    }

    @Test
    fun theStartPageAsksWhatHappensWhenTheHostLeaves() {
        val actions = RecordingActions()
        val state = partyState(isHost = true, quality = null).copy(party = null, canHost = true)
        val titles = startItems(state, actions) {}.map { it.title }
        assertTrue("When I leave" in titles)
        assertTrue(titles.none { it == "Most guests" || it == "Guest quality" || it == "Time limit" })
        assertEquals("End the party", startItems(state, actions) {}.single { it.title == "When I leave" }.description)
        var opened: MenuPage? = null
        startLeaveItems(state, actions) { opened = it }.single { it.title == "Keep it running" }.onClick()
        assertEquals(MenuPage.PARTY_START, opened)
        assertFalse(actions.start.endWhenHostLeaves)
    }

    @Test
    fun theHostPageSavesWhatHappensWhenTheHostLeaves() {
        val actions = RecordingActions()
        val state = partyState(isHost = true, quality = "720")
        val titles = hostItems(state, actions) {}.map { it.title }
        assertTrue("When I leave" in titles)
        assertTrue("Most guests" in titles)
        assertTrue(titles.none { it == "Guest quality" || it == "Time limit" })
        val rows = leaveRuleItems(state, actions) {}
        assertTrue(rows.single { it.title == "End the party" }.selected)
        // The rule in force saves nothing again.
        rows.single { it.title == "End the party" }.onClick()
        assertTrue(actions.updates.isEmpty())
        rows.single { it.title == "Keep it running" }.onClick()
        assertEquals("""{"endWhenHostLeaves":false}""", actions.updates.single().toString())
        assertEquals("Any number of guests", guestCountItems(state, actions) {}.first().title)
    }

    @Test
    fun theCountdownReadsMinutesAndSeconds() {
        assertEquals("9:05", countdownLabel(544.2))
        assertEquals("0:00", countdownLabel(-3.0))
        assertEquals("Party ends in 10:00", closingText(PartyClosing(PartyClosing.REASON_FINISHED, 0.0), 600.0))
        assertEquals("Still watching? Party ends in 0:59", closingText(PartyClosing(PartyClosing.REASON_IDLE, 0.0), 58.4))
    }

    @Test
    fun theEndOfAPartyAndTheHostsChangesRunWhatFollowsOnlyOnceSaved() {
        server.on("POST", "/parties/1/end", code = 204) { "" }
        server.on("PATCH", "/parties/1", code = 500) { """{"detail":"The party could not be saved."}""" }
        val tools = PartyTools(server.parties, scope) { 1L }
        val ended = CountDownLatch(1)
        tools.end { ended.countDown() }
        assertTrue(ended.await(5, TimeUnit.SECONDS))
        val kept = CountDownLatch(1)
        tools.update(JsonObject(mapOf("endWhenHostLeaves" to JsonPrimitive(false)))) { kept.countDown() }
        assertEquals("The party could not be saved.", tools.panel.await { it.error != null }.error)
        assertEquals(1L, kept.count)
    }

    /** A party with a 1080p session, as the host or a member, with the host's quality. */
    private fun partyState(isHost: Boolean, quality: String?): PlayerUiState {
        val session = PlaybackSession(
            playSessionId = "play-1",
            streamUrl = "/stream",
            media = PlaybackMediaInfo("episode", 9100901, "Wtst Episode 1"),
            video = PlaybackVideoInfo("h264", 1920, 1080, "SDR"),
        )
        val party = PartyInfo(
            1,
            title = "Wtst Episode 1",
            mediaType = "episode",
            mediaId = 9100901,
            hostName = "host",
            quality = quality,
            rules = PartyRules(allowGuests = true, quality = quality),
        )
        val me = PartyMe(if (isHost) 1 else 2, kind = if (isHost) "host" else "member", canControl = true, isHost = isHost)
        return PlayerUiState(loading = false, session = session, party = PartyRoomView(party, me, PartyState(), emptyList(), emptyList()))
    }

    /** Menu actions that keep the party changes and start choices made through them. */
    private class RecordingActions : PlayerMenuActions {
        val updates = mutableListOf<JsonObject>()
        var start = PartyStartState()

        override fun updateParty(fields: JsonObject) {
            updates += fields
        }

        override fun changePartyStart(transform: (PartyStartState) -> PartyStartState) {
            start = transform(start)
        }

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

        override fun clipSpan(seconds: Int) = 0.0 to 0.0

        override fun createClip(seconds: Int) = Unit

        override fun sendReaction(kind: String) = Unit

        override fun leaveParty() = Unit
    }

    @Test
    fun aHostedPartyQueuesTheItemOrReportsTheFailure() {
        server.on("POST", "/parties/1/queue", code = 204) { "" }
        server.on("POST", "/parties/1/move", code = 403) { """{"detail":"Only the host can move the party."}""" }
        val starter = PartyStarter(server.parties, scope) {}
        starter.addTo(1, "movie", 40)
        assertEquals(1L, starter.start.await { it.queuedIn != null && !it.starting }.queuedIn)
        starter.playIn(1, "movie", 40)
        assertEquals("Only the host can move the party.", starter.start.await { it.error != null }.error)
        assertEquals("Then the next 3 episodes", startQueueLabel(EpisodeChoice.NextThree))
        assertEquals("Only this episode", startQueueLabel(null))
    }

    @Test
    fun arrivingCardsNameTheShareAndWhatArrives() {
        val movie = ArrivingEntry(hash = "m", mediaType = "movie", mediaId = 1, title = "Film", progress = 0.42, state = "downloading")
        assertEquals("42%", ArrivingText.badge(movie))
        assertEquals("Adding", ArrivingText.badge(movie.copy(state = "importing")))
        assertEquals("Downloading, 42% so far", ArrivingText.cardLine(movie))
        val show = movie.copy(mediaType = "show", episodes = listOf(ArrivingEpisode(id = 5, season = 1, episode = 5)), secondsLeft = 1200.0)
        assertEquals("Episode 5, in about 20 minutes", ArrivingText.cardLine(show))
    }
}
