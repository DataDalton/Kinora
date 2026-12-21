package com.kinora.tv.player

import android.annotation.SuppressLint
import android.graphics.BitmapFactory
import android.util.Base64
import android.view.KeyEvent as AndroidKeyEvent
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebView
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.focusable
import androidx.compose.foundation.gestures.animateScrollBy
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.tv.material3.Icon
import androidx.tv.material3.IconButton
import androidx.tv.material3.IconButtonDefaults
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import com.kinora.tv.core.model.CinemaTrailer
import com.kinora.tv.core.model.PartyInviteLink
import com.kinora.tv.core.model.PartyReactions
import com.kinora.tv.core.model.TrackLyrics
import com.kinora.tv.core.party.PartyRoom
import com.kinora.tv.core.party.PartyRoomView
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.TvTextField
import com.kinora.tv.ui.components.requestFocusWhenPlaced
import com.kinora.tv.ui.components.tryRequestFocus
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan
import kotlinx.coroutines.launch

/**
 * Cinema mode. Trailers of unwatched library titles play one after another before a movie,
 * each skippable, and Back skips them all, the same as the web player's preroll. Skip to the
 * movie takes the focus. frame draws the trailer, the YouTube player outside of tests.
 */
@Composable
fun CinemaPreroll(
    trailers: List<CinemaTrailer>,
    index: Int,
    onNext: () -> Unit,
    onDone: () -> Unit,
    modifier: Modifier = Modifier,
    frame: @Composable (CinemaTrailer, () -> Unit, Modifier) -> Unit = { trailer, ended, frameModifier ->
        TrailerFrame(trailer.trailerKey, ended, frameModifier)
    },
) {
    val trailer = trailers.getOrNull(index) ?: return
    val skip = remember { FocusRequester() }
    var skipFocused by remember { mutableStateOf(false) }
    LaunchedEffect(index) { skip.requestFocusWhenPlaced { skipFocused } }
    Column(
        modifier.fillMaxSize().background(Color.Black).padding(Overscan.padding),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically),
    ) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Icon(LucideIcons.Film, contentDescription = null, tint = Color.White.copy(alpha = 0.8f), modifier = Modifier.size(20.dp))
            Spacer(Modifier.width(10.dp))
            Text(
                "Trailer ${index + 1} of ${trailers.size}, ${trailer.title}",
                style = MaterialTheme.typography.titleMedium,
                color = Color.White.copy(alpha = 0.8f),
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            if (index + 1 < trailers.size) {
                KinoraButton("Next trailer", onClick = onNext)
                Spacer(Modifier.width(12.dp))
            }
            KinoraButton(
                "Skip to the movie",
                icon = PlayerIcons.SkipForward,
                onClick = onDone,
                modifier = Modifier
                    .focusRequester(skip)
                    .onFocusSeen { skipFocused = true },
            )
        }
        frame(trailer, onNext, Modifier.weight(1f, fill = false).aspectRatio(16f / 9f).clip(RoundedCornerShape(12.dp)))
    }
}

/** Marks when the node gained the focus, for requestFocusWhenPlaced. */
private fun Modifier.onFocusSeen(seen: () -> Unit): Modifier = onFocusChanged { if (it.hasFocus) seen() }

/** Calls ended from the page once YouTube reports the video ended or could not play. */
private class TrailerEvents(private val ended: () -> Unit) {
    @JavascriptInterface
    fun ended() = ended.invoke()
}

/**
 * The YouTube player of one trailer in a web view that never takes the focus, so the remote
 * stays on the preroll's buttons. The page uses the YouTube IFrame API, which reports the end.
 */
