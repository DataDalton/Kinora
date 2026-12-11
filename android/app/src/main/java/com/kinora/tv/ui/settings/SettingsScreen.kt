package com.kinora.tv.ui.settings

import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.gestures.BringIntoViewSpec
import androidx.compose.foundation.gestures.LocalBringIntoViewSpec
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.player.FrameRateSetting
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LocalWatchChrome
import com.kinora.tv.ui.components.Notice
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.WatchContentTop
import com.kinora.tv.ui.components.WatchScaffold
import com.kinora.tv.ui.components.pageScroll
import com.kinora.tv.ui.components.tryRequestFocus
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan
import kotlinx.coroutines.launch

@Composable
fun SettingsScreen(
    viewModel: SettingsViewModel,
    appVersion: String,
    onChangeServer: () -> Unit,
    onSignedOut: () -> Unit,
    updates: @Composable () -> Unit = {},
) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val chrome = LocalWatchChrome.current
    LaunchedEffect(state.signedOut) { if (state.signedOut) onSignedOut() }
    val locked = state.account?.kidsLocked == true
    val ready = state.account != null || state.error != null
    val firstButton = remember { FocusRequester() }
    LaunchedEffect(Unit) { firstButton.tryRequestFocus() }

    val scroll = rememberScrollState()
    val scope = rememberCoroutineScope()
    // On TV, Compose scrolls a focused row to a pivot partway down the screen, which pushes the
    // title off whenever the update offer makes the page taller. This page scrolls only as far
    // as the focused row needs, and back to the top whenever the account buttons take focus.
    WatchScaffold(TopSection.Settings, scroll.pageScroll()) {
        CompositionLocalProvider(LocalBringIntoViewSpec provides MinimalBringIntoView) {
            SettingsContent(
                state = state,
                scroll = scroll,
                profile = chrome.profile,
                appVersion = appVersion,
                firstButton = firstButton,
                locked = locked,
                ready = ready,
                onSwitchProfile = chrome.onSwitchProfile,
                onChangeServer = onChangeServer,
                onSignOut = viewModel::signOut,
                onFindServer = viewModel::findServer,
                updates = updates,
                onButtonsFocused = { if (scroll.value > 0) scope.launch { scroll.animateScrollTo(0) } },
            )
        }
    }
}

/** Scrolls by the least distance that shows the focused item, the behaviour of phones and tablets. */
private object MinimalBringIntoView : BringIntoViewSpec

@Composable
private fun SettingsContent(
    state: SettingsState,
    scroll: ScrollState,
    profile: ViewerProfile?,
    appVersion: String,
    firstButton: FocusRequester,
    locked: Boolean,
    ready: Boolean,
    onSwitchProfile: () -> Unit,
    onChangeServer: () -> Unit,
    onSignOut: () -> Unit,
    onFindServer: () -> Unit,
    updates: @Composable () -> Unit,
    onButtonsFocused: () -> Unit,
) {
    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(scroll)
            .padding(start = Overscan.horizontal, end = Overscan.horizontal, top = WatchContentTop, bottom = Overscan.vertical),
    ) {
        Text("Settings", style = MaterialTheme.typography.displaySmall, color = KinoraColors.Text)
        Spacer(Modifier.height(24.dp))
        Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
            Setting("Account", state.username ?: "")
            Setting("Watching as", profile?.name ?: state.account?.active?.name ?: "")
            Setting("App version", appVersion)
        }
        Spacer(Modifier.height(28.dp))
        if (locked) {
            Notice(
                "A kids profile is active. Switch to another profile to sign out or change the server.",
                LucideIcons.Lock,
            )
            Spacer(Modifier.height(16.dp))
        }
        state.error?.let {
            Text(it, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Danger)
            Spacer(Modifier.height(16.dp))
        }
        Row(
            horizontalArrangement = Arrangement.spacedBy(16.dp),
            modifier = Modifier.onFocusChanged { if (it.hasFocus) onButtonsFocused() },
        ) {
            KinoraButton(
                "Switch profile",
                icon = LucideIcons.Users,
                onClick = onSwitchProfile,
                modifier = Modifier.focusRequester(firstButton),
            )
            KinoraButton("Change server", icon = LucideIcons.Server, onClick = onChangeServer, enabled = ready && !locked)
            KinoraButton(
                if (state.signingOut) "Signing out" else "Sign out",
                icon = LucideIcons.LogOut,
                onClick = onSignOut,
                enabled = ready && !locked && !state.signingOut,
            )
        }
        Spacer(Modifier.height(36.dp))
        ServerSection(state, onFindServer)
        Spacer(Modifier.height(36.dp))
        FrameRateSetting()
        Spacer(Modifier.height(36.dp))
        updates()
    }
}

/** The address in use, how it was found, and a button that searches for the server again. */
@Composable
private fun ServerSection(state: SettingsState, onFindServer: () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text("Server", style = MaterialTheme.typography.titleLarge, color = KinoraColors.Text)
        Setting("Address", state.server)
        if (state.serverSource.isNotEmpty()) Setting("Found through", state.serverSource)
        Row(horizontalArrangement = Arrangement.spacedBy(16.dp), verticalAlignment = Alignment.CenterVertically) {
            KinoraButton(
                if (state.finding) "Searching" else "Find again",
                icon = LucideIcons.RefreshCw,
                onClick = onFindServer,
                enabled = !state.finding,
            )
            state.findMessage?.let { Text(it, style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Muted) }
        }
        Text(
            "Kinora tries the server's local addresses first, then its public address, then looks for it on this network.",
            style = MaterialTheme.typography.bodyMedium,
            color = KinoraColors.Muted,
        )
    }
}

@Composable
private fun Setting(label: String, value: String) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(label, style = MaterialTheme.typography.titleMedium, color = KinoraColors.Muted, modifier = Modifier.width(200.dp))
        Text(value, style = MaterialTheme.typography.titleMedium, color = KinoraColors.Text)
    }
}
