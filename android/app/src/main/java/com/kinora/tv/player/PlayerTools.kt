package com.kinora.tv.player

import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.model.InvitableUser
import com.kinora.tv.core.model.PartyCreateRequest
import com.kinora.tv.core.model.PartyInfo
import com.kinora.tv.core.model.PartyInviteLink
import com.kinora.tv.core.model.PartyJoinEntry
import com.kinora.tv.core.model.PartyMember
import com.kinora.tv.core.model.PartyQueueView
import com.kinora.tv.core.model.PartySnapshot
import com.kinora.tv.core.model.PlaybackSubtitleTrack
import com.kinora.tv.core.model.StoredReaction
import com.kinora.tv.core.model.SubtitleSearchResult
import com.kinora.tv.core.party.PartyApi
import com.kinora.tv.core.playback.OffsetTarget
import com.kinora.tv.core.playback.PlaybackApi
import com.kinora.tv.core.playback.SubtitleSyncJob
import com.kinora.tv.core.playback.SyncState
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import java.io.IOException
import java.util.Locale

/** The server's own message of a failed call, else the fallback, the way the web player's apiErrorMessage reads errors. */
fun messageOf(error: IOException, fallback: String): String = (error as? ApiException)?.detail?.takeIf { it.isNotBlank() } ?: fallback

/**
 * The online subtitle search page. results is empty while loading, downloading names the
 * result being saved, and downloaded holds the results already added to the session.
 */
data class SubtitleSearchState(
    val language: String,
    val loading: Boolean = true,
    val results: List<SubtitleSearchResult> = emptyList(),
    val error: String? = null,
    val downloading: String? = null,
    val downloaded: Set<String> = emptySet(),
    val downloadError: String? = null,
)

/** The sync page, the running or finished job and an error from starting or following it. */
data class SubtitleSyncState(val job: SubtitleSyncJob? = null, val error: String? = null) {
    val running: Boolean get() = job?.state == SyncState.RUNNING
}

/**
 * Finds subtitles from the online providers and aligns a text subtitle to the audio, the
 * search panel and the sync tab of the web player. A downloaded or aligned track goes to
 * onTrack, which adds it to the session and shows it.
 */
class SubtitleTools(private val api: PlaybackApi, private val scope: CoroutineScope, private val onTrack: (PlaybackSubtitleTrack) -> Unit) {
    private val searchState = MutableStateFlow<SubtitleSearchState?>(null)
    private val syncState = MutableStateFlow(SubtitleSyncState())
    private var searchJob: Job? = null
    private var syncJob: Job? = null
    private var handedOver: String? = null

    val search: StateFlow<SubtitleSearchState?> = searchState.asStateFlow()
    val sync: StateFlow<SubtitleSyncState> = syncState.asStateFlow()

    /** Searches the providers for the item in one language, keeping the results already added. */
    fun search(mediaType: String, mediaId: Long, language: String) {
        val kept = searchState.value?.downloaded.orEmpty()
        searchState.value = SubtitleSearchState(language, downloaded = kept)
        searchJob?.cancel()
        searchJob = scope.launch {
            val next = try {
                SubtitleSearchState(language, loading = false, results = api.searchSubtitles(mediaType, mediaId, language), downloaded = kept)
            } catch (error: IOException) {
                SubtitleSearchState(language, loading = false, error = messageOf(error, "The subtitle search did not answer."), downloaded = kept)
            }
            if (searchState.value?.language == language) searchState.value = next
        }
    }

    /** Saves a result next to the file. The live session gains the track with its stream links. */
    fun download(mediaType: String, mediaId: Long, result: SubtitleSearchResult, playSessionId: String?) {
        val current = searchState.value ?: return
        if (current.downloading != null || result.id in current.downloaded) return
        searchState.value = current.copy(downloading = result.id, downloadError = null)
        scope.launch {
            try {
                val track = api.downloadSubtitle(mediaType, mediaId, result.id, playSessionId)
                // The track joins the session before the result reads as added.
                onTrack(track)
                searchState.update { it?.copy(downloading = null, downloaded = it.downloaded + result.id) }
            } catch (error: IOException) {
                searchState.update { it?.copy(downloading = null, downloadError = messageOf(error, "The subtitle could not be downloaded.")) }
            }
        }
    }

