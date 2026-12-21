package com.kinora.tv.player

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import com.kinora.tv.core.model.PartyChatMessage
import com.kinora.tv.core.model.PartyClosing
import com.kinora.tv.core.model.PartyReaction
import com.kinora.tv.core.party.PartyRoomView
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.tryRequestFocus
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.launch
import kotlin.math.ceil

/** How a reaction kind looks, the same icons and colors as the web reaction bar. */
data class ReactionLook(val icon: ImageVector, val color: Color)

fun reactionLook(kind: String): ReactionLook = when (kind) {
    "heart" -> ReactionLook(LucideIcons.Heart, Color(0xFFF43F5E))
    "laugh" -> ReactionLook(LucideIcons.Laugh, Color(0xFFFACC15))
    "wow" -> ReactionLook(LucideIcons.Sparkles, Color(0xFF38BDF8))
    "sad" -> ReactionLook(LucideIcons.Frown, Color(0xFFA78BFA))
    "fire" -> ReactionLook(LucideIcons.Flame, Color(0xFFFB923C))
    else -> ReactionLook(LucideIcons.PartyPopper, Color(0xFF4ADE80))
}

private data class FloatingReaction(val id: Long, val reaction: PartyReaction)

/** How long a reaction floats up the picture, in milliseconds. */
private const val REACTION_MILLIS = 3000
private const val REACTION_LANES = 5

/** How long a new chat line stays over the picture, in milliseconds. */
private const val CHAT_SHOW_MILLIS = 6000L

/**
 * The watch party over the picture. Reactions rise along the left edge, a new chat line shows
 * at the top for a moment while the party page of the menu is closed, and the banner, such as
 * the countdown to the party's end, shows at the top center above notices such as the party
 * ending.
 */
@Composable
fun PartyOverlay(
    view: PartyRoomView,
    reactions: Flow<PartyReaction>,
    showChat: Boolean,
    modifier: Modifier = Modifier,
    banner: (@Composable () -> Unit)? = null,
) {
    Box(modifier.fillMaxSize()) {
        ReactionLayer(reactions, Modifier.align(Alignment.BottomStart).padding(start = Overscan.horizontal, bottom = 170.dp))
        if (showChat) ChatToast(view.chat, Modifier.align(Alignment.TopStart).padding(Overscan.padding))
        Column(
            Modifier.align(Alignment.TopCenter).padding(top = Overscan.vertical),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            banner?.invoke()
            (view.ended ?: view.notice)?.let { PlayerMessage(it) }
        }
    }
}

/** A countdown in whole seconds as m:ss, rounded up so it reads 0:00 only at the end. */
fun countdownLabel(seconds: Double): String {
    val whole = ceil(seconds.coerceAtLeast(0.0)).toLong()
    return "%d:%02d".format(whole / SECONDS_PER_MINUTE, whole % SECONDS_PER_MINUTE)
}

/** The sentence of the countdown banner. */
fun closingText(closing: PartyClosing, seconds: Double): String = when (closing.reason) {
    PartyClosing.REASON_IDLE -> "Still watching? Party ends in ${countdownLabel(seconds)}"
    else -> "Party ends in ${countdownLabel(seconds)}"
}

private const val SECONDS_PER_MINUTE = 60

/**
 * The countdown to the party's end. The idle question offers I'm here, and the end of the last
 * item offers Add something to a viewer who can queue. The button takes the focus when it shows
 * and again when takeFocus turns on, so the remote reaches it while the controls are hidden.
 */
