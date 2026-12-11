package com.kinora.tv.updater

import android.os.SystemClock
import android.text.format.DateUtils
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.addPathNodes
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.Notice
import com.kinora.tv.ui.components.ProgressBar
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import kotlinx.coroutines.delay

/** The Updates part of Settings with the newest version, its release notes and the install steps. */
@Composable
fun UpdateSection(manager: UpdateManager, modifier: Modifier = Modifier) {
    val state by manager.uiState.collectAsStateWithLifecycle()
    val primaryButton = remember { FocusRequester() }
    var sectionFocused by remember { mutableStateOf(false) }
    var focusLostAt by remember { mutableLongStateOf(0L) }
    var focusPending by remember { mutableStateOf(false) }
    val offer = state.offer
    val skipped = state.available?.takeIf { offer == null }
    // A focused button that leaves the screen as the update moves on hands the focus to the next step's main button.
    val step = listOf(offer?.version, skipped?.version, state.status::class)
    // A step without a button, such as Installing, keeps the handover for the step after it.
    LaunchedEffect(step) {
        if (focusPending || sectionFocused || SystemClock.uptimeMillis() - focusLostAt < FOCUS_HANDOVER_MILLIS) {
            focusPending = try {
                !primaryButton.requestFocus()
            } catch (_: IllegalStateException) {
                true
            }
        }
    }
    Column(
        modifier.fillMaxWidth().onFocusChanged {
            if (sectionFocused && !it.hasFocus) focusLostAt = SystemClock.uptimeMillis()
            sectionFocused = it.hasFocus
        },
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Updates", style = MaterialTheme.typography.headlineSmall, color = KinoraColors.Text)
        if (!state.enabled) {
            Notice("${state.storeName} keeps Kinora up to date on this TV.", LucideIcons.Info)
            return@Column
        }
        when {
            offer != null -> OfferDetails(offer, state.currentVersion, state.status, manager, primaryButton)

            skipped != null -> {
                Notice("Kinora ${skipped.version} is available. This version is skipped.", LucideIcons.Info)
                KinoraButton(
                    "Offer it again",
                    icon = LucideIcons.RotateCcw,
                    onClick = manager::unskip,
                    modifier = Modifier.focusRequester(primaryButton),
                )
            }

            else -> Notice(upToDateText(state), if (state.status == UpdateStatus.Checking) LucideIcons.LoaderCircle else LucideIcons.Check)
        }
        state.checkError?.let { Text(it, style = MaterialTheme.typography.bodyLarge, color = KinoraColors.Danger) }
        if (offer == null) {
            KinoraButton(
                if (state.status == UpdateStatus.Checking) "Checking" else "Check for updates",
                icon = LucideIcons.RefreshCw,
                onClick = manager::checkNow,
                modifier = if (skipped == null) Modifier.focusRequester(primaryButton) else Modifier,
            )
        }
    }
}

@Composable
private fun OfferDetails(
    release: AppRelease,
    currentVersion: String,
    status: UpdateStatus,
    manager: UpdateManager,
    primaryButton: FocusRequester,
) {
    Notice("Kinora ${release.version} is available. This TV has $currentVersion.", UpdateIcons.CircleArrowUp)
    val notes = remember(release.notes) { ReleaseNotes.plain(release.notes) }
    if (notes.isNotEmpty()) {
        Text(
            notes,
            style = MaterialTheme.typography.bodyLarge,
            color = KinoraColors.Muted,
            maxLines = NOTES_MAX_LINES,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.widthIn(max = 760.dp),
        )
    }
    when (status) {
        is UpdateStatus.Downloading -> {
            val total = status.total
            Column(Modifier.widthIn(max = 520.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                ProgressBar(if (total != null && total > 0) status.bytes.toFloat() / total else 0f)
                Text(
                    if (total != null) {
                        "Downloading ${ReleaseNotes.megabytes(status.bytes)} of ${ReleaseNotes.megabytes(total)}"
                    } else {
                        "Downloading ${ReleaseNotes.megabytes(status.bytes)}"
                    },
                    style = MaterialTheme.typography.bodyLarge,
                    color = KinoraColors.Muted,
                )
            }
            KinoraButton(
                "Cancel download",
                icon = LucideIcons.X,
                onClick = manager::cancelDownload,
                modifier = Modifier.focusRequester(primaryButton),
            )
        }

        UpdateStatus.NeedsPermission -> PermissionSteps(manager, primaryButton)

        UpdateStatus.Installing -> {
            Notice("Installing. Confirm the update on the screen Android shows.", LucideIcons.LoaderCircle)
        }

        else -> {
            if (status is UpdateStatus.Failed) {
                Text(status.message, style = MaterialTheme.typography.bodyLarge, color = KinoraColors.Danger)
            }
            Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                KinoraButton(
                    if (status is UpdateStatus.Failed) "Try again" else "Download and install",
                    icon = UpdateIcons.Download,
                    onClick = manager::downloadAndInstall,
                    modifier = Modifier.focusRequester(primaryButton),
                    primary = true,
                )
                KinoraButton("Skip this version", icon = UpdateIcons.SkipForward, onClick = { manager.skip(release.version) })
            }
        }
    }
}

