package com.kinora.tv.ui.profiles

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.tv.material3.Border
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.core.model.AudioSettings
import com.kinora.tv.core.model.EqPresets
import com.kinora.tv.core.model.EqSettings
import com.kinora.tv.core.model.MusicSettings
import com.kinora.tv.core.model.PictureSettings
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.player.SoundLabels
import com.kinora.tv.player.SubtitleStyles
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.browse.ToggleButton
import com.kinora.tv.ui.components.ConfirmDialog
import com.kinora.tv.ui.components.DropdownOption
import com.kinora.tv.ui.components.ErrorPanel
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.LocalWatchChrome
import com.kinora.tv.ui.components.ProfileAvatar
import com.kinora.tv.ui.components.SwitchRow
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.TvDropdown
import com.kinora.tv.ui.components.TvTextField
import com.kinora.tv.ui.components.WatchContentTop
import com.kinora.tv.ui.components.WatchScaffold
import com.kinora.tv.ui.components.avatarIcon
import com.kinora.tv.ui.components.focusBorder
import com.kinora.tv.ui.components.pageScroll
import com.kinora.tv.ui.components.profileColor
import com.kinora.tv.ui.components.requestFocusWhenPlaced
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan
import java.util.Locale

/**
 * Manage profiles, the web profile manager for the remote. The list of the account's profiles
 * opens the editor for one, or for a new one. A kids profile cannot manage profiles.
 */
@Composable
fun ManageProfilesScreen(viewModel: ManageProfilesViewModel, onDone: () -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val kids = LocalWatchChrome.current.profile?.isKids == true
    val listState = rememberLazyListState()
    BackHandler(enabled = state.draft != null) { viewModel.close() }

    WatchScaffold(TopSection.Profiles, listState.pageScroll()) {
        when {
            kids -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Text(
                    "Switch to a profile that is not a kids profile to manage profiles.",
                    style = MaterialTheme.typography.titleMedium,
                    color = KinoraColors.Muted,
                )
            }

            state.draft != null -> ProfileEditor(state, viewModel, listState)

            else -> when (val profiles = state.profiles) {
                LoadState.Loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { LoadingIndicator() }

                is LoadState.Failed -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    ErrorPanel(profiles.message, onRetry = viewModel::load)
                }

                is LoadState.Ready -> ProfileList(profiles.value, viewModel, onDone, listState)
            }
        }
    }
}

@Composable
private fun ProfileList(profiles: List<ViewerProfile>, viewModel: ManageProfilesViewModel, onDone: () -> Unit, listState: LazyListState) {
    val first = remember { FocusRequester() }
    var firstFocused by remember { mutableStateOf(false) }
    LaunchedEffect(profiles.firstOrNull()?.id) { first.requestFocusWhenPlaced { firstFocused } }
    LazyColumn(
        state = listState,
        contentPadding = PAGE_PADDING,
        verticalArrangement = Arrangement.spacedBy(12.dp),
        modifier = Modifier.fillMaxSize(),
    ) {
        item(key = "header") {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "Manage profiles",
                    style = MaterialTheme.typography.headlineMedium,
                    color = KinoraColors.Text,
                    modifier = Modifier.weight(1f),
                )
                KinoraButton("Done", onClick = onDone, icon = LucideIcons.Check)
            }
        }
        items(profiles, key = { it.id }) { profile ->
            val shape = RoundedCornerShape(12.dp)
            Surface(
                onClick = { viewModel.edit(profile) },
                shape = ClickableSurfaceDefaults.shape(shape),
                border = focusBorder(shape),
                scale = ClickableSurfaceDefaults.scale(focusedScale = 1.01f),
                colors = ClickableSurfaceDefaults.colors(
                    containerColor = KinoraColors.Surface,
                    contentColor = KinoraColors.Text,
                    focusedContainerColor = KinoraColors.SurfaceRaised,
                    focusedContentColor = KinoraColors.Text,
                ),
                modifier = Modifier
                    .fillMaxWidth()
                    .then(
                        if (profile == profiles.first()) {
                            Modifier.focusRequester(first).onFocusChanged { if (it.isFocused) firstFocused = true }
                        } else {
                            Modifier
                        },
                    ),
            ) {
                Row(Modifier.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
                    ProfileAvatar(profile, 56.dp)
                    Spacer(Modifier.width(16.dp))
                    Column(Modifier.weight(1f)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(profile.name, style = MaterialTheme.typography.titleMedium)
                            if (profile.hasPin) {
                                Spacer(Modifier.width(8.dp))
                                Icon(
                                    LucideIcons.Lock,
                                    contentDescription = "Has a PIN",
                                    tint = KinoraColors.Muted,
                                    modifier = Modifier.size(16.dp),
                                )
                            }
                        }
                        val summary = ManageProfilesViewModel.summary(profile)
                        if (summary.isNotEmpty()) Text(summary, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
                    }
                    Icon(LucideIcons.Pencil, contentDescription = "Edit ${profile.name}", modifier = Modifier.size(20.dp))
                }
            }
        }
        item(key = "add") {
            if (profiles.size < ManageProfilesViewModel.MAX_PROFILES) {
                KinoraButton("Add profile", onClick = viewModel::create, icon = LucideIcons.Plus)
            } else {
                Text("An account holds up to 8 profiles.", style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Muted)
            }
        }
    }
}

