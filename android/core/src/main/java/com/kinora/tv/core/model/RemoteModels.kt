package com.kinora.tv.core.model

import kotlinx.serialization.Serializable

@Serializable
data class RemoteTrack(val index: Int, val label: String)

@Serializable
data class RemoteNextItem(val mediaType: String, val mediaId: Long, val title: String)

/** The marked part a skip button jumps past right now, ending at end seconds. */
@Serializable
data class RemoteSkip(val kind: String, val end: Double)

/** The next episode card while it shows. secondsLeft is null without a countdown. */
@Serializable
data class RemoteUpNext(val title: String, val imageUrl: String? = null, val secondsLeft: Int? = null)

/** What this TV plays, as device_state reports it over the realtime socket. */
@Serializable
data class RemoteState(
    val playing: Boolean = false,
    val mediaType: String? = null,
    val mediaId: Long? = null,
    val title: String? = null,
    val position: Double = 0.0,
    val duration: Double = 0.0,
    val paused: Boolean = true,
    val volume: Double = 1.0,
    val muted: Boolean = false,
    val subtitle: String? = null,
    val imageUrl: String? = null,
    val audioTracks: List<RemoteTrack> = emptyList(),
    val subtitleTracks: List<RemoteTrack> = emptyList(),
    val audioIndex: Int? = null,
    val subtitleIndex: Int? = null,
    val next: RemoteNextItem? = null,
    val skip: RemoteSkip? = null,
    val upNext: RemoteUpNext? = null,
) {
    companion object {
        val IDLE = RemoteState()
    }
}

/**
 * A command from another of the account's devices. position is in seconds, volume from 0 to 1,
 * and index names the audio or subtitle stream. A subtitle command without index turns
 * subtitles off.
 */
@Serializable
data class RemoteCommand(
    val command: String,
    val position: Double? = null,
    val volume: Double? = null,
    val muted: Boolean? = null,
    val mediaType: String? = null,
    val mediaId: Long? = null,
    val index: Int? = null,
    val fromDeviceId: String? = null,
)
