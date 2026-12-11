package com.kinora.tv.core.remote

import com.kinora.tv.core.model.PlaybackNextItem
import com.kinora.tv.core.model.RemoteCommand

/** What a remote command can do to the player. */
interface RemotePlayerControls {
    /** The media type and id playing, or null while nothing is loaded. */
    val playingItem: Pair<String, Long>?
    val nextItem: PlaybackNextItem?
    val volume: Double
    val muted: Boolean

    fun play()

    fun pause()

    fun seek(seconds: Double)

    fun stop()

    fun playNext(item: PlaybackNextItem)

    fun setVolume(volume: Double, muted: Boolean)

    fun selectAudio(index: Int)

    fun selectSubtitle(index: Int?)

    fun cancelNext()

    /** Opens another item, from position seconds or from its saved progress when null. */
    fun load(mediaType: String, mediaId: Long, position: Double?)
}

/** The volume and mute state after a volume command, the same rule as the web player. */
fun volumeAfter(command: RemoteCommand, currentVolume: Double, currentMuted: Boolean): Pair<Double, Boolean> {
    val volume = command.volume?.coerceIn(0.0, 1.0) ?: currentVolume
    val muted = command.muted ?: if (command.volume != null) volume == 0.0 else currentMuted
    return volume to muted
}

/** Carries out a command from another device on the player. */
fun dispatchRemoteCommand(command: RemoteCommand, controls: RemotePlayerControls) {
    when (command.command) {
        "play" -> controls.play()

        "pause" -> controls.pause()

        "seek" -> command.position?.let(controls::seek)

        "stop" -> {
            controls.pause()
            controls.stop()
        }

        "next" -> controls.nextItem?.let(controls::playNext)

        "volume" -> {
            val (volume, muted) = volumeAfter(command, controls.volume, controls.muted)
            controls.setVolume(volume, muted)
        }

        "audio" -> command.index?.let(controls::selectAudio)

        "subtitle" -> controls.selectSubtitle(command.index)

        "cancelNext" -> controls.cancelNext()

        "load" -> {
            val type = command.mediaType ?: return
            val id = command.mediaId ?: return
            if (controls.playingItem == (type to id)) {
                controls.seek(command.position ?: 0.0)
                controls.play()
            } else {
                controls.load(type, id, command.position)
            }
        }
    }
}
