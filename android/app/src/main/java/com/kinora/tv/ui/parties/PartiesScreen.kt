package com.kinora.tv.ui.parties

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.core.model.PartyInfo
import com.kinora.tv.ui.components.ErrorPanel
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.TvTextField
import com.kinora.tv.ui.components.WatchContentTop
import com.kinora.tv.ui.components.WatchScaffold
import com.kinora.tv.ui.components.focusBorder
import com.kinora.tv.ui.components.tryRequestFocus
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan

/** The account's active watch parties and invites. Choosing one joins it and opens the player. */
@Composable
fun PartiesScreen(
    viewModel: PartiesViewModel,
    onJoined: (PartyInfo) -> Unit,
) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    LaunchedEffect(state.joined) {
        state.joined?.let {
            viewModel.opened()
            onJoined(it)
        }
    }
    BackHandler(enabled = state.pinFor != null) { viewModel.cancelPin() }

    WatchScaffold(TopSection.Parties) {
        Column(Modifier.fillMaxSize().padding(top = WatchContentTop)) {
            when {
                state.loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { LoadingIndicator() }

                state.error != null -> ErrorPanel(state.error!!, onRetry = viewModel::load)

                state.parties.isEmpty() -> Text(
                    "No watch parties are running. Parties started in Kinora on the web show up here.",
                    style = MaterialTheme.typography.titleMedium,
                    color = KinoraColors.Muted,
                    modifier = Modifier.padding(horizontal = Overscan.horizontal),
                )

                else -> PartyList(state, viewModel::choose, enabled = state.pinFor == null)
            }
        }
        state.pinFor?.let { party -> PinPanel(party, state, viewModel, Modifier.align(Alignment.Center)) }
    }
}

@Composable
private fun PartyList(state: PartiesUiState, onChoose: (PartyInfo) -> Unit, enabled: Boolean) {
    val first = remember { FocusRequester() }
    LaunchedEffect(enabled) { if (enabled) first.tryRequestFocus() }
    Column(Modifier.padding(horizontal = Overscan.horizontal)) {
        state.joinError?.takeIf { state.pinFor == null }?.let {
            Text(it, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Danger, modifier = Modifier.padding(bottom = 12.dp))
        }
        LazyColumn(
            contentPadding = PaddingValues(vertical = 12.dp, horizontal = 4.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            itemsIndexed(state.parties, key = { _, party -> party.id }) { index, party ->
                PartyRow(
                    party,
                    joining = state.joining == party.id,
                    onClick = { onChoose(party) },
                    modifier = if (index == 0) Modifier.focusRequester(first) else Modifier,
                )
            }
        }
    }
}

@Composable
private fun PartyRow(party: PartyInfo, joining: Boolean, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val shape = RoundedCornerShape(12.dp)
    Surface(
        onClick = onClick,
        shape = ClickableSurfaceDefaults.shape(shape),
        border = focusBorder(shape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.02f),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = KinoraColors.Surface,
            contentColor = KinoraColors.Text,
            focusedContainerColor = KinoraColors.SurfaceRaised,
            focusedContentColor = KinoraColors.Text,
        ),
        modifier = modifier.fillMaxWidth(),
    ) {
        Row(Modifier.padding(horizontal = 20.dp, vertical = 16.dp), verticalAlignment = Alignment.CenterVertically) {
            Box(
                Modifier.size(48.dp).clip(RoundedCornerShape(50)).background(KinoraColors.SurfaceRaised),
                contentAlignment = Alignment.Center,
            ) {
                Icon(LucideIcons.PartyPopper, contentDescription = null, tint = KinoraColors.Accent, modifier = Modifier.size(26.dp))
            }
            Spacer(Modifier.width(18.dp))
            Column(Modifier.weight(1f)) {
                Text(party.title, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(
                    PartiesViewModel.describeParty(party),
                    style = MaterialTheme.typography.bodyMedium,
                    color = KinoraColors.Muted,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            Spacer(Modifier.width(16.dp))
            if (joining) {
                LoadingIndicator(size = 28.dp)
            } else {
                if (PartiesViewModel.needsPin(party)) {
                    Icon(LucideIcons.Lock, contentDescription = "Needs a PIN", tint = KinoraColors.Muted, modifier = Modifier.size(22.dp))
                    Spacer(Modifier.width(10.dp))
                }
                Text(
                    if (party.joined || party.isHost) "Open" else "Join",
                    style = MaterialTheme.typography.titleSmall,
                    color = KinoraColors.Accent,
                )
            }
        }
    }
}

@Composable
private fun PinPanel(party: PartyInfo, state: PartiesUiState, viewModel: PartiesViewModel, modifier: Modifier = Modifier) {
    val fieldFocus = remember { FocusRequester() }
    Box(Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.6f)), contentAlignment = Alignment.Center) {
        Column(
            modifier.width(560.dp).clip(RoundedCornerShape(14.dp)).background(KinoraColors.Surface).padding(28.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Text("Enter the party PIN", style = MaterialTheme.typography.headlineSmall, color = KinoraColors.Text)
            Text(
                "${party.hostName} set a PIN for ${party.title}.",
                style = MaterialTheme.typography.bodyLarge,
                color = KinoraColors.Muted,
            )
            TvTextField(
                value = state.pin,
                onValueChange = viewModel::setPin,
                placeholder = "PIN",
                icon = LucideIcons.Lock,
                keyboardType = KeyboardType.NumberPassword,
                imeAction = ImeAction.Go,
                onDone = viewModel::submitPin,
                surfaceFocusRequester = fieldFocus,
                secret = true,
            )
            state.joinError?.let { Text(it, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Danger) }
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                KinoraButton(
                    "Join",
                    onClick = viewModel::submitPin,
                    icon = LucideIcons.PartyPopper,
                    primary = true,
                    enabled = state.pin.length >= MIN_PIN_LENGTH && state.joining == null,
                )
                KinoraButton("Cancel", onClick = viewModel::cancelPin)
            }
        }
    }
    LaunchedEffect(party.id) { fieldFocus.tryRequestFocus() }
}

private const val MIN_PIN_LENGTH = 4