/** Plain steps for allowing Kinora to install apps, with a button to the right settings screen. */
@Composable
private fun PermissionSteps(manager: UpdateManager, primaryButton: FocusRequester) {
    var noSettings by remember { mutableStateOf(false) }
    Text(
        "The update is downloaded and checked. Android needs your permission for Kinora to install apps. " +
            "Choose Open settings, turn on Kinora under Install unknown apps or Unknown sources, then press Back. " +
            "The install continues by itself.",
        style = MaterialTheme.typography.bodyLarge,
        color = KinoraColors.Text,
        modifier = Modifier.widthIn(max = 760.dp),
    )
    if (noSettings) {
        Text(
            "This TV did not open its settings. Open Settings from the TV's home screen, go to Apps, then Security and " +
                "restrictions or Special app access, and allow Kinora to install unknown apps.",
            style = MaterialTheme.typography.bodyLarge,
            color = KinoraColors.Danger,
            modifier = Modifier.widthIn(max = 760.dp),
        )
    }
    KinoraButton(
        "Open settings",
        icon = LucideIcons.Settings,
        onClick = { noSettings = !manager.openPermissionSettings() },
        modifier = Modifier.focusRequester(primaryButton),
        primary = true,
    )
}

private fun upToDateText(state: UpdateState): String {
    if (state.status == UpdateStatus.Checking) return "Checking for a newer version."
    val checked = state.lastCheckedAt ?: return "Kinora checks for a newer version once a day."
    val latest = state.latest?.version
    val now = System.currentTimeMillis()
    val age = if (now - checked < DateUtils.MINUTE_IN_MILLIS) {
        "just now"
    } else {
        DateUtils.getRelativeTimeSpanString(checked, now, DateUtils.MINUTE_IN_MILLIS)
    }
    return when {
        latest != null -> "Kinora is up to date. Checked $age."
        state.checkError == null -> "No release with a TV app is published yet. Checked $age."
        else -> "Kinora checks for a newer version once a day."
    }
}

/**
 * A short note on Home that a newer version is out. It takes no focus, so it never gets in the
 * way of the remote, and it hides after a few seconds until the app starts again.
 */
@Composable
fun UpdateBanner(manager: UpdateManager, modifier: Modifier = Modifier) {
    val state by manager.uiState.collectAsStateWithLifecycle()
    val release = state.bannerOffer ?: return
    LaunchedEffect(release.version) {
        delay(BANNER_MILLIS)
        manager.markBannerSeen(release.version)
    }
    Row(
        modifier
            .background(KinoraColors.Surface.copy(alpha = 0.92f), RoundedCornerShape(12.dp))
            .padding(horizontal = 20.dp, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(UpdateIcons.CircleArrowUp, contentDescription = null, tint = KinoraColors.Accent, modifier = Modifier.size(24.dp))
        Spacer(Modifier.width(12.dp))
        Column {
            Text("Kinora ${release.version} is available", style = MaterialTheme.typography.titleMedium, color = KinoraColors.Text)
            Text("Open Settings to install it.", style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Muted)
        }
    }
}

private const val NOTES_MAX_LINES = 10
private const val FOCUS_HANDOVER_MILLIS = 1_000L
private const val BANNER_MILLIS = 12_000L

/** Lucide icons the updater uses. */
private object UpdateIcons {
    val Download: ImageVector by lazy {
        lucide("download", "M 12 15 V 3", "M 21 15 v 4 a 2 2 0 0 1 -2 2 H 5 a 2 2 0 0 1 -2 -2 v -4", "m 7 10 5 5 5 -5")
    }

    val CircleArrowUp: ImageVector by lazy {
        lucide(
            "circle-arrow-up",
            "M 22 12 A 10 10 0 0 1 12 22 A 10 10 0 0 1 2 12 A 10 10 0 0 1 22 12 Z",
            "m 16 12 -4 -4 -4 4",
            "M 12 16 V 8",
        )
    }

    val SkipForward: ImageVector by lazy {
        lucide(
            "skip-forward",
            "M 21 4 v 16",
            "M 6.029 4.285 A 2 2 0 0 0 3 6 v 12 a 2 2 0 0 0 3.029 1.715 l 9.997 -5.998 a 2 2 0 0 0 .003 -3.432 z",
        )
    }

    private fun lucide(name: String, vararg paths: String): ImageVector {
        val builder = ImageVector.Builder(
            name = name,
            defaultWidth = 24.dp,
            defaultHeight = 24.dp,
            viewportWidth = 24f,
            viewportHeight = 24f,
        )
        paths.forEach { data ->
            builder.addPath(
                pathData = addPathNodes(data),
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            )
        }
        return builder.build()
    }
}
