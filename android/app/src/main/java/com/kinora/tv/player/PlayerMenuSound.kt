package com.kinora.tv.player

import com.kinora.tv.core.model.AudioSettings
import com.kinora.tv.core.model.EqPresetEdits
import com.kinora.tv.core.model.EqPresets
import com.kinora.tv.core.model.Leveling
import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.core.model.MusicSettings
import com.kinora.tv.core.model.PictureSettings
import com.kinora.tv.core.playback.FrameStep
import com.kinora.tv.core.playback.formatTimecode
import com.kinora.tv.ui.icons.LucideIcons
import kotlin.math.abs
import kotlin.math.roundToInt

/** Labels and steps of the audio, picture, music and tool pages. */
object SoundLabels {
    val DIALOG = mapOf("off" to "Off", "low" to "Low", "medium" to "Medium", "high" to "High")
    val NIGHT = mapOf("off" to "Off", "light" to "Light", "strong" to "Strong")
    val DOWNMIX = mapOf(
        AudioSettings.DOWNMIX_AUTO to "As the output allows",
        AudioSettings.DOWNMIX_STEREO to "Stereo",
        AudioSettings.DOWNMIX_DIALOG_STEREO to "Stereo with clear dialog",
        AudioSettings.DOWNMIX_MONO to "Mono",
    )
    val ASPECT = mapOf(
        PictureSettings.ASPECT_FIT to "Fit",
        PictureSettings.ASPECT_FILL to "Fill the screen",
        PictureSettings.ASPECT_ZOOM to "Zoom",
        PictureSettings.ASPECT_STRETCH to "Stretch",
        "4:3" to "4:3",
        "16:9" to "16:9",
        "21:9" to "21:9",
    )
    val REPEAT = mapOf(MusicSettings.REPEAT_OFF to "Off", MusicSettings.REPEAT_ALL to "Every song", MusicSettings.REPEAT_ONE to "This song")

    const val BOOST_STEP = 10
    const val BALANCE_STEP = 10
    const val BRIGHTNESS_STEP = 5
    const val CONTRAST_STEP = 5
    const val SATURATION_STEP = 10
    const val EQ_STEP = 0.5

    fun signed(value: Int): String = if (value > 0) "+$value" else "$value"

    fun gain(db: Double): String = (if (db > 0) "+" else "") + "%.1f dB".format(db)

    fun balance(value: Int): String = when {
        value == 0 -> "Center"
        value < 0 -> "Left ${-value}"
        else -> "Right $value"
    }

    /** How far the sound moves, such as 125 ms later or 1.5 s earlier. */
    fun delay(ms: Int): String {
        if (ms == 0) return "In sync"
        val amount = abs(ms).let { if (it < 1000) "$it ms" else "%.2f s".format(it / 1000.0).replace(Regex("\\.?0+ s$"), " s") }
        return if (ms > 0) "Sound $amount later" else "Sound $amount earlier"
    }

    fun crossfade(seconds: Int): String = when (seconds) {
        0 -> "Off"
        1 -> "1 second"
        else -> "$seconds seconds"
    }

    fun frequency(hz: Double): String = if (hz >= 1000) "${(hz / 1000).let { if (it % 1.0 == 0.0) it.toInt().toString() else it.toString() }} kHz" else "${hz.toInt()} Hz"
}

/** The next value of a list, step places on, kept inside the list. */
fun <T> stepIn(options: List<T>, current: T, step: Int): T {
    val index = options.indexOf(current).coerceAtLeast(0)
    return options[(index + step).coerceIn(0, options.lastIndex)]
}

/** The next value of a list, wrapping round from the last to the first, for a press of OK. */
fun <T> cycle(options: List<T>, current: T): T = options[(options.indexOf(current) + 1).mod(options.size)]

/** The words the title switch uses, null when the playing item cannot hold its own settings. */
fun rememberLabel(state: PlayerUiState): String? {
    val session = state.session ?: return null
    if (session.showPreferences != null) return "Remember for this show"
    return if (session.media.mediaType == MediaTypes.MOVIE) "Remember for this movie" else null
}

private fun rememberItem(state: PlayerUiState, viewModel: PlayerMenuActions): MenuItem? {
    val label = rememberLabel(state) ?: return null
    val on = state.settingsRemembered
    return MenuItem(
        label,
        if (on) "Changes stay with this title" else "Changes save as this profile's default",
        LucideIcons.Pin,
        selected = on,
    ) { viewModel.setSettingsRemembered(!on) }
}

