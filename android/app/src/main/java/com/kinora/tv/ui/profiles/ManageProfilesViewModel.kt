package com.kinora.tv.ui.profiles

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.model.EqPreset
import com.kinora.tv.core.model.PlayerSettings
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.player.SubtitleStyles
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.describeError
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.IOException

/** What happens to the PIN when the editor saves. */
enum class PinChange { Keep, Set, Remove }

/** The editor's copy of a profile. id is null for a new profile. */
data class ProfileDraft(
    val id: Long? = null,
    val originalName: String = "",
    val hadPin: Boolean = false,
    val name: String = "",
    val avatar: String = "smile",
    val color: String = DEFAULT_COLOR,
    val isKids: Boolean = false,
    val maxAge: Int = DEFAULT_MAX_AGE,
    val dailyMinutes: Int = 0,
    val bedtimeStart: String? = null,
    val bedtimeEnd: String = DEFAULT_BEDTIME_END,
    val autoplayNext: Boolean = true,
    val autoSkipIntro: Boolean = false,
    val autoSkipCredits: Boolean = false,
    val stillWatchingAfter: Int = 3,
    val startInWatchMode: Boolean = false,
    val audioLanguage: String = "",
    val subtitleLanguage: String = "",
    val ambientMode: Boolean = false,
    val spoilerFree: Boolean = false,
    val cinemaTrailers: Int = 0,
    val subtitleStyle: Map<String, String> = DEFAULT_SUBTITLE_STYLE,
    val playerSettings: PlayerSettings = PlayerSettings(),
    val eqPresets: List<EqPreset> = emptyList(),
    // The values the editor opened with, so a save sends these blocks only when they changed.
    val originalSubtitleStyle: Map<String, String> = DEFAULT_SUBTITLE_STYLE,
    val originalPlayerSettings: PlayerSettings = PlayerSettings(),
    val hdrMode: String = "auto",
    val toneMapping: String = "auto",
    val maxQuality: String = "original",
    val remoteMaxQuality: String = "original",
    val pinChange: PinChange = PinChange.Keep,
    val newPin: String = "",
    val useAccountPassword: Boolean = false,
    val currentSecret: String = "",
) {
    val isNew: Boolean get() = id == null

    companion object {
        const val DEFAULT_COLOR = "#3b82f6"
        const val DEFAULT_MAX_AGE = 12
        const val DEFAULT_BEDTIME_END = "07:00"
        val DEFAULT_SUBTITLE_STYLE = SubtitleStyles.DEFAULT

        fun of(profile: ViewerProfile) = ProfileDraft(
            id = profile.id,
            originalName = profile.name,
            hadPin = profile.hasPin,
            name = profile.name,
            avatar = profile.avatar,
            color = profile.color,
            isKids = profile.isKids,
            maxAge = profile.maxAge ?: DEFAULT_MAX_AGE,
            dailyMinutes = profile.dailyMinutes ?: 0,
            bedtimeStart = profile.bedtimeStart,
            bedtimeEnd = profile.bedtimeEnd ?: DEFAULT_BEDTIME_END,
            autoplayNext = profile.autoplayNext,
            autoSkipIntro = profile.autoSkipIntro,
            autoSkipCredits = profile.autoSkipCredits,
            stillWatchingAfter = profile.stillWatchingAfter,
            startInWatchMode = profile.startInWatchMode,
            audioLanguage = profile.audioLanguage.orEmpty(),
            subtitleLanguage = profile.subtitleLanguage.orEmpty(),
            ambientMode = profile.ambientMode,
            spoilerFree = profile.spoilerFree,
            cinemaTrailers = profile.cinemaTrailers,
            subtitleStyle = DEFAULT_SUBTITLE_STYLE + profile.subtitleStyle,
            playerSettings = profile.playerSettings.normalized(),
            eqPresets = profile.eqPresets,
            originalSubtitleStyle = DEFAULT_SUBTITLE_STYLE + profile.subtitleStyle,
            originalPlayerSettings = profile.playerSettings.normalized(),
            hdrMode = profile.hdrMode,
            toneMapping = profile.toneMapping,
            maxQuality = profile.maxQuality,
            remoteMaxQuality = profile.remoteMaxQuality,
        )
    }
}

data class ManageProfilesState(
    val profiles: LoadState<List<ViewerProfile>> = LoadState.Loading,
    val draft: ProfileDraft? = null,
    val saving: Boolean = false,
    val error: String? = null,
    val confirmDelete: Boolean = false,
)

/** Manage profiles, the account's profiles and the editor that creates, changes and deletes them. */
class ManageProfilesViewModel(private val api: KinoraApi, private val onChanged: () -> Unit = {}) : ViewModel() {
    private val state = MutableStateFlow(ManageProfilesState())
    val uiState: StateFlow<ManageProfilesState> = state.asStateFlow()

    init {
        load()
    }

    fun load() {
        viewModelScope.launch {
            try {
                val profiles = api.profiles()
                state.update { it.copy(profiles = LoadState.Ready(profiles)) }
            } catch (_: IOException) {
                if (state.value.profiles !is LoadState.Ready) state.update { it.copy(profiles = LoadState.Failed("Profiles could not be loaded.")) }
            }
        }
    }

    fun edit(profile: ViewerProfile) = state.update { it.copy(draft = ProfileDraft.of(profile), error = null, confirmDelete = false) }

    fun create() = state.update { it.copy(draft = ProfileDraft(), error = null, confirmDelete = false) }

    fun close() = state.update { it.copy(draft = null, error = null, confirmDelete = false) }

    fun change(transform: (ProfileDraft) -> ProfileDraft) = state.update { current ->
        current.draft?.let { current.copy(draft = transform(it)) } ?: current
    }

