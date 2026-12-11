package com.kinora.tv.core.party

import com.kinora.tv.core.api.ApiTransport
import com.kinora.tv.core.model.InvitableUser
import com.kinora.tv.core.model.InvitableUsers
import com.kinora.tv.core.model.ItemReactions
import com.kinora.tv.core.model.PartyCreateRequest
import com.kinora.tv.core.model.PartyInviteLink
import com.kinora.tv.core.model.PartyInviteRequest
import com.kinora.tv.core.model.PartyJoinEntry
import com.kinora.tv.core.model.PartyJoinRequest
import com.kinora.tv.core.model.PartyJoins
import com.kinora.tv.core.model.PartyList
import com.kinora.tv.core.model.PartyQueueOrder
import com.kinora.tv.core.model.PartyQueueView
import com.kinora.tv.core.model.PartySnapshot
import com.kinora.tv.core.model.ReactionReplayAnswer
import com.kinora.tv.core.model.ReactionReplayRequest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.HttpUrl
import okhttp3.Request

/** The watch party routes under /api/v1/parties a member uses. */
class PartyApi(private val transport: ApiTransport) {
    /** Active parties of items this account and profile may watch, with whether each is joined or an invite. */
    suspend fun list(): PartyList = transport.get(transport.url("parties"), PartyList.serializer())

    /** The snapshot for a member who joined, else the party with a null me. */
    suspend fun get(partyId: Long): PartySnapshot = transport.get(transport.url("parties", partyId.toString()), PartySnapshot.serializer())

    /**
     * Joins as a member. Invited accounts skip the lock and the PIN. Throws ApiException 403
     * for a wrong PIN, a locked party or a removed member, 410 for an ended party and 429 after
     * too many tries.
     */
    suspend fun join(partyId: Long, pin: String? = null): PartySnapshot = transport.post(
        transport.url("parties", partyId.toString(), "join"),
        PartyJoinRequest.serializer(),
        PartyJoinRequest(pin?.takeIf { it.isNotBlank() }),
        PartySnapshot.serializer(),
    )

    /** Starts a watch party of an item with this account as host, at the host's position. */
    suspend fun create(request: PartyCreateRequest): PartySnapshot = transport.decode(
        transport.execute(
            Request.Builder().url(transport.url("parties")).post(transport.jsonBody(JsonObject.serializer(), request.toJson())).build(),
        ),
        PartySnapshot.serializer(),
    )

    /** Moves a party the account hosts to another item, which plays there from its start. */
    suspend fun move(partyId: Long, mediaType: String, mediaId: Long): PartySnapshot = transport.decode(
        transport.execute(
            Request.Builder()
                .url(transport.url("parties", partyId.toString(), "move"))
                .post(transport.jsonBody(JsonObject.serializer(), itemRef(mediaType, mediaId)))
                .build(),
        ),
        PartySnapshot.serializer(),
    )

    suspend fun leave(partyId: Long) {
        transport.send(Request.Builder().url(transport.url("parties", partyId.toString(), "leave")).post(transport.emptyJsonBody()).build())
    }

    // Reactions from earlier parties

    /** Reactions made in parties on this item, whether the account may host, and the profile's replay setting. */
    suspend fun storedReactions(mediaType: String, mediaId: Long): ItemReactions =
        transport.get(transport.url("parties", "reactions", mediaType, mediaId.toString()), ItemReactions.serializer())

    /** Turns the replay of earlier parties' reactions on or off for the active profile. Answers the stored value. */
    suspend fun setReactionReplay(enabled: Boolean): Boolean = transport.decode(
        transport.execute(
            Request.Builder()
                .url(transport.url("parties", "reaction-replay"))
                .put(transport.jsonBody(ReactionReplayRequest.serializer(), ReactionReplayRequest(enabled)))
                .build(),
        ),
        ReactionReplayAnswer.serializer(),
    ).showReactions

    // The queue. Members read it, the host changes it.

    suspend fun queue(partyId: Long): PartyQueueView =
        transport.get(transport.url("parties", partyId.toString(), "queue"), PartyQueueView.serializer())