@Composable
private fun ProfileEditor(state: ManageProfilesState, viewModel: ManageProfilesViewModel, listState: LazyListState) {
    val draft = state.draft ?: return
    val profiles = (state.profiles as? LoadState.Ready)?.value.orEmpty()
    val nameFocus = remember { FocusRequester() }
    LaunchedEffect(draft.id) { nameFocus.requestFocusWhenPlaced { false } }
    val change = viewModel::change
    LazyColumn(
        state = listState,
        contentPadding = PAGE_PADDING,
        verticalArrangement = Arrangement.spacedBy(14.dp),
        modifier = Modifier.fillMaxSize(),
    ) {
        item(key = "title") {
            Row(verticalAlignment = Alignment.CenterVertically) {
                ProfileAvatar(ViewerProfile(id = 0, name = draft.name, avatar = draft.avatar, color = draft.color), 72.dp)
                Spacer(Modifier.width(16.dp))
                Text(
                    if (draft.isNew) "New profile" else "Edit ${draft.originalName}",
                    style = MaterialTheme.typography.headlineMedium,
                    color = KinoraColors.Text,
                )
            }
        }
        field("Name") {
            TvTextField(
                value = draft.name,
                onValueChange = { name -> change { it.copy(name = name.take(ManageProfilesViewModel.MAX_NAME)) } },
                placeholder = "Name",
                surfaceFocusRequester = nameFocus,
            )
        }
        field("Avatar") {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                AVATARS.forEach { avatar ->
                    Swatch(selected = draft.avatar == avatar, label = avatar, onClick = { change { it.copy(avatar = avatar) } }) {
                        Icon(avatarIcon(avatar), contentDescription = null, tint = Color.White, modifier = Modifier.size(22.dp))
                    }
                }
            }
        }
        field("Color") {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                COLORS.forEach { color ->
                    val chosen = draft.color.equals(color, ignoreCase = true)
                    Swatch(chosen, "Color $color", onClick = { change { it.copy(color = color) } }, round = true, fill = profileColor(color)) {
                        if (chosen) Icon(LucideIcons.Check, contentDescription = null, tint = Color.White, modifier = Modifier.size(18.dp))
                    }
                }
            }
        }
        card("limits") {
            SwitchRow(
                "Kids profile",
                draft.isKids,
                { kids -> change { it.copy(isKids = kids) } },
                hint = "Shows only titles rated for the age below and keeps the profile inside Watch mode.",
            )
            if (draft.isKids) {
                Choice("Maximum age rating", AGES.map { DropdownOption(it, "Rated for age $it and under") }, draft.maxAge) { age ->
                    change { it.copy(maxAge = age) }
                }
            }
            Choice("Daily watch time", DAILY.map { (minutes, label) -> DropdownOption(minutes, label) }, draft.dailyMinutes) { minutes ->
                change { it.copy(dailyMinutes = minutes) }
            }
            Choice(
                "Bedtime starts",
                listOf(DropdownOption<String?>(null, "No bedtime")) + halfHours(17, 23).map { DropdownOption<String?>(it, clockLabel(it)) },
                draft.bedtimeStart,
            ) { start -> change { it.copy(bedtimeStart = start) } }
            if (draft.bedtimeStart != null) {
                Choice("Bedtime ends", halfHours(5, 10).map { DropdownOption(it, clockLabel(it)) }, draft.bedtimeEnd) { end ->
                    change { it.copy(bedtimeEnd = end) }
                }
            }
        }
        card("playback") {
            SwitchRow("Play the next episode automatically", draft.autoplayNext, { on -> change { it.copy(autoplayNext = on) } })
            SwitchRow(
                "Skip intros automatically",
                draft.autoSkipIntro,
                { on -> change { it.copy(autoSkipIntro = on) } },
                hint = "Jumps past detected intros and recaps without pressing Skip.",
            )
            SwitchRow(
                "Skip credits automatically",
                draft.autoSkipCredits,
                { on -> change { it.copy(autoSkipCredits = on) } },
                hint = "Starts the next episode when the credits begin, or jumps past them when nothing follows.",
            )
            Choice(
                "Ask if anyone is still watching",
                STILL_WATCHING.map { DropdownOption(it, stillWatchingLabel(it)) },
                draft.stillWatchingAfter,
            ) { count -> change { it.copy(stillWatchingAfter = count) } }
            SwitchRow(
                "Start in Watch mode",
                draft.startInWatchMode,
                { on -> change { it.copy(startInWatchMode = on) } },
                hint = "Opening Kinora goes straight to Watch mode.",
            )
            Choice("Preferred audio language", listOf(DropdownOption("", "As the file sets it")) + languages(), draft.audioLanguage) { code ->
                change { it.copy(audioLanguage = code) }
            }
            Choice("Preferred subtitle language", listOf(DropdownOption("", "Off")) + languages(), draft.subtitleLanguage) { code ->
                change { it.copy(subtitleLanguage = code) }
            }
        }
        card("look") {
            SwitchRow(
                "Ambient light",
                draft.ambientMode,
                { on -> change { it.copy(ambientMode = on) } },
                hint = "Fills the space around the picture with soft colours taken from it.",
            )
            SwitchRow(
                "Hide spoilers",
                draft.spoilerFree,
                { on -> change { it.copy(spoilerFree = on) } },
                hint = "Blurs the stills and hides the descriptions of episodes this profile has not watched, " +
                    "and the seek previews ahead of the playing moment.",
            )
            Choice(
                "Trailers before a movie",
                (0..3).map { DropdownOption(it, if (it == 0) "Off" else if (it == 1) "1 trailer" else "$it trailers") },
                draft.cinemaTrailers,
            ) { count -> change { it.copy(cinemaTrailers = count) } }
        }
        card("subtitles") {
            Text("Subtitle style", style = MaterialTheme.typography.titleMedium, color = KinoraColors.Text)
            Text(
                "How text subtitles look in the player. Styled and picture subtitles keep the look of the file.",
                style = MaterialTheme.typography.bodySmall,
                color = KinoraColors.Muted,
            )
            SubtitleStyleFields(draft.subtitleStyle) { key, value -> change { it.copy(subtitleStyle = it.subtitleStyle + (key to value)) } }
        }
        card("playerDefaults") { PlayerDefaultsFields(draft, change) }
        card("picture") {
            Text("Picture", style = MaterialTheme.typography.titleMedium, color = KinoraColors.Text)
            Choice("HDR", HDR_MODES.map { (value, label) -> DropdownOption(value, label) }, draft.hdrMode) { mode ->
                change { it.copy(hdrMode = mode) }
            }
            Choice("Tone mapping", TONE_MAPS.map { (value, label) -> DropdownOption(value, label) }, draft.toneMapping) { map ->
                change { it.copy(toneMapping = map) }
            }
            Choice("Highest quality at home", QUALITY_OPTIONS, draft.maxQuality) { quality ->
                change { it.copy(maxQuality = quality) }
            }
            Choice("Highest quality away from home", QUALITY_OPTIONS, draft.remoteMaxQuality) { quality ->
                change { it.copy(remoteMaxQuality = quality) }
            }
            Text(
                "Videos above a limit are converted down to it. Smaller videos play as they are.",
                style = MaterialTheme.typography.bodySmall,
                color = KinoraColors.Muted,
            )
        }
        card("pin") { PinFields(draft, change) }
        item(key = "actions") {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                state.error?.let { Text(it, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Danger) }
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    KinoraButton(
                        if (draft.isNew) "Create profile" else "Save",
                        onClick = viewModel::save,
                        primary = true,
                        enabled = !state.saving,
                        icon = LucideIcons.Check,
                    )
                    KinoraButton("Cancel", onClick = viewModel::close)
                    if (!draft.isNew && profiles.size > 1) {
                        KinoraButton(
                            "Delete profile",
                            onClick = { viewModel.askDelete(true) },
                            icon = LucideIcons.Trash2,
                            enabled = !state.saving,
                        )
                    }
                }
            }
        }
    }
    if (state.confirmDelete) {
        ConfirmDialog(
            "Delete ${draft.originalName}?",
            "Its watch progress and settings are removed. The library stays as it is.",
            "Delete",
            onConfirm = viewModel::delete,
            onDismiss = { viewModel.askDelete(false) },
        )
    }
}

