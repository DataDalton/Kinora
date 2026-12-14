package com.kinora.tv.player.audio

import androidx.media3.common.C
import androidx.media3.common.audio.AudioProcessor
import com.kinora.tv.core.model.AudioSettings
import com.kinora.tv.core.model.EqPresets
import com.kinora.tv.core.model.EqSettings
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.abs
import kotlin.random.Random

class SoundChainTest {
    private val rate = 48000

    /** Runs frames of a constant frame through a chain and returns the last output frame. */
    private fun settle(settings: AudioSettings, frame: FloatArray, frames: Int = 4800, levelingDb: Double? = null): FloatArray {
        val input = FloatArray(frame.size * frames) { frame[it % frame.size] }
        val outChannels = ChannelLayouts.outputChannels(frame.size, settings.downmix)
        val output = FloatArray(outChannels * frames)
        SoundChain(rate, frame.size, outChannels, SoundConfig(settings, levelingDb)).process(input, 0, frames, output, 0)
        return output.copyOfRange(output.size - outChannels, output.size)
    }

    private fun assertNear(expected: Double, actual: Float, tolerance: Double = 1e-4) =
        assertEquals(expected, actual.toDouble(), tolerance)

    @Test
    fun defaultsDoNotProcess() {
        assertFalse(SoundConfig().processes)
        assertFalse(SoundConfig(AudioSettings(delayMs = 200, keepSurroundOverArc = true)).processes)
        assertTrue(SoundConfig(AudioSettings(leveling = true), levelingDb = 3.0).processes)
        assertTrue(SoundConfig(AudioSettings(boost = 150)).processes)
    }

    @Test
    fun boostScalesBelowTheLimiter() {
        val out = settle(AudioSettings(boost = 200), floatArrayOf(0.1f, -0.2f))
        assertNear(0.2, out[0])
        assertNear(-0.4, out[1])
    }

    @Test
    fun levelingGainAddsToTheBoost() {
        val out = settle(AudioSettings(boost = 100), floatArrayOf(0.1f, 0.1f), levelingDb = 6.0)
        assertNear(0.1 * dbToGain(6.0), out[0])
    }

    @Test
    fun limiterKeepsEverySampleUnderTheThreshold() {
        val frames = 9600
        val random = Random(7)
        val input = FloatArray(frames * 2) { (random.nextFloat() * 2 - 1) * 0.9f }
        val output = FloatArray(frames * 2)
        SoundChain(rate, 2, 2, SoundConfig(AudioSettings(boost = 200))).process(input, 0, frames, output, 0)
        assertTrue(output.all { abs(it.toDouble()) <= Limiter.THRESHOLD + 1e-6 })
        // A loud sample after quiet ones lands on the threshold at once.
        val loud = settle(AudioSettings(boost = 200), floatArrayOf(0.8f, 0.8f), frames = 1)
        assertNear(Limiter.THRESHOLD, loud[0])
    }

    @Test
    fun dialogLiftsTheCenterOfSurround() {
        // Front left, front right, center, LFE, surround left, surround right.
        val out = settle(AudioSettings(dialog = "high"), floatArrayOf(0.05f, 0.05f, 0.05f, 0.05f, 0.05f, 0.05f))
        assertNear(0.05 * dbToGain(-3.0), out[0])
        assertNear(0.05 * dbToGain(9.0), out[2])
        assertNear(0.05, out[3])
        assertNear(0.05 * dbToGain(-3.0), out[5])
        val low = settle(AudioSettings(dialog = "low"), floatArrayOf(0.05f, 0.05f, 0.05f, 0.05f, 0.05f, 0.05f))
        assertNear(0.05 * dbToGain(3.0), low[2])
        assertNear(0.05 * dbToGain(-1.0), low[1])
    }

    @Test
    fun dialogOnStereoRaisesMidAndLowersSide() {
        // A steady signal sits at 0 Hz, where the presence peak adds nothing.
        val mid = settle(AudioSettings(dialog = "medium"), floatArrayOf(0.1f, 0.1f), frames = 48000)
        assertNear(0.1 * dbToGain(4.0), mid[0], 1e-3)
        assertNear(0.1 * dbToGain(4.0), mid[1], 1e-3)
        val side = settle(AudioSettings(dialog = "medium"), floatArrayOf(0.1f, -0.1f), frames = 48000)
        assertNear(0.1 * dbToGain(-4.0), side[0], 1e-3)
        assertNear(-0.1 * dbToGain(-4.0), side[1], 1e-3)
    }

