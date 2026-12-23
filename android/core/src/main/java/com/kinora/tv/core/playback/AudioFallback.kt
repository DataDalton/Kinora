package com.kinora.tv.core.playback

import com.kinora.tv.core.model.DeviceCapabilities

/**
 * Decides what to do when the TV fails to decode the audio of a stream. A decoder that rejects
 * its input is started again without playback ever failing, which looks like loading that never
 * ends, so failures that repeat count as a format this TV can't play. The next session then goes
 * without the format and the server converts the audio to another one. Refused formats stay
 * refused for the life of the player. now gives milliseconds, so tests can pass a simulated clock.
 */
class AudioFallback(private val now: () -> Long = System::currentTimeMillis) {
    enum class Step {
        /** Playback goes on, or the stream is already on its way out. */
        KEEP,

        /** Open the stream again without the refused format. */
        REOPEN,

        /** No other format is left to try. */
        GIVE_UP,
    }

    private val refused = mutableSetOf<String>()
    private val failures = ArrayDeque<Long>()
    private var failingSession: String? = null

    /** The last session that was given up on. Its decoder may still report failures while the next one opens. */
    private var leftSession: String? = null

    /** The decoder rejected some input and starts again. codec is the server's name of the audio format. */
    fun onDecoderRestart(sessionId: String, codec: String?): Step {
        if (sessionId == leftSession) return Step.KEEP
        if (sessionId != failingSession) {
            failures.clear()
            failingSession = sessionId
        }
        val time = now()
        failures.addLast(time)
        while (time - failures.first() > WINDOW_MILLIS) failures.removeFirst()
        return if (failures.size < REPEATED) Step.KEEP else leave(sessionId, codec)
    }

    /** Playback stopped because of the audio. */
    fun onAudioFailure(sessionId: String, codec: String?): Step = if (sessionId == leftSession) Step.KEEP else leave(sessionId, codec)

    fun refuses(codec: String): Boolean = codec in refused

    /** What this TV plays, without the formats that failed. */
    fun narrow(capabilities: DeviceCapabilities): DeviceCapabilities =
        if (refused.isEmpty()) capabilities else capabilities.copy(audioCodecs = capabilities.audioCodecs - refused)

    private fun leave(sessionId: String, codec: String?): Step {
        failures.clear()
        // The server converts to AAC when nothing else is left, so a TV that fails at it has no other choice.
        if (codec == null || codec == LAST_CHOICE || !refused.add(codec)) return Step.GIVE_UP
        leftSession = sessionId
        return Step.REOPEN
    }

    companion object {
        /** Restarts within WINDOW_MILLIS that mean the format can't be played. A single one is only a short gap. */
        const val REPEATED = 3
        const val WINDOW_MILLIS = 30_000L
        private const val LAST_CHOICE = "aac"

        const val FAILED_MESSAGE = "This TV can't play the sound of this file. Pick another audio track or version."
    }
}
