package com.kinora.tv.player.audio

import com.kinora.tv.core.model.AudioSettings
import com.kinora.tv.core.model.EqPresets
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.log10
import kotlin.math.max
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt

/** What the sound chain applies: the audio settings and the leveling gain in dB, null when leveling is off or unmeasured. */
data class SoundConfig(val settings: AudioSettings = AudioSettings(), val levelingDb: Double? = null) {
    /** True when the chain changes samples. The delay alone moves them but leaves them as they are. */
    val processes: Boolean get() = !settings.isOff || levelingDb != null
}

/** Decibels to a linear gain. */
fun dbToGain(db: Double): Double = 10.0.pow(db / 20.0)

/** A linear level to decibels, with silence at a very low floor. */
fun gainToDb(gain: Double): Double = 20.0 * log10(max(gain, 1e-9))

/**
 * The roles of the channels of interleaved PCM in Android's order. L and R are the front pair,
 * C the center, LFE the low frequency channel, SL and SR the surrounds on each side and SC a
 * back center.
 */
enum class ChannelRole { L, R, C, LFE, SL, SR, SC }

object ChannelLayouts {
    /** The roles of each channel for a channel count, in the order Android and Media3 interleave them. */
    fun roles(channels: Int): List<ChannelRole> = when (channels) {
        1 -> listOf(ChannelRole.C)
        2 -> listOf(ChannelRole.L, ChannelRole.R)
        3 -> listOf(ChannelRole.L, ChannelRole.R, ChannelRole.C)
        4 -> listOf(ChannelRole.L, ChannelRole.R, ChannelRole.SL, ChannelRole.SR)
        5 -> listOf(ChannelRole.L, ChannelRole.R, ChannelRole.C, ChannelRole.SL, ChannelRole.SR)
        6 -> listOf(ChannelRole.L, ChannelRole.R, ChannelRole.C, ChannelRole.LFE, ChannelRole.SL, ChannelRole.SR)
        7 -> listOf(ChannelRole.L, ChannelRole.R, ChannelRole.C, ChannelRole.LFE, ChannelRole.SL, ChannelRole.SR, ChannelRole.SC)
        8 -> listOf(
            ChannelRole.L, ChannelRole.R, ChannelRole.C, ChannelRole.LFE,
            ChannelRole.SL, ChannelRole.SR, ChannelRole.SL, ChannelRole.SR,
        )
        else -> List(channels) { index -> if (index % 2 == 0) ChannelRole.L else ChannelRole.R }
    }

    /** True when the layout has a center channel next to a front pair, the case dialog lifts the center. */
    fun hasCenter(channels: Int): Boolean = channels >= 3 && ChannelRole.C in roles(channels)

    /** The channels the chain puts out for an input count and downmix. Every downmix but auto gives a pair. */
    fun outputChannels(inputChannels: Int, downmix: String): Int =
        if (downmix == AudioSettings.DOWNMIX_AUTO || inputChannels < 1) inputChannels else 2
}

/**
 * A second order filter from the Audio EQ Cookbook, run in direct form one per channel. The
 * coefficients are normalized by a0.
 */
class Biquad private constructor(private val b0: Double, private val b1: Double, private val b2: Double, private val a1: Double, private val a2: Double, channels: Int) {
    private val x1 = DoubleArray(channels)
    private val x2 = DoubleArray(channels)
    private val y1 = DoubleArray(channels)
    private val y2 = DoubleArray(channels)

    fun process(sample: Double, channel: Int): Double {
        val out = b0 * sample + b1 * x1[channel] + b2 * x2[channel] - a1 * y1[channel] - a2 * y2[channel]
        x2[channel] = x1[channel]
        x1[channel] = sample
        y2[channel] = y1[channel]
        y1[channel] = out
        return out
    }

    fun reset() {
        x1.fill(0.0)
        x2.fill(0.0)
        y1.fill(0.0)
        y2.fill(0.0)
    }

    /** The filter's gain in dB at a frequency, for checking a design. */
    fun responseDb(frequency: Double, sampleRate: Int): Double {
        val w = 2 * PI * frequency / sampleRate
        val cos1 = cos(w)
        val sin1 = sin(w)
        val cos2 = cos(2 * w)
        val sin2 = sin(2 * w)
        val numRe = b0 + b1 * cos1 + b2 * cos2
        val numIm = -(b1 * sin1 + b2 * sin2)
        val denRe = 1 + a1 * cos1 + a2 * cos2
        val denIm = -(a1 * sin1 + a2 * sin2)
        val num = numRe * numRe + numIm * numIm
        val den = denRe * denRe + denIm * denIm
        return 10 * log10(num / den)
    }