private fun LazyListScope.field(label: String, content: @Composable () -> Unit) {
    item(key = "field:$label") {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(label, style = MaterialTheme.typography.labelLarge, color = KinoraColors.Muted)
            content()
        }
    }
}

private fun LazyListScope.card(key: String, content: @Composable () -> Unit) {
    item(key = "card:$key") {
        Column(
            Modifier.fillMaxWidth().background(KinoraColors.Surface, RoundedCornerShape(14.dp)).padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) { content() }
    }
}

/** A labelled dropdown row of the editor. */
@Composable
private fun <T> Choice(label: String, options: List<DropdownOption<T>>, selected: T, onSelect: (T) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Text, modifier = Modifier.weight(1f))
        TvDropdown(options, selected, onSelect, width = 300.dp)
    }
}

/** A square or round tile to choose an avatar or a color, outlined when chosen. */
@Composable
private fun Swatch(
    selected: Boolean,
    label: String,
    onClick: () -> Unit,
    round: Boolean = false,
    fill: Color = KinoraColors.SurfaceRaised,
    content: @Composable () -> Unit,
) {
    val shape = if (round) CircleShape else RoundedCornerShape(10.dp)
    Surface(
        onClick = onClick,
        shape = ClickableSurfaceDefaults.shape(shape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.1f),
        border = ClickableSurfaceDefaults.border(
            border = Border(BorderStroke(2.dp, if (selected) Color.White else Color.Transparent), shape = shape),
            focusedBorder = Border(BorderStroke(3.dp, KinoraColors.Accent), shape = shape),
        ),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = if (selected && !round) KinoraColors.Accent else fill,
            focusedContainerColor = if (round) fill else KinoraColors.Accent,
        ),
        modifier = Modifier.size(44.dp).semantics { contentDescription = label },
    ) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { content() }
    }
}