    fun askDelete(ask: Boolean) = state.update { it.copy(confirmDelete = ask) }

    fun save() {
        val draft = state.value.draft ?: return
        if (state.value.saving) return
        validate(draft)?.let { message ->
            state.update { it.copy(error = message) }
            return
        }
        state.update { it.copy(saving = true, error = null) }
        viewModelScope.launch {
            try {
                if (draft.id == null) {
                    val created = api.createProfile(body(draft, creating = true))
                    val styled = draft.subtitleStyle != ProfileDraft.DEFAULT_SUBTITLE_STYLE
                    val tuned = draft.playerSettings != PlayerSettings()
                    if (styled || tuned) {
                        api.updateProfile(
                            created.id,
                            buildJsonObject {
                                if (styled) put("subtitleStyle", SubtitleStyles.toJson(draft.subtitleStyle))
                                if (tuned) put("playerSettings", draft.playerSettings.toJson())
                            },
                        )
                    }
                } else {
                    api.updateProfile(draft.id, body(draft, creating = false))
                }
                state.update { it.copy(draft = null) }
                onChanged()
                load()
            } catch (error: IOException) {
                state.update { it.copy(error = describeError(error, "The profile could not be saved.")) }
            } finally {
                state.update { it.copy(saving = false) }
            }
        }
    }

    fun delete() {
        val id = state.value.draft?.id ?: return
        if (state.value.saving) return
        state.update { it.copy(saving = true, error = null, confirmDelete = false) }
        viewModelScope.launch {
            try {
                api.deleteProfile(id)
                state.update { it.copy(draft = null) }
                onChanged()
                load()
            } catch (error: IOException) {
                state.update { it.copy(error = describeError(error, "The profile could not be deleted.")) }
            } finally {
                state.update { it.copy(saving = false) }
            }
        }
    }

    companion object {
        const val MAX_PROFILES = 8
        const val MAX_NAME = 50

        /** The web editor's checks, run before anything is sent. */
        fun validate(draft: ProfileDraft): String? = when {
            draft.name.isBlank() -> "Give the profile a name."
            draft.pinChange == PinChange.Set && !PIN_PATTERN.matches(draft.newPin) -> "The PIN needs 4 to 8 digits."
            draft.hadPin && draft.pinChange != PinChange.Keep && draft.currentSecret.isBlank() ->
                if (draft.useAccountPassword) "Enter the account password to change the PIN." else "Enter the current PIN to change it."
            else -> null
        }

        private val PIN_PATTERN = Regex("^[0-9]{4,8}$")

        /**
         * The fields the editor sends. A change sends cleared limits as null so the server removes
         * them. The subtitle style and player settings go only when changed in this edit, and a
         * new profile leaves them for a follow-up change, as the web does.
         */
        fun body(draft: ProfileDraft, creating: Boolean): JsonObject = buildJsonObject {
            put("name", draft.name.trim())
            put("avatar", draft.avatar)
            put("color", draft.color)
            put("isKids", draft.isKids)
            put("maxAge", if (draft.isKids) JsonPrimitive(draft.maxAge) else JsonNull)
            put("dailyMinutes", if (draft.dailyMinutes > 0) JsonPrimitive(draft.dailyMinutes) else JsonNull)
            put("bedtimeStart", draft.bedtimeStart?.let(::JsonPrimitive) ?: JsonNull)
            put("bedtimeEnd", if (draft.bedtimeStart != null) JsonPrimitive(draft.bedtimeEnd) else JsonNull)
            put("autoplayNext", draft.autoplayNext)
            put("autoSkipIntro", draft.autoSkipIntro)
            put("autoSkipCredits", draft.autoSkipCredits)
            put("stillWatchingAfter", draft.stillWatchingAfter)
            put("startInWatchMode", draft.startInWatchMode)
            put("ambientMode", draft.ambientMode)
            put("spoilerFree", draft.spoilerFree)
            put("cinemaTrailers", draft.cinemaTrailers)
            put("audioLanguage", draft.audioLanguage.ifEmpty { null }?.let(::JsonPrimitive) ?: JsonNull)
            put("subtitleLanguage", draft.subtitleLanguage.ifEmpty { null }?.let(::JsonPrimitive) ?: JsonNull)
            put("hdrMode", draft.hdrMode)
            put("toneMapping", draft.toneMapping)
            put("maxQuality", draft.maxQuality)
            put("remoteMaxQuality", draft.remoteMaxQuality)
            // Each block goes only when this edit changed it, so a change made on another device stays.
            if (!creating && draft.subtitleStyle != draft.originalSubtitleStyle) put("subtitleStyle", SubtitleStyles.toJson(draft.subtitleStyle))
            if (!creating && draft.playerSettings != draft.originalPlayerSettings) put("playerSettings", draft.playerSettings.toJson())
            when (draft.pinChange) {
                PinChange.Keep -> Unit
                PinChange.Set -> put("pin", draft.newPin)
                PinChange.Remove -> put("pin", JsonNull)
            }
            if (draft.hadPin && draft.pinChange != PinChange.Keep) {
                put(if (draft.useAccountPassword) "password" else "currentPin", draft.currentSecret)
            }
        }

        /** The summary under a profile's name, such as Kids, age 12 and under · 90 minutes a day. */
        fun summary(profile: ViewerProfile): String = listOfNotNull(
            if (profile.isKids) profile.maxAge?.let { "Kids, age $it and under" } ?: "Kids" else null,
            profile.dailyMinutes?.let { "$it minutes a day" },
            profile.bedtimeStart?.let { "Bedtime $it" },
            if (profile.startInWatchMode) "Starts in Watch mode" else null,
        ).joinToString(" · ")
    }
}