    companion object {
        /** A peaking filter of gainDb around frequency with the given Q. */
        fun peaking(frequency: Double, q: Double, gainDb: Double, sampleRate: Int, channels: Int): Biquad {
            val a = 10.0.pow(gainDb / 40)
            val w = 2 * PI * safeFrequency(frequency, sampleRate) / sampleRate
            val alpha = sin(w) / (2 * q)
            val a0 = 1 + alpha / a
            return Biquad(
                (1 + alpha * a) / a0,
                (-2 * cos(w)) / a0,
                (1 - alpha * a) / a0,
                (-2 * cos(w)) / a0,
                (1 - alpha / a) / a0,
                channels,
            )
        }

        /** A low shelf of gainDb below frequency, with a shelf slope of one. */
        fun lowShelf(frequency: Double, gainDb: Double, sampleRate: Int, channels: Int): Biquad {
            val a = 10.0.pow(gainDb / 40)
            val w = 2 * PI * safeFrequency(frequency, sampleRate) / sampleRate
            val alpha = sin(w) / 2 * sqrt(2.0)
            val cosW = cos(w)
            val twoRootAAlpha = 2 * sqrt(a) * alpha
            val a0 = (a + 1) + (a - 1) * cosW + twoRootAAlpha
            return Biquad(
                a * ((a + 1) - (a - 1) * cosW + twoRootAAlpha) / a0,
                2 * a * ((a - 1) - (a + 1) * cosW) / a0,
                a * ((a + 1) - (a - 1) * cosW - twoRootAAlpha) / a0,
                -2 * ((a - 1) + (a + 1) * cosW) / a0,
                ((a + 1) + (a - 1) * cosW - twoRootAAlpha) / a0,
                channels,
            )
        }

        /** A high shelf of gainDb above frequency, with a shelf slope of one. */
        fun highShelf(frequency: Double, gainDb: Double, sampleRate: Int, channels: Int): Biquad {
            val a = 10.0.pow(gainDb / 40)
            val w = 2 * PI * safeFrequency(frequency, sampleRate) / sampleRate
            val alpha = sin(w) / 2 * sqrt(2.0)
            val cosW = cos(w)
            val twoRootAAlpha = 2 * sqrt(a) * alpha
            val a0 = (a + 1) - (a - 1) * cosW + twoRootAAlpha
            return Biquad(
                a * ((a + 1) + (a - 1) * cosW + twoRootAAlpha) / a0,
                -2 * a * ((a - 1) + (a + 1) * cosW) / a0,
                a * ((a + 1) + (a - 1) * cosW - twoRootAAlpha) / a0,
                2 * ((a - 1) - (a + 1) * cosW) / a0,
                ((a + 1) - (a - 1) * cosW - twoRootAAlpha) / a0,
                channels,
            )
        }

        /** Keeps a center frequency below the Nyquist limit of low sample rates. */
        private fun safeFrequency(frequency: Double, sampleRate: Int): Double = frequency.coerceAtMost(sampleRate * NYQUIST_SHARE)

        private const val NYQUIST_SHARE = 0.45
    }
}

/**
 * The night mode compressor. A soft knee gain computer works on the loudest channel of each
 * frame, so every channel gets the same gain and the image stays in place, then the gain is
 * smoothed with the attack and release times and the makeup gain is added.
 */
class Compressor(
    private val thresholdDb: Double,
    private val ratio: Double,
    private val kneeDb: Double,
    attackMs: Double,
    releaseMs: Double,
    private val makeupDb: Double,
    sampleRate: Int,
) {
    private val attack = exp(-1.0 / (attackMs / 1000.0 * sampleRate))
    private val release = exp(-1.0 / (releaseMs / 1000.0 * sampleRate))
    private var envelopeDb = 0.0

    /** The gain reduction in dB, zero or below, for an input level in dB. */
    fun reductionDb(levelDb: Double): Double {
        val over = levelDb - thresholdDb
        val out = when {
            2 * over < -kneeDb -> levelDb
            2 * abs(over) <= kneeDb -> levelDb + (1 / ratio - 1) * (over + kneeDb / 2).pow(2) / (2 * kneeDb)
            else -> thresholdDb + over / ratio
        }
        return out - levelDb
    }

    /** The linear gain for a frame whose loudest sample is peak. */
    fun gainFor(peak: Double): Double {
        val target = reductionDb(gainToDb(peak))
        val coefficient = if (target < envelopeDb) attack else release
        envelopeDb = coefficient * envelopeDb + (1 - coefficient) * target
        return dbToGain(envelopeDb + makeupDb)
    }

    fun reset() {
        envelopeDb = 0.0
    }

    companion object {
        fun forNight(level: String, sampleRate: Int): Compressor? = when (level) {
            "light" -> Compressor(-24.0, 3.0, 6.0, 10.0, 250.0, 4.0, sampleRate)
            "strong" -> Compressor(-30.0, 6.0, 6.0, 5.0, 200.0, 8.0, sampleRate)
            else -> null
        }
    }
}