    /** Queues an alignment of the text track to the audio and follows it until it finishes. */
    fun startSync(mediaType: String, target: OffsetTarget, track: Int) {
        if (syncState.value.running) return
        if (mediaType == "extra") {
            syncState.value = SubtitleSyncState(error = "Sync is available for movies and episodes.")
            return
        }
        syncState.value = SubtitleSyncState()
        syncJob?.cancel()
        syncJob = scope.launch {
            var job = try {
                SubtitleSyncJob.of(api.startSubtitleSync(target, track), "")
            } catch (error: IOException) {
                syncState.value = SubtitleSyncState(error = messageOf(error, "The sync could not start."))
                return@launch
            }
            if (job.state == SyncState.RUNNING && job.taskId.isEmpty()) {
                syncState.value = SubtitleSyncState(error = "The server gave no sync task.")
                return@launch
            }
            apply(job)
            while (job.state == SyncState.RUNNING) {
                delay(SYNC_POLL_MILLIS)
                job = try {
                    SubtitleSyncJob.of(api.subtitleSyncStatus(job.taskId), job.taskId)
                } catch (error: IOException) {
                    syncState.value = SubtitleSyncState(error = messageOf(error, "The sync status could not be read."))
                    return@launch
                }
                apply(job)
            }
        }
    }

    /** A finished job hands its track over once, before the state marks it done. */
    private fun apply(job: SubtitleSyncJob) {
        val track = job.track
        if (job.state == SyncState.DONE && track != null && handedOver != job.taskId) {
            handedOver = job.taskId
            onTrack(track)
        }
        syncState.value = SubtitleSyncState(job)
    }

    /** Another item started, so the search and the sync of the last one are dropped. */
    fun reset() {
        searchJob?.cancel()
        syncJob?.cancel()
        searchState.value = null
        syncState.value = SubtitleSyncState()
    }

    fun closeSearch() {
        searchJob?.cancel()
        searchState.value = null
    }

    companion object {
        const val SYNC_POLL_MILLIS = 1000L
    }
}

/** Languages the subtitle search offers, two letter codes with English names, sorted by name. */
object SubtitleLanguages {
    val options: List<Pair<String, String>> by lazy {
        Locale.getISOLanguages()
            .map { code -> code to Locale.forLanguageTag(code).getDisplayLanguage(Locale.ENGLISH) }
            .filter { (code, name) -> name.isNotBlank() && name != code }
            .sortedBy { it.second }
    }

    fun name(code: String): String = options.firstOrNull { it.first == code }?.second ?: code

    /** A two letter code for the search from a two or three letter file code, English when there is none. */
    fun searchCode(code: String?): String {
        val lower = code?.lowercase()?.takeIf { it.isNotBlank() } ?: return DEFAULT
        if (lower.length == 2 && options.any { it.first == lower }) return lower
        return options.firstOrNull { (twoLetter, _) ->
            runCatching { Locale.forLanguageTag(twoLetter).isO3Language }.getOrNull() == lower
        }?.first ?: BIBLIOGRAPHIC[lower] ?: DEFAULT
    }

    private const val DEFAULT = "en"

    // The bibliographic codes some files carry where Locale knows only the terminology code.
    private val BIBLIOGRAPHIC = mapOf(
        "fre" to "fr", "ger" to "de", "dut" to "nl", "chi" to "zh", "cze" to "cs", "gre" to "el", "per" to "fa", "rum" to "ro",
        "slo" to "sk", "alb" to "sq", "arm" to "hy", "baq" to "eu", "bur" to "my", "geo" to "ka", "ice" to "is", "mac" to "mk",
        "mao" to "mi", "may" to "ms", "tib" to "bo", "wel" to "cy",
    )
}

/**
 * Reactions from earlier parties replayed as playback passes them, the web player's solo replay.
 * A step of more than REPLAY_JUMP_SECONDS is a seek, which skips the reactions in between.
 */
object ReactionReplay {
    const val REPLAY_JUMP_SECONDS = 2.0

    fun due(reactions: List<StoredReaction>, last: Double, current: Double): List<StoredReaction> {
        val jump = current - last
        if (jump <= 0 || jump > REPLAY_JUMP_SECONDS) return emptyList()
        return reactions.filter { it.position > last && it.position <= current }
    }
}

/** The host's choices for queueing the episodes that follow, the same as the web queue tab. */
enum class EpisodeChoice(val label: String, val scope: String?, val count: Int?) {
    Next("The next episode", null, 1),
    NextThree("The next 3 episodes", null, 3),
    Season("The rest of the season", "season", null),
    Series("The rest of the show", "series", null),
}

/**
 * The queue, people and host pages of a watch party. busy is true while a change runs, error
 * holds the last failure, removing names the member the remove page asks about and entry the
 * queued entry whose page is open.
 */
