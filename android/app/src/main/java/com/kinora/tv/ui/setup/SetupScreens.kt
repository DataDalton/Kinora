package com.kinora.tv.ui.setup

import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.LocalActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.tv.material3.Border
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.core.api.ServerAddress
import com.kinora.tv.core.discovery.LocalNetworkAccess
import com.kinora.tv.core.tls.RootCertificates
import com.kinora.tv.ui.components.ErrorPanel
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.TvTextField
import com.kinora.tv.ui.components.tryRequestFocus
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan

/** Shows a spinner while the saved session is checked, then hands over to the first real screen. */
@Composable
fun StartScreen(viewModel: StartViewModel, onDestination: (StartState) -> Unit, onChangeServer: () -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { viewModel.localNetworkAnswered() }
    LaunchedEffect(state) {
        when (state) {
            StartState.Checking, is StartState.Failed -> Unit
            StartState.NeedsLocalNetwork -> permission.launch(LocalNetworkAccess.PERMISSION)
            else -> onDestination(state)
        }
    }
    Box(Modifier.fillMaxSize().padding(Overscan.padding), contentAlignment = Alignment.Center) {
        when (val current = state) {
            is StartState.Failed -> Column(horizontalAlignment = Alignment.CenterHorizontally) {
                ErrorPanel(current.message, onRetry = viewModel::check)
                KinoraButton("Change server", onClick = onChangeServer, icon = LucideIcons.Server)
            }

            else -> LoadingIndicator()
        }
    }
}

@Composable
fun ServerSetupScreen(viewModel: ServerSetupViewModel, onConnected: () -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val fieldFocus = remember { FocusRequester() }
    LaunchedEffect(state.connected) { if (state.connected) onConnected() }
    LaunchedEffect(Unit) { fieldFocus.tryRequestFocus() }
    // Discovery runs while the screen is shown and starts again on return from the app settings.
    LifecycleResumeEffect(viewModel) {
        viewModel.startDiscovery()
        onPauseOrDispose { viewModel.stopDiscovery() }
    }
    val activity = LocalActivity.current
    var asked by rememberSaveable { mutableStateOf(false) }
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { viewModel.startDiscovery() }
    LaunchedEffect(state.needsLocalNetwork) {
        if (state.needsLocalNetwork && !asked) {
            asked = true
            permission.launch(LocalNetworkAccess.PERMISSION)
        }
    }
    val allowLocalNetwork = {
        // After a second refusal Android stops showing the request, so the app settings page is opened instead.
        if (activity == null || activity.shouldShowRequestPermissionRationale(LocalNetworkAccess.PERMISSION) || !asked) {
            asked = true
            permission.launch(LocalNetworkAccess.PERMISSION)
        } else {
            activity.startActivity(
                Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", activity.packageName, null)),
            )
        }
    }
    val pending = state.pendingTrust
    if (pending != null) {
        TrustScreen(pending, checking = state.checking, onTrust = viewModel::trustPending, onCancel = viewModel::cancelPending)
        return
    }
    Box(Modifier.fillMaxSize().padding(Overscan.padding), contentAlignment = Alignment.Center) {
        Column(Modifier.width(620.dp), verticalArrangement = Arrangement.spacedBy(20.dp)) {
            Text("Connect to your Kinora server", style = MaterialTheme.typography.displaySmall, color = KinoraColors.Text)
            if (state.needsLocalNetwork) {
                LocalNetworkNotice(onAllow = allowLocalNetwork)
            } else {
                FoundServers(state, onPick = viewModel::pick)
            }
            Text(
                if (state.found.isEmpty()) {
                    "Enter the address you open Kinora at in a browser, such as 192.168.1.20 or kinora.example.com."
                } else {
                    "Pick a server above, or enter the address you open Kinora at in a browser."
                },
                style = MaterialTheme.typography.titleMedium,
                color = KinoraColors.Muted,
            )
            TvTextField(
                value = state.address,
                onValueChange = viewModel::setAddress,
                placeholder = "Server address",
                icon = LucideIcons.Server,
                keyboardType = KeyboardType.Uri,
                imeAction = ImeAction.Go,
                onDone = viewModel::connect,
                surfaceFocusRequester = fieldFocus,
            )
            Row(horizontalArrangement = Arrangement.spacedBy(16.dp), verticalAlignment = Alignment.CenterVertically) {
                KinoraButton(
                    text = if (state.checking) "Connecting" else "Connect",
                    onClick = viewModel::connect,
                    icon = LucideIcons.ChevronRight,
                    enabled = !state.checking && state.address.isNotBlank(),
                    primary = true,
                )
                if (state.checking) LoadingIndicator(size = 32.dp)
            }
            state.error?.let { Text(it, style = MaterialTheme.typography.titleMedium, color = KinoraColors.Danger) }
            if (state.found.isEmpty()) {
                Text(
                    "Give the server a fixed address on your router, or set a public address in Kinora's settings, " +
                        "so this TV keeps finding it when the network changes.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = KinoraColors.Muted,
                )
            }
        }
    }
}

/**
 * Shows the certificate fingerprint of a server at a local address, or at a domain served with
 * the server's own certificate, before trusting it. When a
 * public address reported the same certificate, that address is named so the user recognises it.
 * Otherwise the user compares the fingerprint with the one in Kinora under Settings, Network.
 */
