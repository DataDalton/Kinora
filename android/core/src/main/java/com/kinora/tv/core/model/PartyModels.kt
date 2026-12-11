package com.kinora.tv.core.model

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * The shared playback state of a watch party. position is the item position in seconds at the
 * server time at, in epoch seconds. While playing, the party moves on by rate seconds per second.
 * seq grows with every change, and by is the member id of whoever made it.
 */
@Serializable
data class PartyState(
    val paused: Boolean = true,
    val position: Double = 0.0,
    val rate: Double = 1.0,
    val at: Double = 0.0,
    val seq: Long = 0,
    val by: Long? = null,
)

/**
 * The rules the host set, shown to members. quality is the host's quality, which everyone else
 * plays at most, null for the file's own. endWhenHostLeaves ends the party a short while after
 * the host's player is gone.
 */
@Serializable
data class PartyRules(
    val allowGuests: Boolean = false,
    val guestControl: Boolean = false,
    val quality: String? = null,
    /** Null when the party takes any number of guests. */
    val maxGuests: Int? = null,
    val locked: Boolean = false,
    val hasPin: Boolean = false,
    val endWhenHostLeaves: Boolean = true,
)

/**
 * A watch party as a member sees it. quality is the host's quality, null for the file's own.
 * The list adds joined, invited, isHost and watching, the snapshot adds rules and, for the
 * host, inviteUrl.
 */
@Serializable
data class PartyInfo(
    val id: Long,
    val title: String = "",
    val mediaType: String = "",
    val mediaId: Long = 0,
    val hostName: String = "",
    val hostUserId: Long? = null,
    val locked: Boolean = false,
    val hasPin: Boolean = false,
    val guestControl: Boolean = false,
    val quality: String? = null,
    val createdAt: String? = null,
    val active: Boolean = true,
    val rules: PartyRules? = null,
    val inviteUrl: String? = null,
    val joined: Boolean = false,
    val invited: Boolean = false,
    val isHost: Boolean = false,
    val watching: Int = 0,
)

/** The answer of GET /parties. */
@Serializable
data class PartyList(val parties: List<PartyInfo> = emptyList(), val canHost: Boolean = false)

@Serializable
data class PartyMember(
    val id: Long,
    val kind: String = KIND_MEMBER,
    val name: String = "",
    val joined: Boolean = false,
    val watching: Boolean = false,
) {
    companion object {
        const val KIND_HOST = "host"
        const val KIND_MEMBER = "member"
        const val KIND_GUEST = "guest"
    }
}

@Serializable
data class PartyChatMessage(
    val id: Long,
    val memberId: Long? = null,
    val author: String? = null,
    val authorKind: String? = null,
    val text: String = "",
    val at: String? = null,
)

/** Who this viewer is in the party and whether they may steer playback. */
@Serializable
data class PartyMe(
    val memberId: Long,
    val kind: String = PartyMember.KIND_MEMBER,
    val name: String = "",
    val canControl: Boolean = false,
    val isHost: Boolean = false,
)

/**
 * The countdown to a party's end. reason is finished when its last item ended with nothing
 * queued, or idle when nobody did anything for a long while and everyone is asked whether they
 * are still watching. endsAt is in epoch seconds on the server clock.
 */
@Serializable
data class PartyClosing(val reason: String = REASON_FINISHED, val endsAt: Double = 0.0) {
    companion object {
        const val REASON_FINISHED = "finished"
        const val REASON_IDLE = "idle"
    }
}

/**
 * Everything a player needs when it joins. GET /parties/{id} answers the same for a member who
 * joined, and only party with a null me for an account that has not joined yet. closing is the
 * countdown to the party's end while one runs.
 */
@Serializable
data class PartySnapshot(
    val party: PartyInfo,
    val me: PartyMe? = null,
    val state: PartyState = PartyState(),
    val serverTime: Double = 0.0,
    val members: List<PartyMember> = emptyList(),
    val chat: List<PartyChatMessage> = emptyList(),
    val closing: PartyClosing? = null,
)

/** The body of POST /parties/{id}/join. The PIN is left out when the party has none. */
@Serializable
data class PartyJoinRequest(val pin: String? = null)

/** A reaction someone sent, shown over the picture. position is the item time it was made at. */
@Serializable
data class PartyReaction(val kind: String, val position: Double = 0.0, val by: String? = null)