    @Test
    fun downmixesFoldSurroundToStereo() {
        val m3 = dbToGain(-3.0)
        val center = floatArrayOf(0f, 0f, 0.1f, 0f, 0f, 0f)
        val stereo = settle(AudioSettings(downmix = AudioSettings.DOWNMIX_STEREO), center)
        assertEquals(2, stereo.size)
        assertNear(0.1 * m3, stereo[0])
        assertNear(0.1 * m3, stereo[1])
        val surroundLeft = floatArrayOf(0f, 0f, 0f, 0.3f, 0.1f, 0f)
        val ituLeft = settle(AudioSettings(downmix = AudioSettings.DOWNMIX_STEREO), surroundLeft)
        assertNear(0.1 * m3, ituLeft[0])
        assertNear(0.0, ituLeft[1])
        val dialogCenter = settle(AudioSettings(downmix = AudioSettings.DOWNMIX_DIALOG_STEREO), center)
        assertNear(0.1, dialogCenter[0])
        val dialogSurround = settle(AudioSettings(downmix = AudioSettings.DOWNMIX_DIALOG_STEREO), surroundLeft)
        assertNear(0.1 * dbToGain(-6.0), dialogSurround[0])
        val mono = settle(AudioSettings(downmix = AudioSettings.DOWNMIX_MONO), floatArrayOf(0.2f, 0f))
        assertNear(0.2 * m3, mono[0])
        assertNear(0.2 * m3, mono[1])
    }

    @Test
    fun balancePansThePairWithEqualPower() {
        val left = settle(AudioSettings(balance = -100), floatArrayOf(0.1f, 0.1f))
        assertNear(0.2, left[0])
        assertNear(0.0, left[1])
        val right = settle(AudioSettings(balance = 100), floatArrayOf(0.1f, 0.1f))
        assertNear(0.0, right[0])
        assertNear(0.2, right[1])
        val half = settle(AudioSettings(balance = 50), floatArrayOf(0.1f, 0.0f))
        assertNear(0.1 * kotlin.math.cos(Math.PI / 4), half[0])
        assertNear(0.1 * kotlin.math.sin(Math.PI / 4), half[1])
    }

    @Test
    fun equalizerFiltersHitTheirGains() {
        assertEquals(6.0, Biquad.peaking(1000.0, EqPresets.PEAK_Q, 6.0, rate, 1).responseDb(1000.0, rate), 0.01)
        assertEquals(0.0, Biquad.peaking(1000.0, EqPresets.PEAK_Q, 6.0, rate, 1).responseDb(20.0, rate), 0.1)
        assertEquals(-4.0, Biquad.lowShelf(31.0, -4.0, rate, 1).responseDb(5.0, rate), 0.1)
        assertEquals(5.0, Biquad.highShelf(16000.0, 5.0, rate, 1).responseDb(22000.0, rate), 0.5)
        // A low shelf boost shows on a steady signal.
        val bass = EqPresets.FLAT_BANDS.toMutableList().also { it[0] = 6.0 }
        val out = settle(AudioSettings(eq = EqSettings(EqPresets.CUSTOM, bass)), floatArrayOf(0.05f, 0.05f), frames = 48000)
        assertNear(0.05 * dbToGain(6.0), out[0], 1e-3)
    }

    @Test
    fun nightModeCompressesLoudPassages() {
        val light = Compressor.forNight("light", rate)!!
        assertEquals(0.0, light.reductionDb(-40.0), 1e-9)
        assertEquals(-24.0 + 14.0 / 3 - -10.0, light.reductionDb(-10.0), 1e-9)
        val strong = Compressor.forNight("strong", rate)!!
        assertEquals(-30.0 + 20.0 / 6 - -10.0, strong.reductionDb(-10.0), 1e-9)
        // Quiet audio gets the makeup gain once the envelope settles.
        val quiet = settle(AudioSettings(night = "light"), floatArrayOf(0.001f, 0.001f), frames = 48000)
        assertNear(0.001 * dbToGain(4.0), quiet[0], 1e-5)
    }

    @Test
    fun outputChannelsFollowTheDownmix() {
        assertEquals(6, ChannelLayouts.outputChannels(6, AudioSettings.DOWNMIX_AUTO))
        assertEquals(2, ChannelLayouts.outputChannels(6, AudioSettings.DOWNMIX_STEREO))
        assertEquals(2, ChannelLayouts.outputChannels(1, AudioSettings.DOWNMIX_MONO))
        assertTrue(ChannelLayouts.hasCenter(6))
        assertFalse(ChannelLayouts.hasCenter(2))
        assertFalse(ChannelLayouts.hasCenter(4))
    }
}

class SoundAudioProcessorTest {
    private fun processor(settings: AudioSettings, channels: Int, encoding: Int): SoundAudioProcessor =
        SoundAudioProcessor().apply {
            setConfig(SoundConfig(settings))
            configure(AudioProcessor.AudioFormat(RATE, channels, encoding))
            flush(AudioProcessor.StreamMetadata.DEFAULT)
        }

    private fun floatBuffer(values: FloatArray): ByteBuffer =
        ByteBuffer.allocateDirect(values.size * 4).order(ByteOrder.nativeOrder()).apply {
            values.forEach(::putFloat)
            flip()
        }

    private fun framesOf(ms: Int): Int = RATE * ms / 1000

