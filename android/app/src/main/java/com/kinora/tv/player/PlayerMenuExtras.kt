package com.kinora.tv.player

import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.core.model.PartyItemCard
import com.kinora.tv.core.model.PartyMember
import com.kinora.tv.core.model.PartyQueueView
import com.kinora.tv.core.model.PlaybackVersion
import com.kinora.tv.core.model.SubtitleSearchResult
import com.kinora.tv.core.playback.SyncState
import com.kinora.tv.ui.components.WatchDates
import com.kinora.tv.ui.icons.LucideIcons
import kotlin.math.roundToInt
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** The name a version shows in the menu, the server's label or its picture and edition. */
fun versionLabel(version: PlaybackVersion): String = version.label.ifEmpty {
    listOfNotNull(version.resolution, version.hdr, version.edition).joinToString(" · ").ifEmpty { "Version ${version.fileId}" }
}

/** The text track showing, which the sync aligns, when it is one the server can align. */
private fun syncableTrack(state: PlayerUiState) =
    state.session?.subtitleTracks?.firstOrNull { it.index == state.textSubtitleIndex && it.textUrl != null }

private fun canSearch(state: PlayerUiState) = state.session?.media?.mediaType.let { it != null && it != MediaTypes.EXTRA && it != MediaTypes.TRACK }

/** The sentence under the sync rows for a job that runs or finished. */
fun syncStatus(sync: SubtitleSyncState): String? {
    val job = sync.job
    return when {
        sync.error != null -> sync.error
        job == null -> null
        job.state == SyncState.FAILED -> job.error ?: "The sync did not finish."
        job.state == SyncState.DONE -> "Synced. The new track is showing."
        else -> job.progress?.let { "Matching the subtitles to the audio, ${(it * PERCENT).roundToInt()}%" }
            ?: "Matching the subtitles to the audio"
    }
}

