package com.kinora.tv.ui.profiles

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.components.ErrorPanel
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.PinPad
import com.kinora.tv.ui.components.ProfileAvatar
import com.kinora.tv.ui.components.focusBorder
import com.kinora.tv.ui.components.tryRequestFocus
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan

/** Who is watching. A profile with a PIN opens the PIN pad over the list. */
@Composable
fun ProfilePickerScreen(viewModel: ProfilePickerViewModel, onChosen: () -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    LaunchedEffect(state.chosen) { if (state.chosen) onChosen() }
    BackHandler(enabled = state.pinFor != null) { viewModel.cancelPin() }

    Box(Modifier.fillMaxSize().padding(Overscan.padding), contentAlignment = Alignment.Center) {
        val pinFor = state.pinFor
        if (pinFor != null) {
            PinEntry(
                pinFor,
                state.pin.length,
                state.busy,
                state.error,
                viewModel::typeDigit,
                viewModel::eraseDigit,
                viewModel::submitPin,
                viewModel::cancelPin,
            )
            return@Box
        }
        when (val profiles = state.profiles) {
            LoadState.Loading -> LoadingIndicator()

            is LoadState.Failed -> ErrorPanel(profiles.message, onRetry = viewModel::load)

            is LoadState.Ready -> Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Text("Who is watching?", style = MaterialTheme.typography.displayMedium, color = KinoraColors.Text)
                Spacer(Modifier.height(40.dp))
                val first = remember { FocusRequester() }
                LaunchedEffect(Unit) { first.tryRequestFocus() }
                val focusIndex = profiles.value.indexOfFirst { it.active }.coerceAtLeast(0)
                LazyRow(
                    horizontalArrangement = Arrangement.spacedBy(28.dp),
                    contentPadding = PaddingValues(24.dp),
                ) {
                    itemsIndexed(profiles.value, key = { _, profile -> profile.id }) { index, profile ->
                        ProfileTile(
                            profile = profile,
                            enabled = !state.busy,
                            onClick = { viewModel.choose(profile) },
                            modifier = if (index == focusIndex) {
                                Modifier.focusRequester(first)
                            } else {
                                Modifier
                            },
                        )
                    }
                }
                state.error?.let {
                    Spacer(Modifier.height(24.dp))
                    Text(it, style = MaterialTheme.typography.titleMedium, color = KinoraColors.Danger)
                }
                if (state.busy) {
                    Spacer(Modifier.height(24.dp))
                    LoadingIndicator(size = 32.dp)
                }
            }
        }
    }
}

@Composable
private fun ProfileTile(profile: ViewerProfile, enabled: Boolean, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val shape = RoundedCornerShape(16.dp)
    Surface(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.width(160.dp),
        shape = ClickableSurfaceDefaults.shape(shape),
        border = focusBorder(shape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.08f),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = Color.Transparent,
            contentColor = KinoraColors.Text,
            focusedContainerColor = KinoraColors.SurfaceRaised,
            focusedContentColor = KinoraColors.Text,
        ),
    ) {
        Column(Modifier.padding(16.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Box {
                ProfileAvatar(profile, 112.dp)
                if (profile.hasPin) {
                    Icon(
                        LucideIcons.Lock,
                        contentDescription = "PIN protected",
                        tint = Color.White,
                        modifier = Modifier
                            .align(Alignment.BottomEnd)
                            .background(Color.Black.copy(alpha = 0.7f), RoundedCornerShape(50))
                            .padding(6.dp)
                            .size(20.dp),
                    )
                }
            }
            Spacer(Modifier.height(12.dp))
            Text(profile.name, style = MaterialTheme.typography.titleMedium, textAlign = TextAlign.Center, maxLines = 1)
            if (profile.isKids) {
                Text("Kids", style = MaterialTheme.typography.labelLarge, color = KinoraColors.Accent)
            }
        }
    }
}

@Composable
private fun PinEntry(
    profile: ViewerProfile,
    pinLength: Int,
    busy: Boolean,
    error: String?,
    onDigit: (Char) -> Unit,
    onErase: () -> Unit,
    onSubmit: () -> Unit,
    onCancel: () -> Unit,
) {
    Row(horizontalArrangement = Arrangement.spacedBy(56.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(12.dp)) {
            ProfileAvatar(profile, 112.dp)
            Text("PIN for ${profile.name}", style = MaterialTheme.typography.headlineMedium, color = KinoraColors.Text)
            Text("Enter the profile PIN.", style = MaterialTheme.typography.titleMedium, color = KinoraColors.Muted)
            if (error != null) Text(error, style = MaterialTheme.typography.titleMedium, color = KinoraColors.Danger)
            if (busy) LoadingIndicator(size = 32.dp)
            KinoraButton("Cancel", onClick = onCancel, icon = LucideIcons.X)
        }
        PinPad(pinLength = pinLength, onDigit = onDigit, onErase = onErase, onSubmit = onSubmit, busy = busy)
    }
}
