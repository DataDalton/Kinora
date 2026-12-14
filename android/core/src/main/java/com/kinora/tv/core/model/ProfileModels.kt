package com.kinora.tv.core.model

import kotlinx.serialization.Serializable

/**
 * A viewer profile as GET /profiles lists it. GET /profiles/active adds chosen, profileCount,
 * minutesWatchedToday and blockedReason, which stay null in the list.
 */
@Serializable
data class ViewerProfile(
    val id: Long,
    val name: String,
    val avatar: String = "user",
    val color: String = "#3b82f6",
    val hasPin: Boolean = false,
    val isKids: Boolean = false,
    val maxAge: Int? = null,
    val dailyMinutes: Int? = null,
    // HH:MM in the server's time zone.
    val bedtimeStart: String? = null,
    val bedtimeEnd: String? = null,
    val autoplayNext: Boolean = true,
    val autoSkipIntro: Boolean = false,
    val autoSkipCredits: Boolean = false,
    val stillWatchingAfter: Int = 3,
    val hdrMode: String = "auto",
    val toneMapping: String = "auto",
    val maxQuality: String = "original",
    val remoteMaxQuality: String = "original",
    val startInWatchMode: Boolean = false,
    val audioLanguage: String? = null,
    val subtitleLanguage: String? = null,
    @Serializable(with = LooseStringMapSerializer::class)
    val subtitleStyle: Map<String, String> = emptyMap(),
    val ambientMode: Boolean = false,
    val spoilerFree: Boolean = false,
    // How many trailers of unwatched library titles play before a movie, 0 for none.
    val cinemaTrailers: Int = 0,
    // The player's audio, picture and music defaults, full, and the profile's custom equalizer presets.
    val playerSettings: PlayerSettings = PlayerSettings(),
    val eqPresets: List<EqPreset> = emptyList(),
    val isDefault: Boolean = false,
    val active: Boolean = false,
    val createdAt: String? = null,
    val updatedAt: String? = null,
    val chosen: Boolean? = null,
    val profileCount: Int? = null,
    val minutesWatchedToday: Int? = null,
    val blockedReason: String? = null,
)

@Serializable
data class SelectProfileRequest(val pin: String? = null)