@SuppressLint("SetJavaScriptEnabled")
@Composable
fun TrailerFrame(trailerKey: String, onEnded: () -> Unit, modifier: Modifier = Modifier) {
    val ended by rememberUpdatedState(onEnded)
    AndroidView(
        factory = { context ->
            WebView(context).apply {
                isFocusable = false
                isFocusableInTouchMode = false
                setBackgroundColor(android.graphics.Color.BLACK)
                settings.javaScriptEnabled = true
                settings.mediaPlaybackRequiresUserGesture = false
                webChromeClient = WebChromeClient()
                addJavascriptInterface(TrailerEvents { post { ended() } }, "KinoraTrailer")
            }
        },
        update = { view ->
            if (view.tag != trailerKey) {
                view.tag = trailerKey
                view.loadDataWithBaseURL(YOUTUBE_ORIGIN, trailerPage(trailerKey), "text/html", "utf-8", null)
            }
        },
        onRelease = { view -> view.destroy() },
        modifier = modifier,
    )
}

private const val YOUTUBE_ORIGIN = "https://www.youtube-nocookie.com"

/** The page of one trailer. The key comes from TMDB and is limited to the characters of a YouTube id before it is placed in the page. */
private fun trailerPage(trailerKey: String): String {
    val key = trailerKey.filter { it.isLetterOrDigit() || it == '-' || it == '_' }
    return """
        <!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"></head>
        <body style="margin:0;background:#000;overflow:hidden"><div id="player" style="width:100vw;height:100vh"></div>
        <script src="https://www.youtube.com/iframe_api"></script>
        <script>
        function onYouTubeIframeAPIReady() {
          new YT.Player('player', {
            width: '100%', height: '100%', videoId: '$key', host: '$YOUTUBE_ORIGIN',
            playerVars: { autoplay: 1, rel: 0, controls: 0, playsinline: 1, modestbranding: 1 },
            events: {
              onReady: function (event) { event.target.playVideo(); },
              onStateChange: function (event) { if (event.data === 0) KinoraTrailer.ended(); },
              onError: function () { KinoraTrailer.ended(); }
            }
          });
        }
        </script></body></html>
    """.trimIndent()
}

/**
 * The party chat page along the right edge. The latest lines show above the reaction bar and
 * the message field, which takes the focus, so select starts typing at once.
 */