data class PartyPanelState(
    val queue: PartyQueueView? = null,
    val queueLoading: Boolean = false,
    val episodeChoice: EpisodeChoice = EpisodeChoice.Season,
    val busy: Boolean = false,
    val error: String? = null,
    val inviteLink: PartyInviteLink? = null,
    val invitable: List<InvitableUser>? = null,
    val joins: List<PartyJoinEntry>? = null,
    val removing: PartyMember? = null,
    val entry: Long? = null,
)

/** The member and host calls of a party beside the player's sync, each followed by a fresh read of the queue. */
class PartyTools(private val api: PartyApi, private val scope: CoroutineScope, private val partyId: () -> Long?) {
    private val state = MutableStateFlow(PartyPanelState())
    private var loadSeq = 0

    val panel: StateFlow<PartyPanelState> = state.asStateFlow()

    fun loadQueue() {
        val id = partyId() ?: return
        val seq = ++loadSeq
        state.update { it.copy(queueLoading = it.queue == null) }
        scope.launch {
            try {
                val queue = api.queue(id)
                if (seq == loadSeq) state.update { it.copy(queue = queue, queueLoading = false) }
            } catch (error: IOException) {
                if (seq == loadSeq) state.update { it.copy(queueLoading = false, error = failure(error)) }
            }
        }
    }

    fun setEpisodeChoice(choice: EpisodeChoice) = state.update { it.copy(episodeChoice = choice) }

    fun playQueued(itemId: Long) = change { api.playQueued(it, itemId) }

    fun removeQueued(itemId: Long) = change { api.removeQueued(it, itemId) }

    fun clearQueue() = change { api.clearQueue(it) }

    fun playNext() = change { api.playNext(it) }

    fun queueEpisodes() {
        val choice = state.value.episodeChoice
        change { api.queueEpisodes(it, choice.scope, choice.count) }
    }

    /** Moves a queued entry one place up or down, by -1 or 1. */
    fun moveQueued(itemId: Long, by: Int) {
        val ids = state.value.queue?.queue?.map { it.id }?.toMutableList() ?: return
        val from = ids.indexOf(itemId)
        val to = from + by
        if (from < 0 || to !in ids.indices) return
        ids.add(to, ids.removeAt(from))
        change { api.orderQueue(it, ids) }
    }

    /**
     * Changes the party's rules, such as {"locked": true}. The party's own update message brings
     * the new rules. then runs once the change was saved.
     */
    fun update(fields: JsonObject, then: () -> Unit = {}) = change(reloadQueue = false, then = then) { api.update(it, fields) }

    /** Ends the party for everyone. then runs once it ended. */
    fun end(then: () -> Unit = {}) = change(reloadQueue = false, then = then) { api.end(it) }

    fun removeMember(memberId: Long) = change(reloadQueue = false) { api.removeMember(it, memberId) }

    fun loadInviteLink() = read { id -> state.update { it.copy(inviteLink = api.inviteLink(id)) } }

    fun replaceInviteLink() = read { id -> state.update { it.copy(inviteLink = api.replaceInviteLink(id)) } }

    fun loadInvitable() = read { id -> state.update { it.copy(invitable = api.invitable(id)) } }

    fun loadJoins() = read { id -> state.update { it.copy(joins = api.joins(id)) } }

    fun invite(userId: Long) = read { id ->
        api.invite(id, listOf(userId))
        state.update { current -> current.copy(invitable = current.invitable?.map { if (it.id == userId) it.copy(invited = true) else it }) }
    }

    fun clearError() = state.update { it.copy(error = null) }

    fun askRemove(member: PartyMember) = state.update { it.copy(removing = member) }

    fun pickEntry(itemId: Long) = state.update { it.copy(entry = itemId) }

    private fun change(reloadQueue: Boolean = true, then: () -> Unit = {}, action: suspend (Long) -> Unit) {
        val id = partyId() ?: return
        if (state.value.busy) return
        state.update { it.copy(busy = true, error = null) }
        scope.launch {
            try {
                action(id)
                state.update { it.copy(busy = false) }
                then()
                if (reloadQueue) loadQueue()
            } catch (error: IOException) {
                state.update { it.copy(busy = false, error = failure(error)) }
            }
        }
    }

    private fun read(action: suspend (Long) -> Unit) {
        val id = partyId() ?: return
        scope.launch {
            try {
                action(id)
            } catch (error: IOException) {
                state.update { it.copy(error = failure(error)) }
            }
        }
    }

    private fun failure(error: IOException) = messageOf(error, "That did not work. Try again.")
}