@Composable
private fun TrustScreen(pending: PendingTrust, checking: Boolean, onTrust: () -> Unit, onCancel: () -> Unit) {
    val trustFocus = remember { FocusRequester() }
    LaunchedEffect(Unit) { trustFocus.tryRequestFocus() }
    val groups = RootCertificates.groups(pending.inspection.sha256)
    val half = (groups.size + 1) / 2
    Box(Modifier.fillMaxSize().padding(Overscan.padding), contentAlignment = Alignment.Center) {
        Column(Modifier.width(720.dp), verticalArrangement = Arrangement.spacedBy(20.dp)) {
            Text("Check the server's certificate", style = MaterialTheme.typography.displaySmall, color = KinoraColors.Text)
            val serverName = pending.name.ifBlank { "this server" }
            val confirmedBy = pending.confirmedBy
            Text(
                if (confirmedBy != null) {
                    "Kinora on $serverName at ${ServerAddress.display(pending.server)} has the same certificate as " +
                        "${ServerAddress.display(confirmedBy)}. Trust it when that is the address of your Kinora server."
                } else if (pending.isDomain) {
                    "Kinora on $serverName at ${ServerAddress.display(pending.server)} uses a certificate from the server " +
                        "itself, which this TV does not know yet. On a computer or phone, open Kinora, go to Settings, " +
                        "Network and compare the fingerprint there with this one."
                } else {
                    "Kinora on $serverName at ${ServerAddress.display(pending.server)} has no public address this TV can " +
                        "confirm it with. On a computer or phone, open Kinora, go to Settings, Network and compare the " +
                        "fingerprint there with this one."
                },
                style = MaterialTheme.typography.titleMedium,
                color = KinoraColors.Muted,
            )
            Column(
                Modifier.background(KinoraColors.Surface, RoundedCornerShape(8.dp)).padding(horizontal = 20.dp, vertical = 16.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                listOf(groups.take(half), groups.drop(half)).forEach { line ->
                    Text(
                        line.joinToString(" "),
                        style = MaterialTheme.typography.titleLarge.copy(fontFamily = FontFamily.Monospace, letterSpacing = 2.sp),
                        color = KinoraColors.Text,
                    )
                }
            }
            when (pending.matchesAnnouncement) {
                true -> Text(
                    "The server announced the same fingerprint on this network.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = KinoraColors.Muted,
                )

                false -> Text(
                    "The server announced a different fingerprint on this network, so someone may be intercepting the connection.",
                    style = MaterialTheme.typography.titleSmall,
                    color = KinoraColors.Danger,
                )

                null -> Unit
            }
            val afterTrust = if (pending.isDomain) {
                "The TV then accepts this certificate at this address and at the server's home addresses."
            } else {
                "The TV then accepts this certificate and no other at the server's home addresses."
            }
            Text(
                if (confirmedBy != null) afterTrust else "Trust it only when both match. $afterTrust",
                style = MaterialTheme.typography.bodyMedium,
                color = KinoraColors.Muted,
            )
            Row(horizontalArrangement = Arrangement.spacedBy(16.dp), verticalAlignment = Alignment.CenterVertically) {
                KinoraButton(
                    text = "Trust and connect",
                    onClick = onTrust,
                    modifier = Modifier.focusRequester(trustFocus),
                    icon = LucideIcons.Lock,
                    enabled = !checking,
                    primary = true,
                )
                KinoraButton("Cancel", onClick = onCancel, icon = LucideIcons.X, enabled = !checking)
                if (checking) LoadingIndicator(size = 32.dp)
            }
        }
    }
}

/** Explains why servers on this network are not listed and offers the permission. */
@Composable
private fun LocalNetworkNotice(onAllow: () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(
            "Finding servers on this network needs local network access. A typed address or the public address still works.",
            style = MaterialTheme.typography.bodyMedium,
            color = KinoraColors.Muted,
        )
        KinoraButton("Allow local network access", onClick = onAllow, icon = LucideIcons.Search)
    }
}

/** The servers announced on the local network. Picking one fills the address field. */
@Composable
private fun FoundServers(state: ServerSetupState, onPick: (FoundServer) -> Unit) {
    if (state.found.isEmpty()) {
        if (state.searching) {
            Text("Looking for Kinora servers on this network", style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Muted)
        }
        return
    }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text("On this network", style = MaterialTheme.typography.titleMedium, color = KinoraColors.Muted)
        state.found.forEach { server ->
            val shape = RoundedCornerShape(8.dp)
            Surface(
                onClick = { onPick(server) },
                modifier = Modifier.fillMaxWidth(),
                shape = ClickableSurfaceDefaults.shape(shape),
                scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
                border = ClickableSurfaceDefaults.border(focusedBorder = Border(BorderStroke(3.dp, KinoraColors.Accent), shape = shape)),
                colors = ClickableSurfaceDefaults.colors(
                    containerColor = KinoraColors.Surface,
                    contentColor = KinoraColors.Text,
                    focusedContainerColor = KinoraColors.SurfaceRaised,
                    focusedContentColor = KinoraColors.Text,
                ),
            ) {
                Row(
                    Modifier.padding(horizontal = 16.dp, vertical = 12.dp),
                    horizontalArrangement = Arrangement.spacedBy(14.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Icon(LucideIcons.Server, contentDescription = null, modifier = Modifier.size(24.dp))
                    Column {
                        Text("Kinora on ${server.name}", style = MaterialTheme.typography.titleSmall)
                        Text(server.address, style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Muted)
                    }
                }
            }
        }
    }
}
