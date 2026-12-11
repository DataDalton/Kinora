package com.kinora.tv.player

import androidx.annotation.OptIn
import androidx.media3.common.C
import androidx.media3.common.audio.AudioProcessor
import androidx.media3.common.audio.BaseAudioProcessor
import androidx.media3.common.util.UnstableApi
import com.kinora.tv.core.music.GainLimiter
import com.kinora.tv.core.music.GainPlan
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * ReplayGain in the audio sink. Decoded 16-bit audio passes through [GainLimiter] with the plan
 * set last, so quiet tracks can play louder than full volume without clipping. Audio the
 * receiver decodes, such as passthrough AC3, never reaches audio processors and stays untouched.
 * The plan is set from the main thread and read on the playback thread.
 */
@OptIn(UnstableApi::class)
class GainAudioProcessor : BaseAudioProcessor() {
    @Volatile
    private var plan: GainPlan = GainPlan.NONE
    private var limiter: GainLimiter? = null
    private var samples = ShortArray(0)

    fun setPlan(value: GainPlan) {
        plan = value
    }

    override fun onConfigure(inputAudioFormat: AudioProcessor.AudioFormat): AudioProcessor.AudioFormat {
        if (inputAudioFormat.encoding != C.ENCODING_PCM_16BIT) return AudioProcessor.AudioFormat.NOT_SET
        return inputAudioFormat
    }

    override fun queueInput(inputBuffer: ByteBuffer) {
        val size = inputBuffer.remaining()
        if (size == 0) return
        val output = replaceOutputBuffer(size)
        val current = plan
        val format = inputAudioFormat
        if (current.isUnity && limiter == null) {
            output.put(inputBuffer)
            output.flip()
            return
        }
        val active = limiter ?: GainLimiter(format.sampleRate).also { limiter = it }
        val count = size / 2
        if (samples.size < count) samples = ShortArray(count)
        val shorts = inputBuffer.order(ByteOrder.nativeOrder()).asShortBuffer()
        shorts.get(samples, 0, count)
        inputBuffer.position(inputBuffer.position() + count * 2)
        active.process(samples, count, format.channelCount, current)
        output.order(ByteOrder.nativeOrder()).asShortBuffer().put(samples, 0, count)
        output.position(output.position() + count * 2)
        // An odd trailing byte cannot be a sample, so it passes as it came.
        while (inputBuffer.hasRemaining()) output.put(inputBuffer.get())
        output.flip()
    }

    override fun onFlush(streamMetadata: AudioProcessor.StreamMetadata) {
        limiter?.reset()
    }

    override fun onReset() {
        limiter = null
        samples = ShortArray(0)
    }
}