@Composable
private fun SubtitleStyleFields(style: Map<String, String>, onChange: (String, String) -> Unit) {
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        SubtitleStyles.SIZES.forEach { (value, label) -> ToggleButton(label, style["size"] == value, onClick = { onChange("size", value) }) }
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        SubtitleStyles.POSITIONS.forEach { (value, label) ->
            ToggleButton(label, style["position"] == value, onClick = { onChange("position", value) })
        }
        Spacer(Modifier.width(12.dp))
        SubtitleStyles.BACKGROUNDS.forEach { (value, label) ->
            ToggleButton(label, style["background"] == value, onClick = { onChange("background", value) })
        }
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        SubtitleStyles.COLORS.forEach { (value, label) ->
            val chosen = style["color"].equals(value, ignoreCase = true)
            Swatch(chosen, label, onClick = { onChange("color", value) }, round = true, fill = profileColor(value)) {
                if (chosen) Icon(LucideIcons.Check, contentDescription = null, tint = Color.Black, modifier = Modifier.size(18.dp))
            }
        }
    }
    if (SubtitleStyles.boxed(style)) {
        val boxColor = SubtitleStyles.boxColor(style)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("Box color", style = MaterialTheme.typography.titleSmall, color = KinoraColors.Text)
            Spacer(Modifier.width(4.dp))
            SubtitleStyles.BOX_COLORS.forEach { (value, label) ->
                val chosen = boxColor == value
                Swatch(chosen, "Box $label", onClick = { onChange(SubtitleStyles.BOX_COLOR_KEY, value) }, round = true, fill = profileColor(value)) {
                    if (chosen) Icon(LucideIcons.Check, contentDescription = null, tint = checkTint(value), modifier = Modifier.size(18.dp))
                }
            }
        }
        Choice(
            "Box opacity",
            (0..SubtitleStyles.BOX_OPACITY_MAX step SubtitleStyles.BOX_OPACITY_STEP).map { DropdownOption(it, "$it%") },
            SubtitleStyles.boxOpacity(style).let { it - it % SubtitleStyles.BOX_OPACITY_STEP },
        ) { opacity -> onChange(SubtitleStyles.BOX_OPACITY_KEY, opacity.toString()) }
    }
    Choice("Font", SubtitleStyles.FONTS.map { (value, label) -> DropdownOption(value, label) }, SubtitleStyles.font(style)) { font ->
        onChange(SubtitleStyles.FONT_KEY, font)
    }
    Choice(
        "Free size",
        listOf(DropdownOption<Int?>(null, "By the size")) +
            (SubtitleStyles.SIZE_PERCENT_MIN..SubtitleStyles.SIZE_PERCENT_MAX step SUBTITLE_SIZE_STEP).map { DropdownOption<Int?>(it, "$it%") },
        SubtitleStyles.sizePercent(style)?.let { it - it % SUBTITLE_SIZE_STEP },
    ) { size -> onChange(SubtitleStyles.SIZE_PERCENT_KEY, size?.toString().orEmpty()) }
    Choice(
        "Height",
        listOf(DropdownOption<Int?>(null, "By position")) +
            (0..SubtitleStyles.POSITION_PERCENT_MAX step SUBTITLE_HEIGHT_STEP).map { DropdownOption<Int?>(it, "$it% above the bottom") },
        SubtitleStyles.positionPercent(style)?.let { it - it % SUBTITLE_HEIGHT_STEP },
    ) { height -> onChange(SubtitleStyles.POSITION_PERCENT_KEY, height?.toString().orEmpty()) }
    Choice(
        "Left to right",
        listOf(DropdownOption<Int?>(null, "Centered")) +
            (0..SubtitleStyles.HORIZONTAL_PERCENT_MAX step SubtitleStyles.HORIZONTAL_PERCENT_STEP)
                .filter { it != SubtitleStyles.CENTER_PERCENT }
                .map { DropdownOption<Int?>(it, SubtitleStyles.horizontalLabel(it)) },
        SubtitleStyles.horizontalPercent(style)?.let { it - it % SubtitleStyles.HORIZONTAL_PERCENT_STEP }?.takeIf { it != SubtitleStyles.CENTER_PERCENT },
    ) { across -> onChange(SubtitleStyles.HORIZONTAL_PERCENT_KEY, across?.toString().orEmpty()) }
    Box(Modifier.fillMaxWidth().background(Color.Black, RoundedCornerShape(10.dp)).padding(16.dp), contentAlignment = Alignment.Center) {
        val color = profileColor(style["color"] ?: "#ffffff")
        val boxed = style["background"] == "box"
        Text(
            "Subtitles will look like this",
            style = MaterialTheme.typography.titleMedium,
            color = color,
            modifier = if (boxed) Modifier.background(Color(SubtitleStyles.boxArgb(style))).padding(horizontal = 6.dp) else Modifier,
        )
    }
}