/**
 * The party's quality as the server names it, a height from [HEIGHTS] as text or null for the
 * file's own, and the height caps of the TV's quality menu it matches. Everyone else in a party
 * plays at most the host's quality.
 */
object PartyQuality {
    val HEIGHTS = listOf(480, 720, 1080, 1440, 2160)

    /** The height cap a party quality sets, null for none. */
    fun height(value: String?): Int? = value?.toIntOrNull()?.takeIf { it in HEIGHTS }

    /** The party quality that lets a stream of this height through, the smallest at or above it. Null for the file's own. */
    fun valueFor(height: Int?): String? = height?.let { wanted -> HEIGHTS.firstOrNull { it >= wanted }?.toString() }

    /** Whether a stream capped at height fits under the party's cap. A null height is the file's own, which fits only without a cap. */
    fun allows(partyCap: Int?, height: Int?): Boolean = partyCap == null || (height != null && height <= partyCap)

    /**
     * The cap a viewer other than the host plays once the party's cap is partyCap. A viewer who
     * never picked their own follows the party, and one above the party's cap comes down to it.
     */
    fun follow(partyCap: Int?, current: Int?, pickedOwn: Boolean): Int? = when {
        !pickedOwn -> partyCap
        allows(partyCap, current) -> current
        else -> partyCap
    }
}

/**
 * The host's choices for a new watch party, the web start dialog's defaults. endWhenHostLeaves
 * ends the party soon after the host's player is gone, and queueChoice null queues nothing.
 * hosted lists the parties this account already hosts, queuedIn the one this item was queued in.
 */
data class PartyStartState(
    val allowGuests: Boolean = true,
    val guestControl: Boolean = false,
    val endWhenHostLeaves: Boolean = true,
    val pin: String = "",
    val queueChoice: EpisodeChoice? = null,
    val starting: Boolean = false,
    val error: String? = null,
    val hosted: List<PartyInfo> = emptyList(),
    val queuedIn: Long? = null,
) {
    /** The request that starts the party of an item at the host's position and quality, null for the file's own. */
    fun request(mediaType: String, mediaId: Long, position: Double, quality: String?) = PartyCreateRequest(
        mediaType = mediaType,
        mediaId = mediaId,
        allowGuests = allowGuests,
        guestControl = guestControl,
        quality = quality,
        endWhenHostLeaves = endWhenHostLeaves,
        pin = pin.ifEmpty { null },
        position = position,
        queueEpisodes = queueChoice?.scope,
        queueCount = queueChoice?.count,
    )
}

/**
 * Starts a watch party from the player, the web PartyStartDialog. A host who already runs a
 * party may play the item there or add it to its queue instead. onStarted receives the party
 * the player switches into.
 */
class PartyStarter(private val api: PartyApi, private val scope: CoroutineScope, private val onStarted: (PartySnapshot) -> Unit) {
    private val state = MutableStateFlow(PartyStartState())
    private var hostedJob: Job? = null

    val start: StateFlow<PartyStartState> = state.asStateFlow()

    /** Fresh choices each time the dialog opens, and the parties this account hosts. */
    fun open() {
        state.value = PartyStartState()
        hostedJob?.cancel()
        hostedJob = scope.launch {
            try {
                val hosted = api.list().parties.filter { it.isHost }
                state.update { it.copy(hosted = hosted) }
            } catch (_: IOException) {
                // The dialog still starts a new party without the list.
            }
        }
    }

    fun change(transform: (PartyStartState) -> PartyStartState) = state.update { transform(it).copy(error = null) }

    fun begin(mediaType: String, mediaId: Long, position: Double, quality: String?) {
        val current = state.value
        if (current.starting || (current.pin.isNotEmpty() && !isValidPartyPin(current.pin))) return
        run("The watch party could not start.") { onStarted(api.create(current.request(mediaType, mediaId, position, quality))) }
    }

    fun playIn(partyId: Long, mediaType: String, mediaId: Long) =
        run("The party could not move here.") { onStarted(api.move(partyId, mediaType, mediaId)) }

    fun addTo(partyId: Long, mediaType: String, mediaId: Long) = run("This could not be queued.") {
        api.queueItems(partyId, listOf(mediaType to mediaId))
        state.update { it.copy(queuedIn = partyId) }
    }

    private fun run(fallback: String, action: suspend () -> Unit) {
        if (state.value.starting) return
        state.update { it.copy(starting = true, error = null) }
        scope.launch {
            try {
                action()
                state.update { it.copy(starting = false) }
            } catch (error: IOException) {
                state.update { it.copy(starting = false, error = messageOf(error, fallback)) }
            }
        }
    }
}
