package com.kinora.tv.core.party

import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.PartyChatMessage
import com.kinora.tv.core.model.PartyClosing
import com.kinora.tv.core.model.PartyInfo
import com.kinora.tv.core.model.PartyMe
import com.kinora.tv.core.model.PartyMember
import com.kinora.tv.core.model.PartyReaction
import com.kinora.tv.core.model.PartyRules
import com.kinora.tv.core.model.PartySnapshot
import com.kinora.tv.core.model.PartyState
import com.kinora.tv.core.remote.PresenceTransport
import kotlin.math.abs
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.DeserializationStrategy
import kotlinx.serialization.SerializationException
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put

/** The player a party room steers. Positions and rates in seconds and multiples of normal speed. */
interface PartyPlayer {
    /** True once the stream is loaded far enough to report and take a position. */
    val ready: Boolean

    /** True while the player plays steadily, so its position is worth correcting. */
    val steady: Boolean
    val position: Double

    /** True while the player is paused or asked to pause. */
    val paused: Boolean
    val rate: Double

    /** The item's length in seconds, or null while unknown. */
    val duration: Double?

    fun play()

    fun pause()

    fun seekTo(seconds: Double)

    fun setRate(rate: Double)
}

/**
 * What the player shows of the party. ended holds the reason once the party ended or this viewer
 * was removed, and closing the countdown to the party's end while one runs.
 */
data class PartyRoomView(
    val party: PartyInfo,
    val me: PartyMe,
    val state: PartyState,
    val members: List<PartyMember>,
    val chat: List<PartyChatMessage>,
    val ended: String? = null,
    val notice: String? = null,
    val closing: PartyClosing? = null,
)

/**
 * One watch party as the TV's player takes part in it, the same protocol as the web player's
 * PartyRoom. Messages go over the account's realtime socket and name the party.
 *
 * The host's player is the clock. A member's player follows the party state with the
 * corrections of [PartySync], checked every SYNC_TICK_MILLIS, and the host's player sends its
 * position as a heartbeat every HOST_HEARTBEAT_MILLIS. The viewer's own play, pause and seek
 * reach the party through [userAction], and a viewer who may not steer is put back in step.
 * When the host moves the party to another item, [view] names it and the player loads it.
 * A player that reaches the end of the party's item reports it through [itemFinished], and the
 * server moves the party on or starts the countdown to its end, which [view] carries as closing.
 * now gives the local clock in milliseconds, so tests can pass a simulated one.
 */