/**
 * The profile's player settings, the ones the player starts with on every title that does not
 * remember its own. The player changes them too as they are adjusted while watching.
 */
@Composable
private fun PlayerDefaultsFields(draft: ProfileDraft, change: ((ProfileDraft) -> ProfileDraft) -> Unit) {
    val settings = draft.playerSettings
    val audio = settings.audio
    val picture = settings.picture
    val music = settings.music
    fun audio(transform: (AudioSettings) -> AudioSettings) = change { it.copy(playerSettings = it.playerSettings.copy(audio = transform(it.playerSettings.audio))) }
    fun picture(transform: (PictureSettings) -> PictureSettings) =
        change { it.copy(playerSettings = it.playerSettings.copy(picture = transform(it.playerSettings.picture))) }
    fun music(transform: (MusicSettings) -> MusicSettings) = change { it.copy(playerSettings = it.playerSettings.copy(music = transform(it.playerSettings.music))) }
    fun labels(map: Map<String, String>) = map.map { (value, label) -> DropdownOption(value, label) }

    Text("Player defaults", style = MaterialTheme.typography.titleMedium, color = KinoraColors.Text)
    Text(
        "How the player starts for this profile. A show or movie set to remember its own settings keeps them.",
        style = MaterialTheme.typography.bodySmall,
        color = KinoraColors.Muted,
    )
    Choice("Clear dialog", labels(SoundLabels.DIALOG), audio.dialog) { level -> audio { it.copy(dialog = level) } }
    Choice("Night mode", labels(SoundLabels.NIGHT), audio.night) { level -> audio { it.copy(night = level) } }
    SwitchRow(
        "Volume leveling",
        audio.leveling,
        { on -> audio { it.copy(leveling = on) } },
        hint = "Brings quiet and loud titles to the same loudness.",
    )
    val eqOptions = EqPresets.LABELS.map { (id, label) -> DropdownOption(id, label) } +
        draft.eqPresets.map { DropdownOption(it.presetId, it.name) } +
        (if (audio.eq.preset == EqPresets.CUSTOM) listOf(DropdownOption(EqPresets.CUSTOM, "Custom")) else emptyList())
    Choice("Equalizer", eqOptions, audio.eq.preset) { preset ->
        EqPresets.bandsOf(preset, draft.eqPresets)?.let { bands -> audio { it.copy(eq = EqSettings(preset, bands)) } }
    }
    Choice(
        "Volume boost",
        (AudioSettings.MIN_BOOST..AudioSettings.MAX_BOOST step SoundLabels.BOOST_STEP).map { DropdownOption(it, if (it == 100) "Off" else "$it%") },
        audio.boost - audio.boost % SoundLabels.BOOST_STEP,
    ) { boost -> audio { it.copy(boost = boost) } }
    Choice("Downmix", labels(SoundLabels.DOWNMIX), audio.downmix) { mode -> audio { it.copy(downmix = mode) } }
    Choice(
        "Balance",
        (-AudioSettings.MAX_BALANCE..AudioSettings.MAX_BALANCE step SoundLabels.BALANCE_STEP).map { DropdownOption(it, SoundLabels.balance(it)) },
        audio.balance - audio.balance % SoundLabels.BALANCE_STEP,
    ) { balance -> audio { it.copy(balance = balance) } }
    Choice(
        "Audio delay",
        (-AudioSettings.MAX_DELAY_MS..AudioSettings.MAX_DELAY_MS step PROFILE_DELAY_STEP_MS).map { DropdownOption(it, SoundLabels.delay(it)) },
        audio.delayMs - audio.delayMs % PROFILE_DELAY_STEP_MS,
    ) { delay -> audio { it.copy(delayMs = delay) } }
    SwitchRow(
        "Keep surround over ARC",
        audio.keepSurroundOverArc,
        { on -> audio { it.copy(keepSurroundOverArc = on) } },
        hint = "On a TV output that takes only stereo, the server applies the audio settings and sends 5.1 Dolby Digital.",
    )
    Choice(
        "Brightness",
        (-PictureSettings.MAX_BRIGHTNESS..PictureSettings.MAX_BRIGHTNESS step SoundLabels.BRIGHTNESS_STEP).map { DropdownOption(it, SoundLabels.signed(it)) },
        picture.brightness - picture.brightness % SoundLabels.BRIGHTNESS_STEP,
    ) { value -> picture { it.copy(brightness = value) } }
    Choice(
        "Contrast",
        (-PictureSettings.MAX_CONTRAST..PictureSettings.MAX_CONTRAST step SoundLabels.CONTRAST_STEP).map { DropdownOption(it, SoundLabels.signed(it)) },
        picture.contrast - picture.contrast % SoundLabels.CONTRAST_STEP,
    ) { value -> picture { it.copy(contrast = value) } }
    Choice(
        "Saturation",
        (-PictureSettings.MAX_SATURATION..PictureSettings.MAX_SATURATION step SoundLabels.SATURATION_STEP).map { DropdownOption(it, SoundLabels.signed(it)) },
        picture.saturation - picture.saturation % SoundLabels.SATURATION_STEP,
    ) { value -> picture { it.copy(saturation = value) } }
    Choice("Shape", labels(SoundLabels.ASPECT), picture.aspect) { aspect -> picture { it.copy(aspect = aspect) } }
    Choice("Repeat songs", labels(SoundLabels.REPEAT), music.repeat) { repeat -> music { it.copy(repeat = repeat) } }
    SwitchRow("Shuffle songs", music.shuffle, { on -> music { it.copy(shuffle = on) } })
    Choice(
        "Crossfade between songs",
        (0..MusicSettings.MAX_CROSSFADE_SECONDS).map { DropdownOption(it, SoundLabels.crossfade(it)) },
        music.crossfadeSeconds,
    ) { seconds -> music { it.copy(crossfadeSeconds = seconds) } }
}