/**
 * The limiter at the end of the chain. The gain drops at once to what keeps the loudest channel
 * of a frame at the threshold and recovers over the release time, so no sample goes past the
 * threshold.
 */
class Limiter(private val threshold: Double, releaseMs: Double, sampleRate: Int) {
    private val release = exp(-1.0 / (releaseMs / 1000.0 * sampleRate))
    private var gain = 1.0

    fun gainFor(peak: Double): Double {
        val needed = if (peak > threshold) threshold / peak else 1.0
        gain = if (needed < gain) needed else needed + (gain - needed) * release
        return gain
    }

    fun reset() {
        gain = 1.0
    }

    companion object {
        val THRESHOLD = dbToGain(-1.0)
        const val RELEASE_MS = 80.0
    }
}

/**
 * The player's sound processing in 32-bit float, the same math as the web player: dialog gains
 * per channel, the downmix, the equalizer, the night mode compressor, leveling and boost,
 * balance, and the limiter last. One chain serves one stream format, and [process] runs on the
 * audio thread.
 */
class SoundChain(val sampleRate: Int, val inputChannels: Int, val outputChannels: Int, val config: SoundConfig) {
    private val settings = config.settings
    private val inRoles = ChannelLayouts.roles(inputChannels)
    private val dialogLevel = AudioSettings.DIALOG_LEVELS.indexOf(settings.dialog).coerceAtLeast(0)
    private val centered = ChannelLayouts.hasCenter(inputChannels)

    // Dialog with a center: +3, +6 or +9 dB on the center and -1, -2 or -3 dB on the rest but LFE.
    private val centerGain = dbToGain(3.0 * dialogLevel)
    private val sideGain = dbToGain(-1.0 * dialogLevel)

    // Dialog without a center: mid +2, +4 or +6 dB and side -2, -4 or -6 dB, with a presence peak.
    private val midGain = dbToGain(2.0 * dialogLevel)
    private val sideMsGain = dbToGain(-2.0 * dialogLevel)
    private val presence = if (dialogLevel > 0 && !centered) {
        Biquad.peaking(PRESENCE_HZ, PRESENCE_Q, 1.0 + dialogLevel, sampleRate, inputChannels)
    } else {
        null
    }
    private val eq: List<Biquad> = settings.eq.bands.mapIndexedNotNull { index, gain ->
        if (gain == 0.0) return@mapIndexedNotNull null
        val frequency = EqPresets.FREQUENCIES[index]
        when (index) {
            0 -> Biquad.lowShelf(frequency, gain, sampleRate, outputChannels)
            EqPresets.BAND_COUNT - 1 -> Biquad.highShelf(frequency, gain, sampleRate, outputChannels)
            else -> Biquad.peaking(frequency, EqPresets.PEAK_Q, gain, sampleRate, outputChannels)
        }
    }
    private val compressor = Compressor.forNight(settings.night, sampleRate)
    private val linearGain = (config.levelingDb?.let(::dbToGain) ?: 1.0) * settings.boost / 100.0
    private val limiter = Limiter(Limiter.THRESHOLD, Limiter.RELEASE_MS, sampleRate)
    private val downmix = settings.downmix.takeIf { ChannelLayouts.outputChannels(inputChannels, it) == outputChannels }
        ?: AudioSettings.DOWNMIX_AUTO
    private val frameIn = DoubleArray(inputChannels)
    private val frameOut = DoubleArray(outputChannels)

    // Equal-power panning of the final pair, as Web Audio's stereo panner does it.
    private val pan = settings.balance / 100.0

