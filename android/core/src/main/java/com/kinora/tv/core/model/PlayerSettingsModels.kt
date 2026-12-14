package com.kinora.tv.core.model

import com.kinora.tv.core.api.KinoraJson
import kotlinx.serialization.KSerializer
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.MapSerializer
import kotlinx.serialization.builtins.serializer
import kotlinx.serialization.descriptors.PrimitiveKind
import kotlinx.serialization.descriptors.PrimitiveSerialDescriptor
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.encoding.Decoder
import kotlinx.serialization.encoding.Encoder
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonDecoder
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * The equalizer of the audio settings. preset is a built-in id, custom:<id> for a saved custom
 * preset, or custom for bands that match no named preset. bands holds the gains of the ten
 * bands in dB, lowest first.
 */
@Serializable
data class EqSettings(val preset: String = EqPresets.FLAT, val bands: List<Double> = EqPresets.FLAT_BANDS) {
    val isFlat: Boolean get() = bands.all { it == 0.0 }

    /** Ten bands, each between the band limits and rounded to one decimal. */
    fun normalized(): EqSettings {
        val fixed = (0 until EqPresets.BAND_COUNT).map { index ->
            val gain = bands.getOrNull(index) ?: 0.0
            (gain.coerceIn(EqPresets.MIN_GAIN, EqPresets.MAX_GAIN) * 10).roundToInt() / 10.0
        }
        return EqSettings(preset, fixed)
    }
}

/**
 * The audio block of the player settings. Every default leaves the sound untouched, see
 * [isOff]. delayMs is positive when the sound plays later than the picture.
 */
@Serializable
data class AudioSettings(
    val dialog: String = DIALOG_OFF,
    val night: String = NIGHT_OFF,
    val leveling: Boolean = false,
    val eq: EqSettings = EqSettings(),
    val boost: Int = 100,
    val downmix: String = DOWNMIX_AUTO,
    val balance: Int = 0,
    val delayMs: Int = 0,
    val keepSurroundOverArc: Boolean = false,
) {
    /**
     * True when every value that changes the samples is at its default. Leveling and the delay
     * do not count, so with only those set a passed through track stays passed through.
     */
    val isOff: Boolean
        get() = dialog == DIALOG_OFF && night == NIGHT_OFF && eq.isFlat && boost == 100 && downmix == DOWNMIX_AUTO && balance == 0

    /** Every value inside its range and known to the player, unknown words back at their default. */
    fun normalized(): AudioSettings = copy(
        dialog = dialog.takeIf { it in DIALOG_LEVELS } ?: DIALOG_OFF,
        night = night.takeIf { it in NIGHT_LEVELS } ?: NIGHT_OFF,
        eq = eq.normalized(),
        boost = boost.coerceIn(MIN_BOOST, MAX_BOOST),
        downmix = downmix.takeIf { it in DOWNMIX_MODES } ?: DOWNMIX_AUTO,
        balance = balance.coerceIn(-MAX_BALANCE, MAX_BALANCE),
        delayMs = ((delayMs.coerceIn(-MAX_DELAY_MS, MAX_DELAY_MS) / DELAY_STEP_MS.toDouble()).roundToInt() * DELAY_STEP_MS),
    )

    companion object {
        const val DIALOG_OFF = "off"
        const val NIGHT_OFF = "off"
        const val DOWNMIX_AUTO = "auto"
        const val DOWNMIX_STEREO = "stereo"
        const val DOWNMIX_DIALOG_STEREO = "dialogStereo"
        const val DOWNMIX_MONO = "mono"
        val DIALOG_LEVELS = listOf(DIALOG_OFF, "low", "medium", "high")
        val NIGHT_LEVELS = listOf(NIGHT_OFF, "light", "strong")
        val DOWNMIX_MODES = listOf(DOWNMIX_AUTO, DOWNMIX_STEREO, DOWNMIX_DIALOG_STEREO, DOWNMIX_MONO)
        const val MIN_BOOST = 100
        const val MAX_BOOST = 200
        const val MAX_BALANCE = 100
        const val MAX_DELAY_MS = 2000
        const val DELAY_STEP_MS = 25
    }
}

/** The picture block. aspect is fit, fill, zoom, stretch, 4:3, 16:9 or 21:9. */
@Serializable
data class PictureSettings(
    val brightness: Int = 0,
    val contrast: Int = 0,
    val saturation: Int = 0,
    val aspect: String = ASPECT_FIT,
) {
    /** True when the colors are untouched, so no video effect runs. */
    val colorsAtDefault: Boolean get() = brightness == 0 && contrast == 0 && saturation == 0

    fun normalized(): PictureSettings = copy(
        brightness = brightness.coerceIn(-MAX_BRIGHTNESS, MAX_BRIGHTNESS),
        contrast = contrast.coerceIn(-MAX_CONTRAST, MAX_CONTRAST),
        saturation = saturation.coerceIn(-MAX_SATURATION, MAX_SATURATION),
        aspect = aspect.takeIf { it in ASPECTS } ?: ASPECT_FIT,
    )

    companion object {
        const val ASPECT_FIT = "fit"
        const val ASPECT_FILL = "fill"
        const val ASPECT_ZOOM = "zoom"
        const val ASPECT_STRETCH = "stretch"
        val ASPECTS = listOf(ASPECT_FIT, ASPECT_FILL, ASPECT_ZOOM, ASPECT_STRETCH, "4:3", "16:9", "21:9")
        const val MAX_BRIGHTNESS = 50
        const val MAX_CONTRAST = 50
        const val MAX_SATURATION = 100
    }
}