/** The reaction kinds the server accepts, in the order the picker shows them. */
object PartyReactions {
    val KINDS = listOf("heart", "laugh", "wow", "sad", "fire", "clap")

    val LABELS = mapOf(
        "heart" to "Love",
        "laugh" to "Funny",
        "wow" to "Wow",
        "sad" to "Sad",
        "fire" to "Fire",
        "clap" to "Cheer",
    )
}

/** A movie or episode a party plays or queues, with what a list shows of it. */
@Serializable
data class PartyItemCard(
    val mediaType: String = "",
    val mediaId: Long = 0,
    val title: String = "",
    val subtitle: String? = null,
    val imageUrl: String? = null,
)

/** One entry of the party queue. status is pending, queued, playing, played or rejected. item is null once it is gone. */
@Serializable
data class PartyQueueItem(
    val id: Long,
    val status: String = "queued",
    val position: Int = 0,
    val memberId: Long? = null,
    val addedBy: String? = null,
    val mediaType: String = "",
    val mediaId: Long = 0,
    val item: PartyItemCard? = null,
)

/** The answer of GET /parties/{id}/queue. upNext is what plays after the party's item. */
@Serializable
data class PartyQueueView(
    val partyId: Long = 0,
    val nowPlaying: PartyQueueItem? = null,
    val queue: List<PartyQueueItem> = emptyList(),
    val pending: List<PartyQueueItem> = emptyList(),
    val pendingCount: Int = 0,
    val approvalRequired: Boolean = false,
    val isHost: Boolean = false,
    val upNext: PartyItemCard? = null,
)

/** A reaction kept from an earlier party, replayed at its position. */
@Serializable
data class StoredReaction(val kind: String, val position: Double = 0.0)

/** The answer of GET /parties/reactions/{mediaType}/{mediaId}. showReactions is the profile's replay setting. */
@Serializable
data class ItemReactions(
    val reactions: List<StoredReaction> = emptyList(),
    val canHost: Boolean = false,
    val showReactions: Boolean = false,
)

@Serializable
data class ReactionReplayRequest(val enabled: Boolean)

@Serializable
data class ReactionReplayAnswer(val showReactions: Boolean = false)

/** The host's guest link, with a QR code as a data URI when the server makes one. */
@Serializable
data class PartyInviteLink(val inviteUrl: String = "", val qrCode: String? = null)

@Serializable
data class InvitableUser(val id: Long, val username: String = "", val joined: Boolean = false, val invited: Boolean = false)

@Serializable
data class InvitableUsers(val users: List<InvitableUser> = emptyList())

@Serializable
data class PartyInviteRequest(val userIds: List<Long>)

/** One attempt to join. outcome is joined, rejoined, bad_pin, locked, full, ended, no_guests, rate_limited or not_allowed. */
@Serializable
data class PartyJoinEntry(
    val id: Long,
    val kind: String = "",
    val name: String? = null,
    val address: String? = null,
    val outcome: String = "",
    val at: String? = null,
)

@Serializable
data class PartyJoins(val joins: List<PartyJoinEntry> = emptyList())

@Serializable
data class PartyQueueOrder(val itemIds: List<Long>)

/**
 * The host's choices for a new watch party, the same fields the web start dialog sends.
 * quality is the host player's quality, null for the file's own. pin is left out when unset,
 * and queueEpisodes with queueCount name the episodes queued after this one.
 */
data class PartyCreateRequest(
    val mediaType: String,
    val mediaId: Long,
    val allowGuests: Boolean = true,
    val guestControl: Boolean = false,
    val quality: String? = null,
    val endWhenHostLeaves: Boolean = true,
    val pin: String? = null,
    val position: Double = 0.0,
    val queueEpisodes: String? = null,
    val queueCount: Int? = null,
) {
    fun toJson(): JsonObject = buildJsonObject {
        put("mediaType", mediaType)
        put("mediaId", mediaId)
        put("allowGuests", allowGuests)
        put("guestControl", guestControl)
        put("quality", quality?.let(::JsonPrimitive) ?: JsonNull)
        put("endWhenHostLeaves", endWhenHostLeaves)
        pin?.takeIf { it.isNotEmpty() }?.let { put("pin", it) }
        put("position", position.coerceAtLeast(0.0))
        put("queueEpisodes", queueEpisodes?.let(::JsonPrimitive) ?: JsonNull)
        put("queueCount", queueCount?.let(::JsonPrimitive) ?: JsonNull)
    }
}