class PartyRoom(
    snapshot: PartySnapshot,
    private val transport: PresenceTransport,
    private val scope: CoroutineScope,
    private val now: () -> Long = System::currentTimeMillis,
) {
    val partyId: Long = snapshot.party.id
    val clock = ServerClock()
    private val viewState = MutableStateFlow(
        PartyRoomView(
            party = snapshot.party,
            me = snapshot.me ?: PartyMe(memberId = -1),
            state = snapshot.state,
            members = snapshot.members,
            chat = snapshot.chat.takeLast(CHAT_KEEP),
            closing = snapshot.closing,
        ),
    )
    private val reactionEvents = MutableSharedFlow<PartyReaction>(extraBufferCapacity = REACTION_BUFFER)
    private var jobs: List<Job> = emptyList()
    private var noticeJob: Job? = null
    private var player: PartyPlayer? = null

    /** The sequence number of a playing state whose start lies ahead, which the player waits for paused. */
    private var waitingSeq: Long? = null

    val view: StateFlow<PartyRoomView> = viewState.asStateFlow()

    /** Reactions as they arrive, to float over the picture. */
    val reactions: SharedFlow<PartyReaction> = reactionEvents.asSharedFlow()

    private val queueEvents = MutableSharedFlow<Unit>(extraBufferCapacity = 1)

    /** Fires when the queue changed or the party moved, so an open queue reads it again. */
    val queueChanges: SharedFlow<Unit> = queueEvents.asSharedFlow()

    init {
        clock.seed(snapshot.serverTime, localSeconds())
    }

    val isHost: Boolean get() = viewState.value.me.isHost

    val canControl: Boolean get() = viewState.value.me.canControl && viewState.value.ended == null

    private fun localSeconds(): Double = now() / 1000.0

    /** The party's position now, for a player that is about to start. */
    fun currentPosition(): Double = PartySync.expectedPosition(viewState.value.state, clock.serverNow(localSeconds()))

    /** Seconds until the party ends by its countdown, or null while none runs. */
    fun closingSecondsLeft(): Double? =
        viewState.value.closing?.let { (it.endsAt - clock.serverNow(localSeconds())).coerceAtLeast(0.0) }

    fun start() {
        if (jobs.isNotEmpty()) return
        jobs = listOf(
            scope.launch { transport.messages.collect(::receive) },
            scope.launch { transport.opened.collect { greet() } },
            every(SYNC_TICK_MILLIS) { tick() },
            every(PRESENCE_PING_MILLIS) { send(partyMessage("party_ping")) },
            every(CLOCK_REFRESH_MILLIS) { measureClock() },
            every(HOST_HEARTBEAT_MILLIS) { heartbeat() },
        )
        if (transport.isOpen()) greet()
    }

    fun stop() {
        jobs.forEach { it.cancel() }
        jobs = emptyList()
        noticeJob?.cancel()
        player = null
    }

    /** Keeps the player in step with the party until [detach]. */
    fun attach(target: PartyPlayer) {
        player = target
        applyState(force = true)
    }

    fun detach() {
        player = null
    }

    /** The stream became ready, such as after a load or a new session, so it joins the party's position. */
    fun onPlayerReady() {
        applyState(force = true)
        heartbeat()
    }

    private fun every(millis: Long, action: () -> Unit): Job = scope.launch {
        while (isActive) {
            delay(millis)
            action()
        }
    }

    private fun greet() {
        send(partyMessage("party_hello"))
        scope.launch {
            repeat(CLOCK_BURST) { index ->
                if (index > 0) delay(CLOCK_BURST_GAP_MILLIS)
                measureClock()
            }
        }
    }

    private fun measureClock() {
        send(
            buildJsonObject {
                put("type", "party_clock")
                put("clientTime", localSeconds())
            },
        )
    }

    private fun partyMessage(type: String): JsonObject = buildJsonObject {
        put("type", type)
        put("partyId", partyId)
    }

    private fun send(message: JsonObject): Boolean = transport.send(message)

    private fun showNotice(text: String) {
        viewState.update { it.copy(notice = text) }
        noticeJob?.cancel()
        noticeJob = scope.launch {
            delay(NOTICE_MILLIS)
            viewState.update { it.copy(notice = null) }
        }
    }

    /** Handles one socket message. Messages of other parties are ignored. */
    fun receive(message: JsonObject) {
        val type = (message["type"] as? JsonPrimitive)?.contentOrNull ?: return
        if (type == "party_clock") {
            val sentAt = (message["clientTime"] as? JsonPrimitive)?.doubleOrNull
            val serverTime = (message["serverTime"] as? JsonPrimitive)?.doubleOrNull
            if (sentAt != null && serverTime != null) clock.addSample(sentAt, serverTime, localSeconds())
            return
        }
        if ((message["partyId"] as? JsonPrimitive)?.longOrNull != partyId) return
        when (type) {
            "party_snapshot" -> {
                val snapshot = decode(message, PartySnapshot.serializer()) ?: return
                viewState.update {
                    it.copy(
                        party = snapshot.party,
                        me = snapshot.me ?: it.me,
                        members = snapshot.members,
                        chat = snapshot.chat.takeLast(CHAT_KEEP),
                        closing = snapshot.closing,
                    )
                }
                takeState(snapshot.state)
            }

            "party_closing" -> {
                val serverTime = (message["serverTime"] as? JsonPrimitive)?.doubleOrNull
                if (serverTime != null && !clock.hasSamples()) clock.seed(serverTime, localSeconds())
                // A null closing stops the countdown.
                val closing = decode(message["closing"]?.takeUnless { it is JsonNull }, PartyClosing.serializer())
                viewState.update { it.copy(closing = closing) }
            }

            "party_sync" -> decode(message["state"], PartyState.serializer())?.let(::takeState)

            "party_members" -> decode(message["members"], ListSerializer(PartyMember.serializer()))?.let { members ->
                viewState.update { it.copy(members = members) }
            }

            "party_updated" -> {
                val party = decode(message["party"], PartyInfo.serializer()) ?: return
                val rules = decode(message["rules"], PartyRules.serializer())
                viewState.update { current ->
                    current.copy(
                        party = party.copy(
                            rules = rules ?: current.party.rules,
                            inviteUrl = party.inviteUrl ?: current.party.inviteUrl,
                        ),
                    )
                }
            }

            "party_queue" -> queueEvents.tryEmit(Unit)

            "party_moved" -> {
                queueEvents.tryEmit(Unit)
                // The host moved the party to another item. Its state starts over whatever its
                // sequence number, and the player loads the new item, then joins at its position.
                val party = decode(message["party"], PartyInfo.serializer()) ?: return
                val state = decode(message["state"], PartyState.serializer()) ?: return
                val rules = decode(message["rules"], PartyRules.serializer())
                val serverTime = (message["serverTime"] as? JsonPrimitive)?.doubleOrNull
                if (serverTime != null && !clock.hasSamples()) clock.seed(serverTime, localSeconds())
                viewState.update { current ->
                    current.copy(
                        party = party.copy(rules = rules ?: current.party.rules, inviteUrl = party.inviteUrl ?: current.party.inviteUrl),
                        state = state,
                    )
                }
            }

            "party_chat" -> decode(message["message"], PartyChatMessage.serializer())?.let { line ->
                viewState.update { it.copy(chat = (it.chat + line).takeLast(CHAT_KEEP)) }
            }

            "party_reaction" -> decode(message["reaction"], PartyReaction.serializer())?.let { reactionEvents.tryEmit(it) }

            "party_refused" -> {
                showNotice((message["reason"] as? JsonPrimitive)?.contentOrNull ?: HOST_KEEPS_CONTROLS)
                // The player went its own way, so it goes back to the party.
                applyState(force = true)
            }

            "party_ended", "party_removed" -> {
                val reason = (message["reason"] as? JsonPrimitive)?.contentOrNull ?: "This watch party ended."
                viewState.update { it.copy(ended = reason, closing = null) }
                player?.pause()
            }
        }
    }

    private fun <T> decode(element: JsonElement?, deserializer: DeserializationStrategy<T>): T? {
        if (element == null) return null
        return try {
            KinoraJson.decodeFromJsonElement(deserializer, element)
        } catch (_: SerializationException) {
            null
        } catch (_: IllegalArgumentException) {
            null
        }
    }

    private fun takeState(state: PartyState) {
        val current = viewState.value
        if (state.seq < current.state.seq) return
        viewState.update { it.copy(state = state) }
        if (state.by != current.me.memberId) applyState(force = true)
    }

    /**
     * Brings play or pause in line with the party, and the position when the gap passes the seek
     * threshold. The host only follows changes others made.
     */
    private fun applyState(force: Boolean) {
        val target = player ?: return
        val current = viewState.value
        if (current.ended != null) return
        val state = current.state
        if (holdForStart(target, state)) return
        if (state.paused && !target.paused) {
            target.pause()
        } else if (!state.paused && target.paused) {
            target.play()
        }
        if (!target.ready) return
        val expected = reachable(target, currentPosition())
        val gap = abs(target.position - expected)
        if (force && gap >= PartySync.SEEK_THRESHOLD_SECONDS) {
            target.seekTo(expected)
            setRate(target, state.rate)
            return
        }
        if (isHost) {
            setRate(target, state.rate)
            return
        }
        tick()
    }

    private fun setRate(target: PartyPlayer, rate: Double) {
        if (abs(target.rate - rate) >= RATE_EPSILON) target.setRate(rate)
    }

    /**
     * A playing state may start a moment from now, after the host moved the party, so every
     * player has time to load the new item. Until then the player waits paused at the start
     * position, and it plays once the time comes. Returns true while waiting.
     */
    private fun holdForStart(target: PartyPlayer, state: PartyState): Boolean {
        val waiting = !state.paused && clock.serverNow(localSeconds()) < state.at
        if (waiting) {
            waitingSeq = state.seq
            if (!target.paused) target.pause()
            if (target.ready && abs(target.position - state.position) > PartySync.PAUSED_SEEK_SECONDS) target.seekTo(state.position)
            return true
        }
        val waited = waitingSeq ?: return false
        waitingSeq = null
        if (waited == state.seq) target.play()
        return false
    }

    /**
     * The party position as far as this item reaches. A party past the item's end, such as
     * while the host moves on, holds the player just before its end instead of seeking there
     * again on every tick.
     */
    private fun reachable(target: PartyPlayer, expected: Double): Double {
        val duration = target.duration?.takeIf { it > 0 } ?: return expected
        return expected.coerceAtMost((duration - END_MARGIN_SECONDS).coerceAtLeast(0.0))
    }

    /** The follower's drift correction. Public for tests. */
    fun tick() {
        val target = player ?: return
        val current = viewState.value
        if (current.ended != null || holdForStart(target, current.state)) return
        if (isHost || !target.ready || !target.steady) return
        val expected = reachable(target, currentPosition())
        val correction = PartySync.correctionFor(target.position, expected, current.state.paused, current.state.rate)
        if (correction is Correction.Seek) target.seekTo(correction.position)
        setRate(target, correction.rate)
    }

    private fun heartbeat() {
        val target = player ?: return
        if (!isHost || viewState.value.ended != null || !target.ready || waitingSeq != null) return
        sendState(REASON_HEARTBEAT)
    }

    /**
     * The viewer played, paused or seeked on this TV, already applied to the player. reason is
     * play, pause or seek. A viewer who may not steer gets a notice and is put back in step.
     */
    fun userAction(reason: String) {
        if (player == null) return
        if (viewState.value.ended != null) return
        if (!canControl) {
            showNotice(HOST_KEEPS_CONTROLS)
            applyState(force = true)
            return
        }
        sendState(reason)
    }

    private fun sendState(reason: String) {
        val target = player ?: return
        val current = viewState.value
        val paused = target.paused
        val position = target.position.coerceAtLeast(0.0)
        if (reason != REASON_HEARTBEAT) {
            // Followed at once, before the server's answer replaces it.
            viewState.update {
                it.copy(
                    state = it.state.copy(paused = paused, position = position, at = clock.serverNow(localSeconds()), by = it.me.memberId),
                )
            }
        }
        send(
            buildJsonObject {
                put("type", "party_state")
                put("partyId", partyId)
                put("paused", paused)
                put("position", position)
                put("rate", if (isHost) target.rate else current.state.rate)
                put("reason", reason)
            },
        )
    }

    /** Sends a chat line. False for a blank line, once the party ended, or while the socket is closed. */
    fun sendChat(text: String): Boolean {
        val trimmed = text.trim()
        if (trimmed.isEmpty() || viewState.value.ended != null) return false
        return send(
            buildJsonObject {
                put("type", "party_chat")
                put("partyId", partyId)
                put("text", trimmed.take(CHAT_MAX_LENGTH))
            },
        )
    }

    /** Answers the question whether anyone is still watching. False once the party ended or while the socket is closed. */
    fun sendHere(): Boolean {
        if (viewState.value.ended != null) return false
        return send(partyMessage("party_here"))
    }

    /**
     * The player reached the end of an item. Reports it when this viewer may steer and the item
     * is the one the party plays, so a stream that ends just as the party moved on never moves
     * it again. The server moves the party to what plays next or starts the countdown to its end.
     */
    fun itemFinished(mediaType: String, mediaId: Long): Boolean {
        val party = viewState.value.party
        if (!canControl || party.mediaType != mediaType || party.mediaId != mediaId) return false
        return send(
            buildJsonObject {
                put("type", "party_finished")
                put("partyId", partyId)
                put("mediaType", party.mediaType)
                put("mediaId", party.mediaId)
            },
        )
    }

    /** Sends a reaction at the player's position. False once the party ended or while the socket is closed. */
    fun sendReaction(kind: String): Boolean {
        if (viewState.value.ended != null) return false
        val position = player?.position ?: currentPosition()
        return send(
            buildJsonObject {
                put("type", "party_reaction")
                put("partyId", partyId)
                put("kind", kind)
                put("position", if (position.isFinite()) position.coerceAtLeast(0.0) else 0.0)
            },
        )
    }

    companion object {
        const val HOST_HEARTBEAT_MILLIS = 5_000L
        const val SYNC_TICK_MILLIS = 500L
        const val PRESENCE_PING_MILLIS = 15_000L
        const val CLOCK_REFRESH_MILLIS = 30_000L
        const val NOTICE_MILLIS = 4_000L
        const val REASON_PLAY = "play"
        const val REASON_PAUSE = "pause"
        const val REASON_SEEK = "seek"
        const val HOST_KEEPS_CONTROLS = "The host keeps the controls."
        private const val REASON_HEARTBEAT = "heartbeat"
        private const val CLOCK_BURST = 5
        private const val CLOCK_BURST_GAP_MILLIS = 250L
        private const val CHAT_KEEP = 200

        /** The longest chat line, the limit of the web chat field. */
        const val CHAT_MAX_LENGTH = 500
        private const val REACTION_BUFFER = 32
        private const val RATE_EPSILON = 0.0005

        /** How far before the item's end a party past it holds the player. */
        const val END_MARGIN_SECONDS = 0.5
    }
}