@Composable
private fun PinFields(draft: ProfileDraft, change: ((ProfileDraft) -> ProfileDraft) -> Unit) {
    Text("PIN", style = MaterialTheme.typography.titleMedium, color = KinoraColors.Text)
    Text(
        if (draft.hadPin) "This profile asks for a PIN when someone opens it." else "Ask for a PIN when someone opens this profile.",
        style = MaterialTheme.typography.bodySmall,
        color = KinoraColors.Muted,
    )
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        val pick = { pin: PinChange -> change { it.copy(pinChange = pin) } }
        ToggleButton(if (draft.hadPin) "Keep PIN" else "No PIN", draft.pinChange == PinChange.Keep, onClick = { pick(PinChange.Keep) })
        ToggleButton(if (draft.hadPin) "Change PIN" else "Set a PIN", draft.pinChange == PinChange.Set, onClick = { pick(PinChange.Set) })
        if (draft.hadPin) ToggleButton("Remove PIN", draft.pinChange == PinChange.Remove, onClick = { pick(PinChange.Remove) })
    }
    if (draft.pinChange == PinChange.Set) {
        TvTextField(
            value = draft.newPin,
            onValueChange = { pin -> change { it.copy(newPin = pin.filter(Char::isDigit).take(8)) } },
            placeholder = "New PIN",
            keyboardType = KeyboardType.NumberPassword,
            secret = true,
        )
        Text("4 to 8 digits.", style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
    }
    if (draft.hadPin && draft.pinChange != PinChange.Keep) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            val usePassword = { password: Boolean -> change { it.copy(useAccountPassword = password, currentSecret = "") } }
            ToggleButton("Use the current PIN", !draft.useAccountPassword, onClick = { usePassword(false) })
            ToggleButton("Use the account password", draft.useAccountPassword, onClick = { usePassword(true) })
        }
        TvTextField(
            value = draft.currentSecret,
            onValueChange = { secret -> change { it.copy(currentSecret = secret) } },
            placeholder = if (draft.useAccountPassword) "Account password" else "Current PIN",
            keyboardType = if (draft.useAccountPassword) KeyboardType.Password else KeyboardType.NumberPassword,
            secret = true,
        )
    }
}

