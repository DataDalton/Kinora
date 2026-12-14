package com.kinora.tv.player.audio

import androidx.annotation.OptIn
import androidx.media3.common.Format
import androidx.media3.common.MimeTypes
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.audio.AudioSink
import androidx.media3.exoplayer.audio.ForwardingAudioSink

/**
 * The audio sink with a switch that turns passthrough off. While decodeOnly is set the sink
 * refuses encoded formats such as AC3 or E-AC3, so the renderer decodes them to PCM and the
 * player's audio settings can work on the samples. With the switch off the sink answers as
 * the wrapped sink does. The renderer asks when the player prepares, so a change needs the
 * player prepared again.
 */
@OptIn(UnstableApi::class)
class DecodeSwitchSink(sink: AudioSink) : ForwardingAudioSink(sink) {
    @Volatile
    var decodeOnly = false

    override fun supportsFormat(format: Format): Boolean = getFormatSupport(format) != AudioSink.SINK_FORMAT_UNSUPPORTED

    override fun getFormatSupport(format: Format): Int {
        if (decodeOnly && format.sampleMimeType != MimeTypes.AUDIO_RAW) return AudioSink.SINK_FORMAT_UNSUPPORTED
        return super.getFormatSupport(format)
    }
}