/** The sentence at the top of the audio page about where the sound is decoded. */
private fun routeLine(state: PlayerUiState): MenuItem {
    val output = state.audioOutput
    return when {
        output.serverAudio -> MenuItem("Surround from the server", "The server applies these settings and sends Dolby Digital 5.1", heading = true)
        output.passthrough -> MenuItem(
            "Passing through to the receiver",
            "Turning a setting on decodes the sound on this TV. Leveling and delay work while it decodes.",
            heading = true,
        )
        else -> MenuItem("Decoded on this TV", "Left and right change a value", heading = true)
    }
}

/** The audio settings page. A change that would end passthrough shows its cost first. */
fun soundItems(state: PlayerUiState, viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> = buildList {
    val audio = state.playerSettings.audio
    state.pendingAudio?.let { pending ->
        add(MenuItem("Before this applies", pending.costs.joinToString(". ").ifEmpty { null }, heading = true))
        if (pending.canDecode) add(MenuItem("Decode on this TV and apply", icon = LucideIcons.Check) { viewModel.confirmAudio() })
        if (pending.offersKeepSurround) {
            add(
                MenuItem("Keep surround over ARC instead", "The server applies the settings and sends Dolby Digital 5.1", LucideIcons.Server) {
                    viewModel.keepSurroundInstead()
                },
            )
        }
        add(MenuItem("Keep passing through", "Leaves the sound as it is", LucideIcons.X) { viewModel.cancelAudio() })
        return@buildList
    }
    add(routeLine(state))
    add(
        valueItem("Clear dialog", SoundLabels.DIALOG[audio.dialog] ?: audio.dialog, PlayerIcons.AudioLines, {
            viewModel.changeAudio { it.copy(dialog = cycle(AudioSettings.DIALOG_LEVELS, it.dialog)) }
        }) { step -> viewModel.changeAudio { it.copy(dialog = stepIn(AudioSettings.DIALOG_LEVELS, it.dialog, step)) } },
    )
    add(
        valueItem("Night mode", SoundLabels.NIGHT[audio.night] ?: audio.night, LucideIcons.Moon, {
            viewModel.changeAudio { it.copy(night = cycle(AudioSettings.NIGHT_LEVELS, it.night)) }
        }) { step -> viewModel.changeAudio { it.copy(night = stepIn(AudioSettings.NIGHT_LEVELS, it.night, step)) } },
    )
    add(MenuItem("Volume leveling", levelingLine(state), PlayerIcons.Volume2, selected = audio.leveling) { viewModel.changeAudio { it.copy(leveling = !it.leveling) } })
    add(
        MenuItem(
            "Equalizer",
            // Every band at zero reads Off, the same as the web player.
            if (audio.eq.isFlat) "Off" else EqPresets.label(audio.eq.preset, state.eqPresets),
            PlayerIcons.SlidersHorizontal,
            chevron = true,
        ) { open(MenuPage.EQUALIZER) },
    )
    add(
        valueItem("Volume boost", "${audio.boost}%", PlayerIcons.Volume2, null) { step ->
            viewModel.changeAudio { it.copy(boost = it.boost + step * SoundLabels.BOOST_STEP) }
        },
    )
    add(
        valueItem("Downmix", SoundLabels.DOWNMIX[audio.downmix] ?: audio.downmix, LucideIcons.Headphones, {
            viewModel.changeAudio { it.copy(downmix = cycle(AudioSettings.DOWNMIX_MODES, it.downmix)) }
        }) { step -> viewModel.changeAudio { it.copy(downmix = stepIn(AudioSettings.DOWNMIX_MODES, it.downmix, step)) } },
    )
    add(
        valueItem("Balance", SoundLabels.balance(audio.balance), LucideIcons.ArrowLeftRight, null) { step ->
            viewModel.changeAudio { it.copy(balance = it.balance + step * SoundLabels.BALANCE_STEP) }
        },
    )
    add(
        valueItem("Audio delay", SoundLabels.delay(audio.delayMs), LucideIcons.Clock, null) { step ->
            viewModel.changeAudio { it.copy(delayMs = it.delayMs + step * AudioSettings.DELAY_STEP_MS) }
        },
    )
    if (state.audioOutput.offersKeepSurround || audio.keepSurroundOverArc) {
        add(
            MenuItem(
                "Keep surround over ARC",
                "The server applies these settings and sends Dolby Digital 5.1, which this output passes on",
                LucideIcons.Server,
                selected = audio.keepSurroundOverArc,
            ) { viewModel.changeAudio { it.copy(keepSurroundOverArc = !it.keepSurroundOverArc) } },
        )
    }
    rememberItem(state, viewModel)?.let(::add)
    add(MenuItem("Reset audio settings", "Back to the defaults", LucideIcons.RotateCcw) { viewModel.resetAudio() })
}

private fun levelingLine(state: PlayerUiState): String {
    val loudness = state.session?.loudness?.integrated ?: return "Waits for this title's loudness to be measured"
    val gain = Leveling.gainDb(true, state.session.loudness) ?: 0.0
    return "Measured at ${"%.1f".format(loudness)} LUFS, plays ${SoundLabels.gain(gain)}"
}

/** The equalizer page, the presets and then one row per band. */
fun equalizerItems(state: PlayerUiState, viewModel: PlayerMenuActions): List<MenuItem> = buildList {
    val eq = state.playerSettings.audio.eq
    add(MenuItem("Presets", heading = true))
    EqPresets.BUILT_IN.keys.forEach { id ->
        add(MenuItem(EqPresets.LABELS[id] ?: id, selected = eq.preset == id) { viewModel.selectEqPreset(id) })
    }
    state.eqPresets.forEach { preset ->
        add(MenuItem(preset.name.ifBlank { "Custom" }, "Saved preset", selected = eq.preset == preset.presetId) { viewModel.selectEqPreset(preset.presetId) })
    }
    add(MenuItem("Bands", "Left and right change a band by half a dB", heading = true))
    EqPresets.FREQUENCIES.forEachIndexed { index, hz ->
        val gain = eq.bands.getOrElse(index) { 0.0 }
        add(valueItem(SoundLabels.frequency(hz), SoundLabels.gain(gain), null, null) { step -> viewModel.setEqBand(index, gain + step * SoundLabels.EQ_STEP) })
    }
    if (eq.preset == EqPresets.CUSTOM) {
        if (EqPresetEdits.canAdd(state.eqPresets)) {
            add(MenuItem("Save as a custom preset", "Keeps these bands on this profile", LucideIcons.Plus) { viewModel.saveEqPreset() })
        } else {
            // A heading row cannot be pressed, so the full list shows as a note in place of the button.
            add(MenuItem("Save as a custom preset", PlayerViewModel.EQ_LIST_FULL, heading = true))
        }
    }
    state.eqStatus?.let { add(MenuItem(it, heading = true)) }
    add(MenuItem("Reset to flat", icon = LucideIcons.RotateCcw) { viewModel.selectEqPreset(EqPresets.FLAT) })
    if (state.eqPresets.isNotEmpty()) {
        add(MenuItem("Remove a saved preset", "${state.eqPresets.size} of ${EqPresets.MAX_CUSTOM} saved", heading = true))
        state.eqPresets.forEach { preset ->
            add(MenuItem("Remove ${preset.name.ifBlank { "Custom" }}", icon = LucideIcons.Trash2) { viewModel.deleteEqPreset(preset.presetId) })
        }
    }
}

/** The picture page, colors and shape. */
fun pictureItems(state: PlayerUiState, viewModel: PlayerMenuActions): List<MenuItem> = buildList {
    val picture = state.playerSettings.picture
    add(MenuItem("Left and right change a value", heading = true))
    add(
        valueItem("Brightness", SoundLabels.signed(picture.brightness), LucideIcons.Sun, null) { step ->
            viewModel.changePicture { it.copy(brightness = it.brightness + step * SoundLabels.BRIGHTNESS_STEP) }
        },
    )
    add(
        valueItem("Contrast", SoundLabels.signed(picture.contrast), PlayerIcons.Contrast, null) { step ->
            viewModel.changePicture { it.copy(contrast = it.contrast + step * SoundLabels.CONTRAST_STEP) }
        },
    )
    add(
        valueItem("Saturation", SoundLabels.signed(picture.saturation), PlayerIcons.Palette, null) { step ->
            viewModel.changePicture { it.copy(saturation = it.saturation + step * SoundLabels.SATURATION_STEP) }
        },
    )
    add(
        valueItem("Shape", SoundLabels.ASPECT[picture.aspect] ?: picture.aspect, LucideIcons.MonitorPlay, {
            viewModel.changePicture { it.copy(aspect = cycle(PictureSettings.ASPECTS, it.aspect)) }
        }) { step -> viewModel.changePicture { it.copy(aspect = stepIn(PictureSettings.ASPECTS, it.aspect, step)) } },
    )
    rememberItem(state, viewModel)?.let(::add)
    add(MenuItem("Reset picture settings", "Back to the defaults", LucideIcons.RotateCcw) { viewModel.resetPicture() })
}

/** Frame step. OK on a row steps once, and left and right step back and forward on either row. */
fun frameStepItems(state: PlayerUiState, time: PlaybackTime, viewModel: PlayerMenuActions): List<MenuItem> = buildList {
    val fps = FrameStep.fps(state.session?.video?.frameRate)
    val frame = FrameStep.frameAt((time.position * 1000).toLong(), fps)
    val where = if (state.playing) "Steps pause playback" else "Paused at ${formatTimecode(time.position)} · frame $frame"
    add(MenuItem(where, "Left and right step one frame at ${"%.3f".format(fps).trimEnd('0').trimEnd('.')} frames a second", heading = true))
    add(MenuItem("Next frame", icon = LucideIcons.ChevronRight, adjust = viewModel::stepFrame) { viewModel.stepFrame(1) })
    add(MenuItem("Previous frame", icon = PlayerIcons.ChevronLeft, adjust = viewModel::stepFrame) { viewModel.stepFrame(-1) })
}

/** Saving the frame on screen to the account's screenshots. */
fun screenshotItems(state: PlayerUiState, viewModel: PlayerMenuActions): List<MenuItem> = buildList {
    state.screenshotStatus?.let { add(MenuItem(it, heading = true)) }
    add(MenuItem("Save this frame", "From the original file at full size", PlayerIcons.Camera) { viewModel.takeScreenshot(false) })
    val showing = state.burnedSubtitle != null || state.textSubtitleIndex != null
    if (showing) add(MenuItem("Save with the subtitle", "The subtitle showing is drawn in", LucideIcons.Captions) { viewModel.takeScreenshot(true) })
    add(MenuItem("Find them in Screenshots on the web", heading = true))
}

/** The repeat, shuffle and crossfade rows of a song's main page. */
fun musicItems(state: PlayerUiState, viewModel: PlayerMenuActions): List<MenuItem> = buildList {
    val music = state.playerSettings.music
    add(
        valueItem("Repeat", SoundLabels.REPEAT[music.repeat] ?: music.repeat, LucideIcons.Repeat, {
            viewModel.changeMusic { it.copy(repeat = cycle(MusicSettings.REPEAT_MODES, it.repeat)) }
        }) { step -> viewModel.changeMusic { it.copy(repeat = stepIn(MusicSettings.REPEAT_MODES, it.repeat, step)) } },
    )
    add(
        MenuItem("Shuffle", if (music.shuffle) "On, stays on for the next songs" else "Off", LucideIcons.Shuffle, selected = music.shuffle) {
            viewModel.changeMusic { it.copy(shuffle = !it.shuffle) }
        },
    )
    add(
        valueItem("Crossfade", SoundLabels.crossfade(music.crossfadeSeconds), PlayerIcons.AudioWaveform, null) { step ->
            viewModel.changeMusic { it.copy(crossfadeSeconds = it.crossfadeSeconds + step) }
        },
    )
}

/** What the remote's buttons do in the player. */
fun remoteKeyItems(): List<MenuItem> = REMOTE_KEYS.map { (key, action) -> MenuItem(key, action, heading = true) }

private val REMOTE_KEYS = listOf(
    "OK" to "Play and pause, or press the skip button while it shows",
    "Left and right" to "Back or forward 10 seconds",
    "Up or Menu" to "These options",
    "Down" to "Shows the controls",
    "Captions" to "Subtitles on and off",
    "Channel up and down" to "Subtitle delay, later and earlier",
    "4 and 6" to "Subtitle delay, earlier and later",
    "5" to "Subtitle delay back to zero",
    "1 and 3" to "Slower and faster",
    "2" to "Normal speed",
    "Step back and forward" to "One frame back or forward",
    "Next" to "The next episode or song",
)

/**
 * A row whose value left and right change. click runs on OK, adjust gets minus one for left and
 * one for right.
 */
fun valueItem(
    title: String,
    value: String,
    icon: androidx.compose.ui.graphics.vector.ImageVector?,
    click: (() -> Unit)?,
    adjust: (Int) -> Unit,
): MenuItem = MenuItem(title, icon = icon, value = value, adjust = adjust, onClick = click ?: {})

/** The rounded gain of a band after a step, inside the band limits. */
fun steppedGain(gain: Double): Double = ((gain.coerceIn(EqPresets.MIN_GAIN, EqPresets.MAX_GAIN)) * 10).roundToInt() / 10.0