/** The steps of the subtitle free size and height lists, in percent. */
private const val SUBTITLE_SIZE_STEP = 10
private const val SUBTITLE_HEIGHT_STEP = 5

/** The step of the audio delay list, a multiple of the player's own step. */
private const val PROFILE_DELAY_STEP_MS = 50

/** A check mark that shows on a light or a dark swatch. */
private fun checkTint(color: String): Color = if (color == "#ffffff" || color == "#ffff00") Color.Black else Color.White

private fun stillWatchingLabel(count: Int) = when (count) {
    0 -> "Never"
    1 -> "After 1 episode in a row"
    else -> "After $count episodes in a row"
}

/** Times every half hour from the first hour to the last, as HH:MM. */
private fun halfHours(first: Int, last: Int): List<String> =
    (first..last).flatMap { listOf("%02d:00".format(it), "%02d:30".format(it)) }

/** 17:30 as 5:30 PM. */
private fun clockLabel(time: String): String {
    val (hour, minute) = time.split(":").map { it.toInt() }
    val suffix = if (hour < 12) "AM" else "PM"
    val twelve = if (hour % 12 == 0) 12 else hour % 12
    return "%d:%02d %s".format(twelve, minute, suffix)
}

/** Every two letter language by its English name. */
private fun languages(): List<DropdownOption<String>> = Locale.getISOLanguages()
    .map { code -> DropdownOption(code, Locale.forLanguageTag(code).getDisplayLanguage(Locale.ENGLISH)) }
    .filter { it.label.isNotBlank() && it.label != it.value }
    .sortedBy { it.label }