/** The music block, kept per profile. repeat is off, all or one. */
@Serializable
data class MusicSettings(val repeat: String = REPEAT_OFF, val shuffle: Boolean = false, val crossfadeSeconds: Int = 0) {
    fun normalized(): MusicSettings = copy(
        repeat = repeat.takeIf { it in REPEAT_MODES } ?: REPEAT_OFF,
        crossfadeSeconds = crossfadeSeconds.coerceIn(0, MAX_CROSSFADE_SECONDS),
    )

    companion object {
        const val REPEAT_OFF = "off"
        const val REPEAT_ALL = "all"
        const val REPEAT_ONE = "one"
        val REPEAT_MODES = listOf(REPEAT_OFF, REPEAT_ALL, REPEAT_ONE)
        const val MAX_CROSSFADE_SECONDS = 12
    }
}

/** A profile's player settings, every block full. The server merges what it stores with these defaults. */
@Serializable
data class PlayerSettings(
    val audio: AudioSettings = AudioSettings(),
    val picture: PictureSettings = PictureSettings(),
    val music: MusicSettings = MusicSettings(),
) {
    fun normalized(): PlayerSettings = PlayerSettings(audio.normalized(), picture.normalized(), music.normalized())

    /** The audio and picture blocks as a title's override sends them. */
    fun titleOverrideJson(): JsonObject = JsonObject(
        mapOf(
            "audio" to KinoraJson.encodeToJsonElement(AudioSettings.serializer(), audio),
            "picture" to KinoraJson.encodeToJsonElement(PictureSettings.serializer(), picture),
        ),
    )

    fun toJson(): JsonElement = KinoraJson.encodeToJsonElement(serializer(), this)
}

/** A custom equalizer preset saved to the profile. */
@Serializable
data class EqPreset(
    @Serializable(with = LooseStringSerializer::class) val id: String,
    val name: String = "",
    val bands: List<Double> = EqPresets.FLAT_BANDS,
) {
    val presetId: String get() = "${EqPresets.CUSTOM_PREFIX}$id"
}

/** The measured loudness of the session's audio stream, in LUFS, dBTP and LU. */
@Serializable
data class StreamLoudness(val integrated: Double? = null, val truePeak: Double? = null, val range: Double? = null)

/** A screenshot taken from a session's original file, as the server lists it. */
@Serializable
data class Screenshot(
    @Serializable(with = LooseStringSerializer::class) val id: String = "",
    val mediaType: String = "",
    val mediaId: Long = 0,
    val title: String = "",
    val position: Double = 0.0,
    val width: Int? = null,
    val height: Int? = null,
    val withSubtitles: Boolean = false,
    val createdAt: String? = null,
    val imageUrl: String? = null,
)

/** The built-in equalizer presets and the band layout, the same as the web player. */
object EqPresets {
    const val BAND_COUNT = 10
    const val MIN_GAIN = -12.0
    const val MAX_GAIN = 12.0
    const val FLAT = "flat"
    const val CUSTOM = "custom"
    const val CUSTOM_PREFIX = "custom:"

    /** The most custom presets a profile holds. The server refuses a list longer than this. */
    const val MAX_CUSTOM = 20

    /** Band centers in Hz. The first band is a low shelf, the last a high shelf, the rest peaking filters. */
    val FREQUENCIES = listOf(31.0, 62.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16000.0)
    const val PEAK_Q = 1.4
    val FLAT_BANDS: List<Double> = List(BAND_COUNT) { 0.0 }