@Composable
fun PartyClosingBanner(
    closing: PartyClosing,
    seconds: Double,
    canQueue: Boolean,
    onHere: () -> Unit,
    onAddSomething: () -> Unit,
    takeFocus: Boolean,
    modifier: Modifier = Modifier,
) {
    val buttonFocus = remember { FocusRequester() }
    val idle = closing.reason == PartyClosing.REASON_IDLE
    val hasButton = idle || canQueue
    LaunchedEffect(closing.reason, hasButton, takeFocus) { if (hasButton && takeFocus) buttonFocus.tryRequestFocus() }
    Row(
        modifier.clip(RoundedCornerShape(12.dp)).background(KinoraColors.Surface).padding(horizontal = 20.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Icon(LucideIcons.Clock, contentDescription = null, tint = KinoraColors.Muted, modifier = Modifier.size(22.dp))
        Text(closingText(closing, seconds), style = MaterialTheme.typography.titleMedium, color = KinoraColors.Text)
        if (idle) {
            KinoraButton("I'm here", onClick = onHere, icon = LucideIcons.Check, primary = true, modifier = Modifier.focusRequester(buttonFocus))
        } else if (canQueue) {
            KinoraButton(
                "Add something",
                onClick = onAddSomething,
                icon = PlayerIcons.ListPlus,
                primary = true,
                modifier = Modifier.focusRequester(buttonFocus),
            )
        }
    }
}

/**
 * Asks the host who leaves the player what happens to the party. The choice that matches the
 * party's rule takes the focus, End the party when it ends once the host leaves, otherwise
 * Leave it running. error shows a call that failed, and Back stays, as Stay does.
 */
@Composable
fun HostLeaveDialog(
    endWhenHostLeaves: Boolean,
    error: String?,
    onEnd: () -> Unit,
    onKeepRunning: () -> Unit,
    onStay: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val endFocus = remember { FocusRequester() }
    val keepFocus = remember { FocusRequester() }
    LaunchedEffect(Unit) { (if (endWhenHostLeaves) endFocus else keepFocus).tryRequestFocus() }
    Box(modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.6f)), contentAlignment = Alignment.Center) {
        Column(
            Modifier.width(640.dp).clip(RoundedCornerShape(12.dp)).background(KinoraColors.Surface).padding(28.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text("Leave the watch party?", style = MaterialTheme.typography.headlineSmall, color = KinoraColors.Text)
            Text(
                "You are the host. End the party for everyone, or leave it running so the others keep watching.",
                style = MaterialTheme.typography.bodyLarge,
                color = KinoraColors.Muted,
            )
            error?.let { Text(it, style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Text) }
            Spacer(Modifier.size(4.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                KinoraButton(
                    "End the party",
                    onClick = onEnd,
                    icon = LucideIcons.X,
                    primary = endWhenHostLeaves,
                    modifier = Modifier.focusRequester(endFocus),
                )
                KinoraButton(
                    "Leave it running",
                    onClick = onKeepRunning,
                    icon = LucideIcons.LogOut,
                    primary = !endWhenHostLeaves,
                    modifier = Modifier.focusRequester(keepFocus),
                )
                KinoraButton("Stay", onClick = onStay, icon = LucideIcons.Play)
            }
        }
    }
}

/** Reactions from earlier parties rising over the picture while their replay is on outside a party. */
@Composable
fun ReplayOverlay(reactions: Flow<PartyReaction>, modifier: Modifier = Modifier) {
    Box(modifier.fillMaxSize()) {
        ReactionLayer(reactions, Modifier.align(Alignment.BottomStart).padding(start = Overscan.horizontal, bottom = 170.dp))
    }
}

@Composable
private fun ReactionLayer(reactions: Flow<PartyReaction>, modifier: Modifier = Modifier) {
    val floating = remember { mutableStateListOf<FloatingReaction>() }
    var nextId by remember { mutableLongStateOf(0L) }
    LaunchedEffect(reactions) {
        reactions.collect { reaction ->
            val entry = FloatingReaction(nextId++, reaction)
            floating += entry
            launch {
                delay(REACTION_MILLIS.toLong())
                floating.remove(entry)
            }
        }
    }
    Box(modifier) {
        floating.forEach { entry -> RisingReaction(entry) }
    }
}

@Composable
private fun RisingReaction(entry: FloatingReaction) {
    val progress = remember(entry.id) { Animatable(0f) }
    LaunchedEffect(entry.id) { progress.animateTo(1f, tween(REACTION_MILLIS, easing = LinearEasing)) }
    val look = reactionLook(entry.reaction.kind)
    Column(
        Modifier
            .offset(x = (entry.id % REACTION_LANES * 64).toInt().dp)
            .graphicsLayer {
                translationY = (-260 * progress.value).dp.toPx()
                alpha = 1f - progress.value * progress.value
            },
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Box(
            Modifier.size(52.dp).clip(RoundedCornerShape(50)).background(Color.Black.copy(alpha = 0.55f)),
            contentAlignment = Alignment.Center,
        ) {
            Icon(look.icon, contentDescription = entry.reaction.kind, tint = look.color, modifier = Modifier.size(30.dp))
        }
        entry.reaction.by?.let {
            Text(it, style = MaterialTheme.typography.labelSmall, color = KinoraColors.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

@Composable
private fun ChatToast(chat: List<PartyChatMessage>, modifier: Modifier = Modifier) {
    // Lines that were there when the player opened are history, so only later ones show.
    var seenId by remember { mutableStateOf(chat.lastOrNull()?.id ?: Long.MIN_VALUE) }
    var shown by remember { mutableStateOf<PartyChatMessage?>(null) }
    val latest = chat.lastOrNull()
    LaunchedEffect(latest?.id) {
        if (latest == null || latest.id <= seenId) return@LaunchedEffect
        seenId = latest.id
        shown = latest
        delay(CHAT_SHOW_MILLIS)
        shown = null
    }
    val line = shown ?: return
    Row(
        modifier.widthIn(max = 640.dp).clip(RoundedCornerShape(12.dp)).background(Color.Black.copy(alpha = 0.7f)).padding(16.dp),
        verticalAlignment = Alignment.Top,
    ) {
        Icon(LucideIcons.MessageSquare, contentDescription = null, tint = KinoraColors.Muted, modifier = Modifier.size(22.dp))
        Spacer(Modifier.width(12.dp))
        Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(line.author ?: "Someone", style = MaterialTheme.typography.titleSmall, color = KinoraColors.Text)
            Text(
                line.text,
                style = MaterialTheme.typography.bodyLarge,
                color = KinoraColors.Text,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}