private val PAGE_PADDING = PaddingValues(
    start = Overscan.horizontal,
    end = Overscan.horizontal,
    top = WatchContentTop + 8.dp,
    bottom = Overscan.vertical + 24.dp,
)

// The avatars and colors of the web editor, in its order.
private val AVATARS = listOf(
    "user", "smile", "star", "heart", "cat", "dog", "rabbit", "bird", "fish",
    "rocket", "ghost", "crown", "gamepad-2", "music", "sun", "moon", "flower", "zap",
)
private val COLORS = listOf("#3b82f6", "#a855f7", "#ec4899", "#ef4444", "#f97316", "#eab308", "#22c55e", "#14b8a6", "#06b6d4", "#64748b")
private val AGES = listOf(3, 6, 7, 9, 10, 12, 13, 14, 15, 16, 17)
private val DAILY = listOf(
    0 to "No limit", 30 to "30 minutes a day", 45 to "45 minutes a day", 60 to "1 hour a day",
    90 to "1 hour 30 minutes a day", 120 to "2 hours a day", 180 to "3 hours a day", 240 to "4 hours a day",
)
private val STILL_WATCHING = listOf(0, 1, 2, 3, 4, 5, 6, 8, 10)
private val HDR_MODES = listOf("auto" to "Automatic", "alwaysSdr" to "Always standard dynamic range", "preferHdr" to "Prefer HDR")
private val TONE_MAPS = listOf(
    "auto" to "Automatic", "bt.2390" to "BT.2390", "bt.2446a" to "BT.2446a", "spline" to "Spline",
    "hable" to "Hable", "mobius" to "Mobius", "reinhard" to "Reinhard",
)
private val QUALITIES = listOf("original" to "Original", "2160" to "4K", "1440" to "1440p", "1080" to "1080p", "720" to "720p", "480" to "480p")
private val QUALITY_OPTIONS = QUALITIES.map { (value, label) -> DropdownOption(value, label) }