/** The rows the subtitles page adds for aligning to the audio and the online search. */
fun subtitleToolItems(state: PlayerUiState, viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> = buildList {
    if (syncableTrack(state) != null && canSearch(state)) {
        add(
            MenuItem("Sync to audio", syncStatus(state.subtitleSync) ?: "Match to the audio", PlayerIcons.AudioWaveform, chevron = true) {
                open(MenuPage.SUBTITLE_SYNC)
            },
        )
    }
    if (canSearch(state)) {
        add(
            MenuItem("Search online", "Find subtitles from the online providers", LucideIcons.Search, chevron = true) {
                if (state.subtitleSearch == null) viewModel.searchSubtitles(null)
                open(MenuPage.SUBTITLE_SEARCH)
            },
        )
    }
}

/** The sync page, the start row and how far the job is. */
fun syncItems(state: PlayerUiState, viewModel: PlayerMenuActions): List<MenuItem> = buildList {
    val track = syncableTrack(state)
    val sync = state.subtitleSync
    add(MenuItem("Match to the audio", "Moves every line of the text subtitle so it starts with the speech", heading = true))
    if (track == null) {
        add(MenuItem("Pick a text subtitle to sync it", heading = true))
    } else if (sync.running) {
        add(MenuItem("Syncing", syncStatus(sync), PlayerIcons.AudioWaveform) {})
    } else {
        add(MenuItem("Sync to audio", icon = PlayerIcons.AudioWaveform) { viewModel.syncSubtitle() })
    }
    if (!sync.running) syncStatus(sync)?.let { add(MenuItem(it, heading = true)) }
}

private fun scoreLabel(score: Double): String = if (score % 1.0 == 0.0) score.toLong().toString() else score.toString()

/** What a search result shows under its release name. */
fun resultDetail(result: SubtitleSearchResult, added: Boolean): String = listOfNotNull(
    "Added".takeIf { added },
    result.provider,
    "Matches this release".takeIf { result.matchesRelease },
    "Forced".takeIf { result.forced },
    "SDH".takeIf { result.hearingImpaired },
    result.score?.let { "Score ${scoreLabel(it)}" },
).joinToString(" · ")

/** The online search page, the language and then the results to download. */
fun searchItems(state: PlayerUiState, viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> = buildList {
    val search = state.subtitleSearch
    val language = search?.language ?: SubtitleLanguages.searchCode(null)
    add(MenuItem("Language", SubtitleLanguages.name(language), LucideIcons.Type, chevron = true) { open(MenuPage.SUBTITLE_LANGUAGE) })
    when {
        search == null || search.loading -> add(MenuItem("Searching the subtitle providers", heading = true))
        search.error != null -> add(MenuItem(search.error, heading = true))
        search.results.isEmpty() -> add(MenuItem("No subtitles found in ${SubtitleLanguages.name(language)}.", heading = true))
        else -> search.results.forEach { result ->
            val added = result.id in search.downloaded
            val icon = when {
                added -> LucideIcons.Check
                search.downloading == result.id -> LucideIcons.LoaderCircle
                else -> LucideIcons.Download
            }
            add(MenuItem(result.releaseName ?: "Unnamed release", resultDetail(result, added), icon) { viewModel.downloadSubtitle(result) })
        }
    }
    search?.downloadError?.let { add(MenuItem(it, heading = true)) }
}

/** Every language the search offers. Choosing one searches again and goes back to the results. */
fun languageItems(state: PlayerUiState, viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> {
    val current = state.subtitleSearch?.language
    return SubtitleLanguages.options.map { (code, name) ->
        MenuItem(name, selected = code == current) {
            viewModel.searchSubtitles(code)
            open(MenuPage.SUBTITLE_SEARCH)
        }
    }
}

// Watch party pages

/** What the queue row of the party page says, such as 2 queued or the title up next. */
fun queueSummary(queue: PartyQueueView): String {
    val count = queue.queue.size
    return when {
        count == 1 -> "1 queued"
        count > 1 -> "$count queued"
        else -> queue.upNext?.title?.let { "Up next: $it" } ?: "Nothing queued"
    }
}

private fun cardTitle(card: PartyItemCard?) = card?.title ?: "A title that is no longer available"

private fun memberDetail(member: PartyMember, me: Boolean): String = listOfNotNull(
    if (member.watching) "Watching" else "Not watching",
    when {
        member.kind == PartyMember.KIND_HOST -> "Host"
        member.kind == PartyMember.KIND_GUEST -> "Guest"
        !member.joined -> "Invited"
        else -> null
    },
    "You".takeIf { me },
).joinToString(" · ")

/** The people in the party. The host removes members and invites accounts from here. */
fun peopleItems(state: PlayerUiState, viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> = buildList {
    val view = state.party ?: return@buildList
    val host = view.me.isHost && view.ended == null
    view.members.forEach { member ->
        val detail = memberDetail(member, member.id == view.me.memberId)
        if (host && member.kind != PartyMember.KIND_HOST) {
            add(
                MenuItem(member.name, detail, PlayerIcons.UserMinus) {
                    viewModel.askRemoveMember(member)
                    open(MenuPage.PARTY_REMOVE)
                },
            )
        } else {
            add(MenuItem(member.name, detail, heading = true))
        }
    }
    state.partyPanel.error?.let { add(MenuItem(it, heading = true)) }
    if (host) {
        add(MenuItem("Invite people with accounts", icon = PlayerIcons.UserPlus, chevron = true) { open(MenuPage.PARTY_INVITE) })
    }
}

/** Asks before a member is removed, the web confirm dialog. */
fun removeItems(state: PlayerUiState, viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> = buildList {
    val member = state.partyPanel.removing ?: return@buildList
    add(MenuItem("${member.name} leaves the party at once and cannot come back with the same link.", heading = true))
    add(
        MenuItem("Remove", icon = PlayerIcons.UserMinus) {
            viewModel.removeMember(member.id)
            open(MenuPage.PARTY_PEOPLE)
        },
    )
    add(MenuItem("Cancel", icon = LucideIcons.X) { open(MenuPage.PARTY_PEOPLE) })
}

/** Accounts the host can invite. An invited account joins even while the party is locked. */
fun inviteItems(state: PlayerUiState, viewModel: PlayerMenuActions): List<MenuItem> = buildList {
    add(MenuItem("Invited people get a notice and can join even while the party is locked or has a PIN.", heading = true))
    val users = state.partyPanel.invitable
    when {
        users == null -> add(MenuItem(state.partyPanel.error ?: "Loading", heading = true))
        users.isEmpty() -> add(MenuItem("There is nobody else to invite.", heading = true))
        else -> users.forEach { user ->
            when {
                user.joined -> add(MenuItem(user.username, "In the party", heading = true))
                user.invited -> add(MenuItem(user.username, "Invited", heading = true))
                else -> add(MenuItem(user.username, "Invite", PlayerIcons.UserPlus) { viewModel.invite(user.id) })
            }
        }
    }
    if (users != null) state.partyPanel.error?.let { add(MenuItem(it, heading = true)) }
}

private fun isEpisode(mediaType: String?) = mediaType == MediaTypes.EPISODE || mediaType == MediaTypes.ANIME_EPISODE

/** The party's queue, the web queue tab. The host picks an entry to play it, move it or take it out. */
fun queueItems(state: PlayerUiState, viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> = buildList {
    val view = state.party ?: return@buildList
    val panel = state.partyPanel
    val queue = panel.queue
    val host = view.me.isHost
    val ended = view.ended != null
    add(MenuItem("Playing now", view.party.title, heading = true))
    if (queue == null) {
        add(MenuItem(panel.error ?: "Loading", heading = true))
        return@buildList
    }
    add(MenuItem("Up next", heading = true))
    val entries = queue.queue
    if (entries.isEmpty()) {
        val next = queue.upNext
        add(MenuItem(next?.title ?: "Nothing queued.", next?.subtitle, heading = true))
    }
    entries.forEach { entry ->
        val card = entry.item
        if (host) {
            add(
                MenuItem(cardTitle(card), card?.subtitle, PlayerIcons.ListVideo, chevron = true) {
                    viewModel.pickQueueEntry(entry.id)
                    open(MenuPage.PARTY_QUEUE_ENTRY)
                },
            )
        } else {
            add(MenuItem(cardTitle(card), card?.subtitle, heading = true))
        }
    }
    if (host && !ended) {
        if (queue.upNext != null) add(MenuItem("Play the next one now", icon = PlayerIcons.SkipForward) { viewModel.playPartyNext() })
        val lastType = entries.lastOrNull()?.mediaType ?: view.party.mediaType
        if (isEpisode(lastType)) {
            add(MenuItem("Episodes to queue", panel.episodeChoice.label, LucideIcons.SlidersHorizontal, chevron = true) {
                open(MenuPage.PARTY_EPISODES)
            })
            add(MenuItem("Queue these episodes", panel.episodeChoice.label, PlayerIcons.ListPlus) { viewModel.queueEpisodes() })
        }
        if (entries.isNotEmpty()) add(MenuItem("Clear the queue", icon = LucideIcons.Trash2) { viewModel.clearPartyQueue() })
        add(
            MenuItem(
                "To play another title, open it and choose Watch party, then play it in this party or add it to the queue.",
                heading = true,
            ),
        )
    }
    panel.error?.let { add(MenuItem(it, heading = true)) }
}

/** What the host can do with one queued entry. */
fun queueEntryItems(state: PlayerUiState, viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> = buildList {
    val entries = state.partyPanel.queue?.queue.orEmpty()
    val position = entries.indexOfFirst { it.id == state.partyPanel.entry }
    val entry = entries.getOrNull(position) ?: return@buildList
    add(MenuItem(cardTitle(entry.item), entry.item?.subtitle, heading = true))
    if (state.party?.ended == null) {
        add(
            MenuItem("Play now", icon = LucideIcons.Play) {
                viewModel.playQueued(entry.id)
                open(MenuPage.PARTY_QUEUE)
            },
        )
    }
    if (position > 0) add(MenuItem("Move up", icon = PlayerIcons.ArrowUp) { viewModel.moveQueued(entry.id, -1) })
    if (position < entries.size - 1) add(MenuItem("Move down", icon = PlayerIcons.ArrowDown) { viewModel.moveQueued(entry.id, 1) })
    add(
        MenuItem("Remove", icon = LucideIcons.X) {
            viewModel.removeQueued(entry.id)
            open(MenuPage.PARTY_QUEUE)
        },
    )
}

fun episodeChoiceItems(state: PlayerUiState, viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> =
    EpisodeChoice.entries.map { choice ->
        MenuItem(choice.label, selected = choice == state.partyPanel.episodeChoice) {
            viewModel.setEpisodeChoice(choice)
            open(MenuPage.PARTY_QUEUE)
        }
    }

/** Guest limits a host can pick, the same steps as the web party settings, null for any number of guests. */
val GUEST_COUNTS: List<Int?> = listOf(null, 1, 2, 4, 8, 12, 20, 50)

private fun guestCountLabel(count: Int?) = when (count) {
    null -> "Any number of guests"
    1 -> "1 guest"
    else -> "$count guests"
}

/** One answer to what happens to the party once the host leaves, the value of endWhenHostLeaves it sets. */
data class LeaveChoice(val endWhenHostLeaves: Boolean, val label: String, val detail: String)

val LEAVE_CHOICES = listOf(
    LeaveChoice(true, "End the party", "It ends soon after you close the player or lose the connection"),
    LeaveChoice(false, "Keep it running", "Everyone keeps watching after you leave"),
)

fun leaveLabel(endWhenHostLeaves: Boolean): String = LEAVE_CHOICES.first { it.endWhenHostLeaves == endWhenHostLeaves }.label

/** The labels of the join log outcomes. */
val JOIN_OUTCOMES = mapOf(
    "joined" to "Joined",
    "rejoined" to "Joined again",
    "bad_pin" to "Wrong PIN",
    "locked" to "Party locked",
    "full" to "No room",
    "ended" to "Party over",
    "no_guests" to "Guests off",
    "rate_limited" to "Too many tries",
    "not_allowed" to "Removed earlier",
)

/** The local time of a server timestamp, such as 21:30. */
fun clockLabel(iso: String?): String? = WatchDates.instant(iso)?.let { WatchDates.formatInstant(it, "HH:mm") }

private fun field(name: String, value: Boolean) = JsonObject(mapOf(name to JsonPrimitive(value)))

/** The host's party settings, the web Party tab. */
fun hostItems(state: PlayerUiState, viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> = buildList {
    val view = state.party ?: return@buildList
    val party = view.party
    val rules = party.rules
    val panel = state.partyPanel
    add(MenuItem("Guest link", panel.inviteLink?.inviteUrl?.ifEmpty { null } ?: party.inviteUrl ?: "Loading", heading = true))
    if (panel.inviteLink?.qrCode != null) {
        add(MenuItem("Show QR code", "Scan it with a phone to open the guest link", LucideIcons.Share2, chevron = true) { open(MenuPage.PARTY_QR) })
    }
    add(MenuItem("New link", "Earlier links stop working. Guests already in stay.", LucideIcons.RefreshCw) { viewModel.replaceInviteLink() })
    if (rules != null) {
        add(MenuItem("Guests", heading = true))
        add(
            MenuItem("Guests without accounts", "Turning this off sends every guest out at once.", LucideIcons.Users, selected = rules.allowGuests) {
                viewModel.updateParty(field("allowGuests", !rules.allowGuests))
            },
        )
        add(
            MenuItem("Guests may pause and seek", icon = LucideIcons.Play, selected = rules.guestControl) {
                viewModel.updateParty(field("guestControl", !rules.guestControl))
            },
        )
        add(MenuItem("Most guests", guestCountLabel(rules.maxGuests), LucideIcons.Users, chevron = true) { open(MenuPage.PARTY_GUEST_COUNT) })
        add(MenuItem("Access", heading = true))
        add(
            MenuItem("Lock the party", "Nobody new can join. Invited people still can.", LucideIcons.Lock, selected = rules.locked) {
                viewModel.updateParty(field("locked", !rules.locked))
            },
        )
        add(MenuItem("PIN", if (rules.hasPin) "PIN set" else "No PIN", LucideIcons.Lock, chevron = true) { open(MenuPage.PARTY_PIN) })
        if (rules.hasPin) {
            add(MenuItem("Remove the PIN", icon = LucideIcons.X) { viewModel.updateParty(JsonObject(mapOf("pin" to JsonNull))) })
        }
        add(MenuItem("When I leave", leaveLabel(rules.endWhenHostLeaves), LucideIcons.LogOut, chevron = true) { open(MenuPage.PARTY_LEAVE) })
    }
    add(MenuItem("Join log", "Who tried to join and how it went", PlayerIcons.ListChecks, chevron = true) { open(MenuPage.PARTY_JOINS) })
    panel.error?.let { add(MenuItem(it, heading = true)) }
    add(
        MenuItem("End the party", "Everyone leaves the party and guest links stop working.", LucideIcons.X, chevron = true) {
            open(MenuPage.PARTY_END)
        },
    )
}

fun guestCountItems(state: PlayerUiState, viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> {
    val current = state.party?.party?.rules?.maxGuests
    val counts = if (current == null || current in GUEST_COUNTS) GUEST_COUNTS else listOf(null) + (GUEST_COUNTS.filterNotNull() + current).sorted()
    return counts.map { count ->
        MenuItem(guestCountLabel(count), selected = count == current) {
            if (count != current) viewModel.updateParty(JsonObject(mapOf("maxGuests" to (count?.let(::JsonPrimitive) ?: JsonNull))))
            open(MenuPage.PARTY_HOST)
        }
    }
}

/** What happens to the party once the host leaves, saved at once. */
fun leaveRuleItems(state: PlayerUiState, viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> {
    val current = state.party?.party?.rules?.endWhenHostLeaves ?: true
    return LEAVE_CHOICES.map { choice ->
        MenuItem(choice.label, choice.detail, selected = choice.endWhenHostLeaves == current) {
            if (choice.endWhenHostLeaves != current) viewModel.updateParty(field("endWhenHostLeaves", choice.endWhenHostLeaves))
            open(MenuPage.PARTY_HOST)
        }
    }
}

/** Every attempt to join, newest first as the server lists them. */
fun joinItems(state: PlayerUiState): List<MenuItem> = buildList {
    val joins = state.partyPanel.joins
    when {
        joins == null -> add(MenuItem(state.partyPanel.error ?: "Loading", heading = true))
        joins.isEmpty() -> add(MenuItem("No joins yet.", heading = true))
        else -> joins.forEach { entry ->
            val who = (entry.name ?: "Unknown") + if (entry.kind == PartyMember.KIND_GUEST) " (guest)" else ""
            val outcome = JOIN_OUTCOMES[entry.outcome] ?: entry.outcome
            add(MenuItem(who, listOfNotNull(clockLabel(entry.at), outcome).joinToString(" · "), heading = true))
        }
    }
}

/** Asks before the party ends, the web confirm dialog. */
fun endItems(viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> = listOf(
    MenuItem("Everyone leaves the party and guest links stop working.", heading = true),
    MenuItem("End party", icon = LucideIcons.X) {
        viewModel.endParty()
        open(MenuPage.PARTY)
    },
    MenuItem("Cancel", icon = PlayerIcons.ChevronLeft) { open(MenuPage.PARTY_HOST) },
)

private const val PERCENT = 100

// Starting a watch party

/** The start dialog's text for an episode queue choice, Only this episode when nothing is queued. */
fun startQueueLabel(choice: EpisodeChoice?): String =
    choice?.let { "Then ${it.label.replaceFirstChar(Char::lowercaseChar)}" } ?: "Only this episode"

/** The web start dialog as a menu page. Back cancels, as the dialog's Cancel button does. */
fun startItems(state: PlayerUiState, viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> = buildList {
    val start = state.partyStart
    val media = state.session?.media
    add(MenuItem(media?.title?.ifEmpty { null } ?: "This title", START_NOTE, heading = true))
    if (start.hosted.isNotEmpty()) {
        add(MenuItem("Your watch party", heading = true))
        start.hosted.forEach { party ->
            add(MenuItem("Playing ${party.title}", heading = true))
            add(MenuItem("Play it there", icon = LucideIcons.Play) { if (!start.starting) viewModel.playInParty(party.id) })
            val queued = start.queuedIn == party.id
            add(
                MenuItem(if (queued) "In its queue" else "Add to its queue", icon = PlayerIcons.ListPlus, selected = queued) {
                    if (!queued && !start.starting) viewModel.addToParty(party.id)
                },
            )
        }
    }
    if (media?.mediaType == MediaTypes.EPISODE || media?.mediaType == MediaTypes.ANIME_EPISODE) {
        add(MenuItem("Queue", heading = true))
        add(
            MenuItem("Episodes to queue", startQueueLabel(start.queueChoice), PlayerIcons.ListPlus, chevron = true) {
                open(MenuPage.PARTY_START_QUEUE)
            },
        )
    }
    add(MenuItem("Guests", heading = true))
    add(
        MenuItem("Let guests without accounts join", icon = LucideIcons.Users, selected = start.allowGuests) {
            viewModel.changePartyStart { it.copy(allowGuests = !it.allowGuests) }
        },
    )
    // Guest rules only matter while guests may join, the web dialog turns them off the same way.
    if (start.allowGuests) {
        add(
            MenuItem("Guests may pause and seek", "Otherwise guests only watch.", LucideIcons.Play, selected = start.guestControl) {
                viewModel.changePartyStart { it.copy(guestControl = !it.guestControl) }
            },
        )
    }
    add(MenuItem("Leaving", heading = true))
    add(MenuItem("When I leave", leaveLabel(start.endWhenHostLeaves), LucideIcons.LogOut, chevron = true) { open(MenuPage.PARTY_START_LEAVE) })
    add(MenuItem("PIN", heading = true))
    val pinState = if (start.pin.isEmpty()) "Optional, 4 to 8 digits" else "PIN set"
    add(MenuItem("Party PIN", pinState, LucideIcons.Lock, chevron = true) { open(MenuPage.PARTY_START_PIN) })
    if (start.pin.isNotEmpty()) {
        add(MenuItem("Remove the PIN", icon = LucideIcons.X) { viewModel.changePartyStart { it.copy(pin = "") } })
    }
    start.error?.let { add(MenuItem(it, heading = true)) }
    add(
        MenuItem("Start party", if (start.starting) "Starting" else null, LucideIcons.PartyPopper) {
            if (!start.starting) viewModel.startParty()
        },
    )
}

fun startQueueItems(state: PlayerUiState, viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> =
    (listOf<EpisodeChoice?>(null) + EpisodeChoice.entries).map { choice ->
        MenuItem(startQueueLabel(choice), selected = choice == state.partyStart.queueChoice) {
            viewModel.changePartyStart { it.copy(queueChoice = choice) }
            open(MenuPage.PARTY_START)
        }
    }

fun startLeaveItems(state: PlayerUiState, viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> =
    LEAVE_CHOICES.map { choice ->
        MenuItem(choice.label, choice.detail, selected = choice.endWhenHostLeaves == state.partyStart.endWhenHostLeaves) {
            viewModel.changePartyStart { it.copy(endWhenHostLeaves = choice.endWhenHostLeaves) }
            open(MenuPage.PARTY_START)
        }
    }

private const val START_NOTE = "Everyone plays on their own device in step with you. People with accounts join from the party list " +
    "or an invite. Guests join with the link or QR code and only see what the party plays."