    /** Adds items to the end of the queue. */
    suspend fun queueItems(partyId: Long, items: List<Pair<String, Long>>) {
        val json = buildJsonObject { put("items", buildJsonArray { items.forEach { (type, id) -> add(itemRef(type, id)) } }) }
        post(transport.url("parties", partyId.toString(), "queue"), json)
    }

    /** Queues the episodes after the last queued one. scope is season or series, count limits how many. */
    suspend fun queueEpisodes(partyId: Long, scope: String?, count: Int?) {
        val json = buildJsonObject {
            scope?.let { put("scope", it) }
            count?.let { put("count", it) }
        }
        post(transport.url("parties", partyId.toString(), "queue", "episodes"), json)
    }

    suspend fun removeQueued(partyId: Long, itemId: Long) = delete(transport.url("parties", partyId.toString(), "queue", itemId.toString()))

    suspend fun clearQueue(partyId: Long) = delete(transport.url("parties", partyId.toString(), "queue"))

    suspend fun orderQueue(partyId: Long, itemIds: List<Long>) {
        val body = transport.jsonBody(PartyQueueOrder.serializer(), PartyQueueOrder(itemIds))
        transport.send(Request.Builder().url(transport.url("parties", partyId.toString(), "queue", "order")).put(body).build())
    }

    /** Moves the party to what plays next now, the host's Play next action. */
    suspend fun playNext(partyId: Long) = post(transport.url("parties", partyId.toString(), "next"), JsonObject(emptyMap()))

    /** Moves the party to one queued item now. */
    suspend fun playQueued(partyId: Long, itemId: Long) =
        post(transport.url("parties", partyId.toString(), "queue", itemId.toString(), "play"), JsonObject(emptyMap()))

    // Host controls

    /**
     * Changes the party's rules. Fields left out stay. A pin or maxGuests sent as null is removed,
     * and a quality sent as null is the file's own.
     */
    suspend fun update(partyId: Long, fields: JsonObject) {
        val body = transport.jsonBody(JsonObject.serializer(), fields)
        transport.send(Request.Builder().url(transport.url("parties", partyId.toString())).patch(body).build())
    }

    /** Ends the party for everyone. Guest links stop working. */
    suspend fun end(partyId: Long) = post(transport.url("parties", partyId.toString(), "end"), JsonObject(emptyMap()))

    suspend fun inviteLink(partyId: Long): PartyInviteLink =
        transport.get(transport.url("parties", partyId.toString(), "invite-link"), PartyInviteLink.serializer())

    /** A new guest link. Earlier links stop working, guests already in stay. */
    suspend fun replaceInviteLink(partyId: Long): PartyInviteLink = transport.decode(
        transport.execute(
            Request.Builder().url(transport.url("parties", partyId.toString(), "invite-link")).post(transport.emptyJsonBody()).build(),
        ),
        PartyInviteLink.serializer(),
    )

    suspend fun invitable(partyId: Long): List<InvitableUser> =
        transport.get(transport.url("parties", partyId.toString(), "invitable"), InvitableUsers.serializer()).users

    suspend fun invite(partyId: Long, userIds: List<Long>) {
        val body = transport.jsonBody(PartyInviteRequest.serializer(), PartyInviteRequest(userIds))
        transport.send(Request.Builder().url(transport.url("parties", partyId.toString(), "invite")).post(body).build())
    }

    /** Removes a member or guest. They cannot come back with the same link. */
    suspend fun removeMember(partyId: Long, memberId: Long) =
        post(transport.url("parties", partyId.toString(), "members", memberId.toString(), "remove"), JsonObject(emptyMap()))

    suspend fun joins(partyId: Long): List<PartyJoinEntry> =
        transport.get(transport.url("parties", partyId.toString(), "joins"), PartyJoins.serializer()).joins

    private fun itemRef(mediaType: String, mediaId: Long) = buildJsonObject {
        put("mediaType", mediaType)
        put("mediaId", mediaId)
    }

    private suspend fun post(url: HttpUrl, json: JsonObject) {
        transport.send(Request.Builder().url(url).post(transport.jsonBody(JsonObject.serializer(), json)).build())
    }

    private suspend fun delete(url: HttpUrl) {
        transport.send(Request.Builder().url(url).delete().build())
    }
}
