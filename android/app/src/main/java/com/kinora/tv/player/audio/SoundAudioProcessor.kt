package com.kinora.tv.player.audio

import androidx.annotation.OptIn
import androidx.media3.common.C
import androidx.media3.common.audio.AudioProcessor
import androidx.media3.common.audio.BaseAudioProcessor
import androidx.media3.common.util.UnstableApi
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.roundToInt

/**
 * The player's audio settings in the audio sink, after ReplayGain. Decoded 16-bit or float PCM
 * runs through a [SoundChain] in float and leaves in the format it came in, with the channel
 * count the downmix asks for. With the settings at their defaults the bytes pass through as
 * they are. Audio sent to the receiver untouched never reaches audio processors.
 *
 * The delay moves the sound against the picture. The audio clock counts the frames written, so
 * silence written ahead of the sound plays it later, and frames dropped play it earlier. After
 * a flush, such as a seek, the whole delay applies again.
 *
 * The config is set from the main thread and read on the playback thread. A change of the
 * channel count needs the sink configured again, see [outputChannelsFor].
 */
@OptIn(UnstableApi::class)
class SoundAudioProcessor : BaseAudioProcessor() {
    @Volatile
    private var config = SoundConfig()

    /** The input and output channel counts of the stream configured last, 0 before one is. */
    @Volatile
    var configuredInputChannels = 0
        private set

    @Volatile
    var configuredOutputChannels = 0
        private set

    private var chain: SoundChain? = null
    private var floats = FloatArray(0)
    private var processed = FloatArray(0)

    // Frames of delay already applied since the last flush, negative for dropped frames.
    private var appliedDelayFrames = 0L

    fun setConfig(value: SoundConfig) {
        config = value
    }

    /** The channel count the sink would need for the given settings, the configured one when it stays. */
    fun outputChannelsFor(value: SoundConfig): Int = ChannelLayouts.outputChannels(configuredInputChannels, value.settings.downmix)

    override fun onConfigure(inputAudioFormat: AudioProcessor.AudioFormat): AudioProcessor.AudioFormat {
        val encoding = inputAudioFormat.encoding
        if (encoding != C.ENCODING_PCM_16BIT && encoding != C.ENCODING_PCM_FLOAT) return AudioProcessor.AudioFormat.NOT_SET
        val output = ChannelLayouts.outputChannels(inputAudioFormat.channelCount, config.settings.downmix)
        configuredInputChannels = inputAudioFormat.channelCount
        configuredOutputChannels = output
        return AudioProcessor.AudioFormat(inputAudioFormat.sampleRate, output, encoding)
    }

    override fun queueInput(inputBuffer: ByteBuffer) {
        if (!inputBuffer.hasRemaining()) return
        val current = config
        val input = inputAudioFormat
        val output = outputAudioFormat
        val inBytesPerFrame = input.bytesPerFrame
        val outBytesPerFrame = output.bytesPerFrame
        var frames = inputBuffer.remaining() / inBytesPerFrame

        // A shorter delay than applied drops frames of this buffer, a longer one writes silence first.
        val wantedDelay = current.settings.delayMs.toLong() * input.sampleRate / MILLIS_PER_SECOND
        var silenceFrames = 0
        if (wantedDelay > appliedDelayFrames) {
            silenceFrames = (wantedDelay - appliedDelayFrames).coerceAtMost(MAX_SILENCE_FRAMES.toLong()).toInt()
            appliedDelayFrames += silenceFrames
        } else if (wantedDelay < appliedDelayFrames) {
            val drop = minOf((appliedDelayFrames - wantedDelay), frames.toLong()).toInt()
            inputBuffer.position(inputBuffer.position() + drop * inBytesPerFrame)
            appliedDelayFrames -= drop
            frames -= drop
        }
        val buffer = replaceOutputBuffer((silenceFrames + frames) * outBytesPerFrame)
        repeat(silenceFrames * outBytesPerFrame) { buffer.put(0) }
        if (frames > 0) {
            if (!current.processes && input.channelCount == output.channelCount) {
                val end = inputBuffer.position() + frames * inBytesPerFrame
                val slice = inputBuffer.duplicate().also { it.limit(end) }
                buffer.put(slice)
                inputBuffer.position(end)
            } else {
                process(inputBuffer, frames, buffer, current)
            }
        }
        // Bytes short of a whole frame are left out, since no decoder sends them.
        inputBuffer.position(inputBuffer.limit())
        buffer.flip()
    }

    private fun process(inputBuffer: ByteBuffer, frames: Int, buffer: ByteBuffer, current: SoundConfig) {
        val input = inputAudioFormat
        val output = outputAudioFormat
        val active = chain?.takeIf { it.config === current && it.sampleRate == input.sampleRate }
            ?: SoundChain(input.sampleRate, input.channelCount, output.channelCount, current).also { chain = it }
        val inSamples = frames * input.channelCount
        val outSamples = frames * output.channelCount
        if (floats.size < inSamples) floats = FloatArray(inSamples)
        if (processed.size < outSamples) processed = FloatArray(outSamples)
        val source = inputBuffer.duplicate().order(ByteOrder.nativeOrder())
        if (input.encoding == C.ENCODING_PCM_FLOAT) {
            source.asFloatBuffer().get(floats, 0, inSamples)
        } else {
            val shorts = source.asShortBuffer()
            for (index in 0 until inSamples) floats[index] = shorts.get(index) / SHORT_SCALE
        }
        inputBuffer.position(inputBuffer.position() + frames * input.bytesPerFrame)
        active.process(floats, 0, frames, processed, 0)
        val target = buffer.order(ByteOrder.nativeOrder())
        if (output.encoding == C.ENCODING_PCM_FLOAT) {
            for (index in 0 until outSamples) target.putFloat(processed[index])
        } else {
            for (index in 0 until outSamples) {
                target.putShort((processed[index] * SHORT_MAX).roundToInt().coerceIn(Short.MIN_VALUE.toInt(), Short.MAX_VALUE.toInt()).toShort())
            }
        }
    }

    override fun onFlush(streamMetadata: AudioProcessor.StreamMetadata) {
        chain?.reset()
        appliedDelayFrames = 0
    }

    override fun onReset() {
        chain = null
        floats = FloatArray(0)
        processed = FloatArray(0)
        appliedDelayFrames = 0
        configuredInputChannels = 0
        configuredOutputChannels = 0
    }

    private companion object {
        const val MILLIS_PER_SECOND = 1000L
        const val SHORT_SCALE = 32768f
        const val SHORT_MAX = 32767f

        // Silence is written in pieces of at most this many frames, so one buffer stays small.
        const val MAX_SILENCE_FRAMES = 8192
    }
}