@Composable
fun PartyChatPanel(view: PartyRoomView, onSend: (String) -> Boolean, onReaction: (String) -> Unit, modifier: Modifier = Modifier) {
    var text by remember { mutableStateOf("") }
    val field = remember { FocusRequester() }
    var fieldFocused by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { field.requestFocusWhenPlaced { fieldFocused } }
    val ended = view.ended != null
    SidePanel("Chat", modifier) {
        val scroll = rememberScrollState()
        LaunchedEffect(view.chat.size) { scroll.scrollTo(scroll.maxValue) }
        Column(Modifier.weight(1f).fillMaxWidth().verticalScroll(scroll), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            if (view.chat.isEmpty()) {
                Text(
                    "Messages and reactions show here for everyone in the party.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = KinoraColors.Muted,
                )
            }
            view.chat.forEach { line ->
                Column {
                    val role = when (line.authorKind) {
                        "host" -> " (host)"
                        "guest" -> " (guest)"
                        else -> ""
                    }
                    Text("${line.author ?: "Someone"}$role", style = MaterialTheme.typography.labelLarge, color = KinoraColors.Muted)
                    Text(line.text, style = MaterialTheme.typography.bodyLarge, color = KinoraColors.Text)
                }
            }
        }
        Spacer(Modifier.size(12.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            PartyReactions.KINDS.forEach { kind ->
                val look = reactionLook(kind)
                IconButton(
                    onClick = { onReaction(kind) },
                    enabled = !ended,
                    modifier = Modifier.size(44.dp),
                    colors = IconButtonDefaults.colors(
                        containerColor = Color.White.copy(alpha = 0.08f),
                        contentColor = look.color,
                        focusedContainerColor = Color.White,
                        focusedContentColor = look.color,
                    ),
                ) {
                    Icon(look.icon, contentDescription = PartyReactions.LABELS[kind], modifier = Modifier.size(22.dp))
                }
            }
        }
        Spacer(Modifier.size(10.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            TvTextField(
                value = text,
                onValueChange = { text = it.take(PartyRoom.CHAT_MAX_LENGTH) },
                placeholder = if (ended) "The party ended" else "Say something",
                icon = PlayerIcons.MessageCircle,
                imeAction = ImeAction.Send,
                onDone = { if (onSend(text)) text = "" },
                surfaceFocusRequester = field,
                modifier = Modifier.weight(1f).onFocusSeen { fieldFocused = true },
            )
            Spacer(Modifier.width(8.dp))
            IconButton(onClick = { if (onSend(text)) text = "" }, enabled = text.isNotBlank() && !ended) {
                Icon(PlayerIcons.Send, contentDescription = "Send", modifier = Modifier.size(22.dp))
            }
        }
        view.notice?.let {
            Spacer(Modifier.size(6.dp))
            Text(it, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
        }
    }
}

/** The new PIN page of the host's controls. A PIN has four to eight digits, the web party rule. */
@Composable
fun PartyPinPanel(hasPin: Boolean, onSet: (String) -> Unit, modifier: Modifier = Modifier, newParty: Boolean = false) {
    var pin by remember { mutableStateOf("") }
    val field = remember { FocusRequester() }
    var fieldFocused by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { field.requestFocusWhenPlaced { fieldFocused } }
    val valid = isValidPartyPin(pin)
    SidePanel("PIN", modifier) {
        Text(
            when {
                newParty -> "People who join need this PIN. It has 4 to 8 digits."
                hasPin -> "A PIN is set. A new one replaces it for people who join from now on."
                else -> "People who join need this PIN."
            },
            style = MaterialTheme.typography.bodyMedium,
            color = KinoraColors.Muted,
        )
        Spacer(Modifier.size(14.dp))
        TvTextField(
            value = pin,
            onValueChange = { pin = it.filter(Char::isDigit).take(PARTY_PIN_MAX) },
            placeholder = if (hasPin) "PIN set" else "No PIN",
            icon = LucideIcons.Lock,
            keyboardType = KeyboardType.NumberPassword,
            onDone = { if (valid) onSet(pin) },
            surfaceFocusRequester = field,
            secret = true,
            modifier = Modifier.fillMaxWidth().onFocusSeen { fieldFocused = true },
        )
        Spacer(Modifier.size(12.dp))
        KinoraButton("Set", enabled = valid, primary = true, onClick = { onSet(pin) })
    }
}

private const val PARTY_PIN_MIN = 4
private const val PARTY_PIN_MAX = 8

fun isValidPartyPin(pin: String): Boolean = pin.length in PARTY_PIN_MIN..PARTY_PIN_MAX && pin.all(Char::isDigit)

/** Decodes a data URI image, such as the QR code of the guest link. Null when it is not a base64 image. */
fun decodeDataUri(uri: String): ImageBitmap? {
    val data = uri.substringAfter("base64,", "").takeIf { uri.startsWith("data:image/") && it.isNotEmpty() } ?: return null
    val bytes = runCatching { Base64.decode(data, Base64.DEFAULT) }.getOrNull() ?: return null
    return BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap()
}

/** The guest link with its QR code, for a phone to scan, the web Show QR code. */
@Composable
fun PartyQrPanel(link: PartyInviteLink?, modifier: Modifier = Modifier) {
    val image = remember(link?.qrCode) { link?.qrCode?.let(::decodeDataUri) }
    val holder = remember { FocusRequester() }
    LaunchedEffect(Unit) { holder.tryRequestFocus() }
    SidePanel("Guest link", modifier.focusRequester(holder).focusable()) {
        Text(link?.inviteUrl ?: "Loading", style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Text)
        Spacer(Modifier.size(16.dp))
        if (image != null) {
            Image(
                image,
                contentDescription = "QR code that opens the guest link",
                filterQuality = FilterQuality.None,
                modifier = Modifier.size(240.dp).clip(RoundedCornerShape(16.dp)).background(Color.White).padding(10.dp),
            )
        }
        Spacer(Modifier.size(12.dp))
        Text("Scan it with a phone to open the guest link.", style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
    }
}

/** The lines kept above the line being sung, so it sits in the upper part of the panel. */
private const val LYRICS_LINES_ABOVE = 3

/** How far one press of up or down moves plain lyrics, in pixels. */
private const val LYRICS_SCROLL_STEP = 240f

/**
 * The lyrics of the track playing. Timed lyrics mark the line being sung and keep it in view
 * as the track plays. Plain lyrics scroll with the remote.
 */
@Composable
fun LyricsPanel(lyrics: TrackLyrics?, position: () -> Double, modifier: Modifier = Modifier) {
    val holder = remember { FocusRequester() }
    LaunchedEffect(Unit) { holder.tryRequestFocus() }
    val lines = lyrics?.lines.orEmpty()
    // Derived, so the lines compose again when the next one is sung and not on every tick.
    val current by remember(lyrics, position) {
        derivedStateOf {
            val now = position()
            if (lyrics?.synced == true) lines.indexOfLast { line -> line.time?.let { it <= now } == true } else -1
        }
    }
    val listState = rememberLazyListState()
    val scope = rememberCoroutineScope()
    LaunchedEffect(current) {
        if (current >= 0) listState.animateScrollToItem((current - LYRICS_LINES_ABOVE).coerceAtLeast(0))
    }
    // Up and down move plain lyrics a few lines at a time. Timed lyrics follow the track.
    val scrollKeys = Modifier.onPreviewKeyEvent { event ->
        val step = when (event.nativeKeyEvent.keyCode) {
            AndroidKeyEvent.KEYCODE_DPAD_DOWN -> LYRICS_SCROLL_STEP
            AndroidKeyEvent.KEYCODE_DPAD_UP -> -LYRICS_SCROLL_STEP
            else -> return@onPreviewKeyEvent false
        }
        if (lyrics?.synced == false && event.nativeKeyEvent.action == AndroidKeyEvent.ACTION_DOWN) {
            scope.launch { listState.animateScrollBy(step) }
        }
        true
    }
    SidePanel("Lyrics", modifier.focusRequester(holder).then(scrollKeys).focusable(), width = 560.dp) {
        when {
            lyrics == null -> Text("Loading", style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Muted)
            lines.isEmpty() -> Text("No lyrics for this track.", style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Muted)
            else -> LazyColumn(state = listState, userScrollEnabled = false) {
                itemsIndexed(lines) { index, line ->
                    val sung = index == current
                    Text(
                        line.text.ifBlank { " " },
                        style = MaterialTheme.typography.titleLarge,
                        fontWeight = if (sung) FontWeight.Bold else FontWeight.Normal,
                        color = when {
                            !lyrics.synced || sung -> KinoraColors.Text
                            else -> KinoraColors.Muted
                        },
                        modifier = Modifier.padding(vertical = 6.dp),
                    )
                }
            }
        }
    }
}

/** A panel along the right edge in the look of the player menu, for pages with more than rows. */
@Composable
fun SidePanel(title: String, modifier: Modifier = Modifier, width: Dp = 420.dp, content: @Composable ColumnScope.() -> Unit) {
    Column(
        modifier
            .fillMaxHeight()
            .width(width)
            .background(KinoraColors.Background.copy(alpha = 0.94f))
            .padding(top = Overscan.vertical, bottom = Overscan.vertical, start = 24.dp, end = Overscan.horizontal),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(PlayerIcons.ChevronLeft, contentDescription = null, tint = KinoraColors.Muted, modifier = Modifier.size(22.dp))
            Spacer(Modifier.width(6.dp))
            Text(title, style = MaterialTheme.typography.headlineSmall, color = KinoraColors.Text)
        }
        Spacer(Modifier.size(16.dp))
        content()
    }
}