    /** The built-in presets by id, in the order the menu lists them. */
    val BUILT_IN: Map<String, List<Double>> = linkedMapOf(
        FLAT to FLAT_BANDS,
        "voice" to listOf(-3.0, -2.0, -1.0, 0.0, 2.0, 4.0, 4.0, 3.0, 1.0, 0.0),
        "bassBoost" to listOf(6.0, 5.0, 4.0, 2.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        "trebleBoost" to listOf(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 2.0, 4.0, 5.0, 6.0),
        "smallSpeakers" to listOf(-4.0, -3.0, -1.0, 1.0, 2.0, 3.0, 3.0, 2.0, 1.0, 0.0),
        "headphones" to listOf(3.0, 2.0, 1.0, 0.0, -1.0, 0.0, 1.0, 2.0, 3.0, 2.0),
        "lateNight" to listOf(-4.0, -3.0, -2.0, 0.0, 1.0, 3.0, 3.0, 2.0, 0.0, -1.0),
    )

    val LABELS = mapOf(
        FLAT to "Flat (off)",
        "voice" to "Voice",
        "bassBoost" to "Bass boost",
        "trebleBoost" to "Treble boost",
        "smallSpeakers" to "Small speakers",
        "headphones" to "Headphones",
        "lateNight" to "Late night",
    )

    /** The bands of a preset id, built-in or custom, or null for an unknown id. */
    fun bandsOf(preset: String, custom: List<EqPreset>): List<Double>? =
        BUILT_IN[preset] ?: custom.firstOrNull { it.presetId == preset }?.bands

    /**
     * The preset id for edited bands, the named preset they equal or custom. Built-in presets
     * win over custom ones with the same bands.
     */
    fun presetFor(bands: List<Double>, custom: List<EqPreset>): String {
        fun same(other: List<Double>) = other.size == bands.size && other.indices.all { abs(other[it] - bands[it]) < GAIN_TOLERANCE }
        BUILT_IN.entries.firstOrNull { same(it.value) }?.let { return it.key }
        custom.firstOrNull { same(it.bands) }?.let { return it.presetId }
        return CUSTOM
    }

    /** The name a preset id shows. */
    fun label(preset: String, custom: List<EqPreset>): String = LABELS[preset]
        ?: custom.firstOrNull { it.presetId == preset }?.name?.ifBlank { null }
        ?: "Custom"

    private const val GAIN_TOLERANCE = 0.05
}

/** The gain volume leveling applies for a stream's measured loudness, in dB, null when it is off or unmeasured. */
/**
 * Changes to a profile's custom preset list, sent whole as the profile's eqPresets. A new preset
 * goes without an id, which the server assigns.
 */
object EqPresetEdits {
    /** True when the list has room for one more preset. */
    fun canAdd(existing: List<EqPreset>): Boolean = existing.size < EqPresets.MAX_CUSTOM

    /** The first free name of the form Custom and a number, counting on from the list's size. */
    fun nextName(existing: List<EqPreset>): String {
        val names = existing.map { it.name }.toSet()
        return generateSequence(existing.size + 1) { it + 1 }.map { "Custom $it" }.first { it !in names }
    }

    /** The list with a new preset of these bands added at the end, null when the list is full. */
    fun withAdded(existing: List<EqPreset>, name: String, bands: List<Double>): JsonArray? {
        if (!canAdd(existing)) return null
        val added = JsonObject(mapOf("name" to JsonPrimitive(name), "bands" to JsonArray(bands.map(::JsonPrimitive))))
        return JsonArray(existing.map(::presetJson) + added)
    }

    /** The list without the preset whose menu id is presetId. */
    fun without(existing: List<EqPreset>, presetId: String): JsonArray =
        JsonArray(existing.filter { it.presetId != presetId }.map(::presetJson))

    private fun presetJson(preset: EqPreset): JsonElement = KinoraJson.encodeToJsonElement(EqPreset.serializer(), preset)
}

object Leveling {
    const val TARGET_LUFS = -20.0
    const val MAX_GAIN_DB = 12.0

    fun gainDb(enabled: Boolean, loudness: StreamLoudness?): Double? {
        val integrated = loudness?.integrated ?: return null
        if (!enabled || integrated.isNaN()) return null
        return (TARGET_LUFS - integrated).coerceIn(-MAX_GAIN_DB, MAX_GAIN_DB)
    }
}

/**
 * Reads a string that the server may send as a JSON string or number, such as an id that is
 * an integer on one server and a text on another.
 */
object LooseStringSerializer : KSerializer<String> {
    override val descriptor: SerialDescriptor = PrimitiveSerialDescriptor("LooseString", PrimitiveKind.STRING)

    override fun deserialize(decoder: Decoder): String {
        val json = decoder as? JsonDecoder ?: return decoder.decodeString()
        return (json.decodeJsonElement() as? JsonPrimitive)?.contentOrNull.orEmpty()
    }

    override fun serialize(encoder: Encoder, value: String) = encoder.encodeString(value)
}

/** A map of strings whose values may arrive as JSON strings, numbers or booleans, such as a subtitle style. */
object LooseStringMapSerializer : KSerializer<Map<String, String>> {
    private val delegate = MapSerializer(String.serializer(), String.serializer())
    override val descriptor: SerialDescriptor = delegate.descriptor

    override fun deserialize(decoder: Decoder): Map<String, String> {
        val json = decoder as? JsonDecoder ?: return delegate.deserialize(decoder)
        val element = json.decodeJsonElement() as? JsonObject ?: return emptyMap()
        return element.mapNotNull { (key, value) -> (value as? JsonPrimitive)?.contentOrNull?.let { key to it } }.toMap()
    }

    override fun serialize(encoder: Encoder, value: Map<String, String>) = delegate.serialize(encoder, value)
}