    /** Processes frames of interleaved samples from input into output, which holds outputChannels per frame. */
    fun process(input: FloatArray, inputOffset: Int, frames: Int, output: FloatArray, outputOffset: Int) {
        for (frame in 0 until frames) {
            val base = inputOffset + frame * inputChannels
            for (channel in 0 until inputChannels) frameIn[channel] = input[base + channel].toDouble()
            applyDialog()
            mix()
            for (filter in eq) {
                for (channel in 0 until outputChannels) frameOut[channel] = filter.process(frameOut[channel], channel)
            }
            var gain = linearGain
            compressor?.let { gain *= it.gainFor(peakOf(frameOut)) }
            for (channel in 0 until outputChannels) frameOut[channel] *= gain
            applyBalance()
            val limit = limiter.gainFor(peakOf(frameOut))
            val target = outputOffset + frame * outputChannels
            for (channel in 0 until outputChannels) {
                output[target + channel] = (frameOut[channel] * limit).coerceIn(-Limiter.THRESHOLD, Limiter.THRESHOLD).toFloat()
            }
        }
    }

    fun reset() {
        presence?.reset()
        eq.forEach(Biquad::reset)
        compressor?.reset()
        limiter.reset()
    }

    private fun applyDialog() {
        if (dialogLevel == 0) return
        if (centered) {
            for (channel in 0 until inputChannels) {
                when (inRoles[channel]) {
                    ChannelRole.C -> frameIn[channel] *= centerGain
                    ChannelRole.LFE -> Unit
                    else -> frameIn[channel] *= sideGain
                }
            }
            return
        }
        if (inputChannels >= 2) {
            val mid = (frameIn[0] + frameIn[1]) / 2 * midGain
            val side = (frameIn[0] - frameIn[1]) / 2 * sideMsGain
            frameIn[0] = mid + side
            frameIn[1] = mid - side
        }
        presence?.let { filter ->
            for (channel in 0 until minOf(inputChannels, 2)) frameIn[channel] = filter.process(frameIn[channel], channel)
        }
    }

    /** Copies the frame to the output layout, folding it down when a downmix is chosen. */
    private fun mix() {
        if (downmix == AudioSettings.DOWNMIX_AUTO) {
            for (channel in 0 until outputChannels) frameOut[channel] = frameIn[channel]
            return
        }
        val dialogStereo = downmix == AudioSettings.DOWNMIX_DIALOG_STEREO
        val center = if (dialogStereo) 1.0 else MINUS_3_DB
        val surround = if (dialogStereo) MINUS_6_DB else MINUS_3_DB
        var left = 0.0
        var right = 0.0
        if (inputChannels == 1) {
            left = frameIn[0]
            right = frameIn[0]
        } else {
            for (channel in 0 until inputChannels) {
                val sample = frameIn[channel]
                when (inRoles[channel]) {
                    ChannelRole.L -> left += sample
                    ChannelRole.R -> right += sample
                    ChannelRole.C -> {
                        left += sample * center
                        right += sample * center
                    }
                    ChannelRole.SL -> left += sample * surround
                    ChannelRole.SR -> right += sample * surround
                    ChannelRole.SC -> {
                        left += sample * surround * MINUS_3_DB
                        right += sample * surround * MINUS_3_DB
                    }
                    ChannelRole.LFE -> Unit
                }
            }
        }
        if (downmix == AudioSettings.DOWNMIX_MONO) {
            val mono = (left + right) * MINUS_3_DB
            left = mono
            right = mono
        }
        frameOut[0] = left
        frameOut[1] = right
    }

    private fun applyBalance() {
        if (pan == 0.0 || outputChannels < 2) return
        val left = frameOut[0]
        val right = frameOut[1]
        if (pan <= 0) {
            val x = (pan + 1) * PI / 2
            frameOut[0] = left + right * cos(x)
            frameOut[1] = right * sin(x)
        } else {
            val x = pan * PI / 2
            frameOut[0] = left * cos(x)
            frameOut[1] = right + left * sin(x)
        }
    }

    private fun peakOf(frame: DoubleArray): Double {
        var peak = 0.0
        for (sample in frame) peak = max(peak, abs(sample))
        return peak
    }

    companion object {
        private val MINUS_3_DB = dbToGain(-3.0)
        private val MINUS_6_DB = dbToGain(-6.0)
        private const val PRESENCE_HZ = 2500.0
        private const val PRESENCE_Q = 1.0
    }
}