    private fun bytesOf(buffer: ByteBuffer): ByteArray = ByteArray(buffer.remaining()).also { buffer.get(it) }

    private fun floatsOf(buffer: ByteBuffer): FloatArray {
        val floats = buffer.order(ByteOrder.nativeOrder()).asFloatBuffer()
        return FloatArray(floats.remaining()).also { floats.get(it) }
    }

    @Test
    fun defaultsPassFloatBytesUnchanged() {
        val random = Random(3)
        val values = FloatArray(4096) { random.nextFloat() * 2 - 1 }
        val processor = processor(AudioSettings(), 2, C.ENCODING_PCM_FLOAT)
        val input = floatBuffer(values)
        val expected = bytesOf(input.duplicate())
        processor.queueInput(input)
        assertArrayEquals(expected, bytesOf(processor.output))
    }

    @Test
    fun defaultsPass16BitBytesUnchanged() {
        val random = Random(5)
        val shorts = ShortArray(6 * 700) { random.nextInt(Short.MIN_VALUE.toInt(), Short.MAX_VALUE.toInt()).toShort() }
        val input = ByteBuffer.allocateDirect(shorts.size * 2).order(ByteOrder.nativeOrder()).apply {
            shorts.forEach(::putShort)
            flip()
        }
        val expected = bytesOf(input.duplicate())
        val processor = processor(AudioSettings(), 6, C.ENCODING_PCM_16BIT)
        processor.queueInput(input)
        assertArrayEquals(expected, bytesOf(processor.output))
    }

    @Test
    fun boostProcesses16BitThroughFloat() {
        val input = ByteBuffer.allocateDirect(8).order(ByteOrder.nativeOrder()).apply {
            putShort(1000)
            putShort(-2000)
            putShort(1000)
            putShort(-2000)
            flip()
        }
        val processor = processor(AudioSettings(boost = 150), 2, C.ENCODING_PCM_16BIT)
        processor.queueInput(input)
        val out = processor.output.order(ByteOrder.nativeOrder()).asShortBuffer()
        assertEquals(1500.0, out.get(0).toDouble(), 1.0)
        assertEquals(-3000.0, out.get(1).toDouble(), 1.0)
    }

    @Test
    fun downmixChangesTheOutputFormat() {
        val processor = processor(AudioSettings(downmix = AudioSettings.DOWNMIX_STEREO), 6, C.ENCODING_PCM_FLOAT)
        assertEquals(6, processor.configuredInputChannels)
        assertEquals(2, processor.configuredOutputChannels)
        processor.queueInput(floatBuffer(floatArrayOf(0.1f, 0.2f, 0f, 0f, 0f, 0f)))
        val out = floatsOf(processor.output)
        assertEquals(2, out.size)
        assertEquals(0.1, out[0].toDouble(), 1e-5)
        assertEquals(0.2, out[1].toDouble(), 1e-5)
        assertEquals(6, processor.outputChannelsFor(SoundConfig()))
    }

    @Test
    fun positiveDelayWritesSilenceFirst() {
        val delayFrames = framesOf(100)
        val processor = processor(AudioSettings(delayMs = 100), 1, C.ENCODING_PCM_FLOAT)
        processor.queueInput(floatBuffer(FloatArray(10) { 0.5f }))
        val out = floatsOf(processor.output)
        assertEquals(delayFrames + 10, out.size)
        assertTrue(out.take(delayFrames).all { it == 0f })
        assertTrue(out.drop(delayFrames).all { it == 0.5f })
        // The delay is in place, so the next buffer passes as it is.
        processor.queueInput(floatBuffer(FloatArray(10) { 0.25f }))
        assertEquals(10, floatsOf(processor.output).size)
    }

    private companion object {
        const val RATE = 48000
    }

    @Test
    fun negativeDelayDropsFrames() {
        val dropFrames = framesOf(50)
        val first = dropFrames - 400
        val processor = processor(AudioSettings(delayMs = -50), 1, C.ENCODING_PCM_FLOAT)
        processor.queueInput(floatBuffer(FloatArray(first) { 0.1f }))
        assertEquals(0, floatsOf(processor.output).size)
        // The rest of the drop comes off the front of the next buffer.
        processor.queueInput(floatBuffer(FloatArray(2000) { it.toFloat() }))
        val out = floatsOf(processor.output)
        assertEquals(2000 - 400, out.size)
        assertEquals(400f, out[0])
    }

    @Test
    fun flushAppliesTheDelayAgain() {
        val processor = processor(AudioSettings(delayMs = 25), 1, C.ENCODING_PCM_FLOAT)
        processor.queueInput(floatBuffer(FloatArray(4) { 1f }))
        assertEquals(framesOf(25) + 4, floatsOf(processor.output).size)
        processor.flush(AudioProcessor.StreamMetadata.DEFAULT)
        processor.queueInput(floatBuffer(FloatArray(4) { 1f }))
        assertEquals(framesOf(25) + 4, floatsOf(processor.output).size)
    }
}
