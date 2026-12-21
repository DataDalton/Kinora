package com.kinora.tv.ui.components

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.background
import androidx.compose.foundation.focusGroup
import androidx.compose.foundation.gestures.BringIntoViewSpec
import androidx.compose.foundation.gestures.LocalBringIntoViewSpec
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.grid.LazyGridState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.Stable
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.focus.FocusDirection
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.focusRestorer
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan
import kotlinx.coroutines.launch

/** How far a page has scrolled, and how to take it back to its top. */
@Stable
class PageScroll(val scrolled: () -> Boolean, val toTop: suspend () -> Unit) {
    companion object {
        /** A page that does not scroll, so the bar always shows. */
        val None = PageScroll({ false }, {})
    }
}

fun LazyListState.pageScroll() = PageScroll({ firstVisibleItemIndex > 0 || firstVisibleItemScrollOffset > 0 }, { animateScrollToItem(0) })

fun LazyGridState.pageScroll() = PageScroll({ firstVisibleItemIndex > 0 || firstVisibleItemScrollOffset > 0 }, { animateScrollToItem(0) })

fun ScrollState.pageScroll() = PageScroll({ value > 0 }, { animateScrollTo(0) })

/** Where page content starts, below the overscan margin and the bar. */
val WatchContentTop: Dp = Overscan.vertical + 44.dp

/**
 * Every Watch screen sits in this frame, so none goes without the bar. The bar floats over the
 * top of the page and the content starts below it at WatchContentTop. Once the page scrolls the
 * bar slides away, and it slides back when the page returns to its top or the remote presses up
 * from the first line of the page. Moving down out of the bar returns to the item last focused on
 * the page, or to its first item.
 */
@Composable
fun WatchScaffold(
    current: TopSection?,
    scroll: PageScroll = PageScroll.None,
    modifier: Modifier = Modifier,
    background: @Composable () -> Unit = {},
    content: @Composable BoxScope.() -> Unit,
) {
    val barEntry = remember { FocusRequester() }
    val pageEntry = remember { FocusRequester() }
    var barFocused by remember { mutableStateOf(false) }
    // Set when up was pressed with nothing above on the page, so the bar shows while the page scrolls up.
    var barCalled by remember { mutableStateOf(false) }
    val focusManager = LocalFocusManager.current
    val scope = rememberCoroutineScope()
    // Derived, so a scroll recomposes the frame when the bar comes or goes and not on every scrolled pixel.
    val currentScroll by rememberUpdatedState(scroll)
    val barVisible by remember { derivedStateOf { barFocused || barCalled || !currentScroll.scrolled() } }

    LaunchedEffect(barCalled) {
        if (barCalled) barEntry.requestFocusWhenPlaced { barFocused }
    }

    Box(modifier.fillMaxSize()) {
        background()
        Box(
            Modifier
                .fillMaxSize()
                .focusRequester(pageEntry)
                .focusRestorer()
                .focusGroup()
                .onKeyEvent { event ->
                    if (event.type != KeyEventType.KeyDown || event.key != Key.DirectionUp || barVisible) return@onKeyEvent false
                    if (focusManager.moveFocus(FocusDirection.Up)) return@onKeyEvent true
                    barCalled = true
                    scope.launch { scroll.toTop() }
                    true
                },
        ) {
            CompositionLocalProvider(LocalBringIntoViewSpec provides ComfortBringIntoView) {
                content()
            }
        }
        AnimatedVisibility(
            visible = barVisible,
            enter = slideInVertically { -it } + fadeIn(),
            exit = slideOutVertically { -it } + fadeOut(),
            modifier = Modifier.align(Alignment.TopCenter),
        ) {
            Box(
                Modifier
                    .fillMaxWidth()
                    .background(Brush.verticalGradient(listOf(KinoraColors.Background.copy(alpha = BAR_SHADE), Color.Transparent)))
                    // The bar floats over the page, so the page is not below it for the focus search.
                    .onKeyEvent { event ->
                        if (event.key != Key.DirectionDown || !barFocused) return@onKeyEvent false
                        if (event.type == KeyEventType.KeyDown) pageEntry.tryRequestFocus()
                        true
                    }
                    .padding(start = Overscan.horizontal, end = Overscan.horizontal, top = Overscan.vertical, bottom = 12.dp),
            ) {
                TopBar(
                    current,
                    barEntry,
                    Modifier.onFocusChanged {
                        barFocused = it.hasFocus
                        if (!it.hasFocus) barCalled = false
                    },
                )
            }
        }
    }
}

// How dark the top of the bar's shade is, the web bar's 92 percent.
private const val BAR_SHADE = 0.92f

/**
 * Scrolls a focused item fully into view with a margin on both sides, so a focused card with its
 * scaled ring and label never sits against or past the edge of the screen. An item already inside
 * the margins does not move the page. An item too large for the margins lines up with the leading
 * margin. Every scrolling list and grid inside WatchScaffold uses it, both down the page and along
 * rows.
 */
object ComfortBringIntoView : BringIntoViewSpec {
    override fun calculateScrollDistance(offset: Float, size: Float, containerSize: Float): Float {
        val margin = containerSize * COMFORT_MARGIN
        val trailingEdge = offset + size
        return when {
            size + margin * 2 > containerSize -> offset - margin
            offset < margin -> offset - margin
            trailingEdge > containerSize - margin -> trailingEdge - (containerSize - margin)
            else -> 0f
        }
    }
}

// The margin kept around a focused item, as a share of the scrolling container's length.
private const val COMFORT_MARGIN = 0.12f

/**
 * Remembers which item of a page had the focus, by a key that survives leaving the screen, so
 * coming back to the page puts the focus where it was.
 */
@Stable
class FocusMemory(initial: String?) {
    var key by mutableStateOf(initial)
    val requester = FocusRequester()
    var restored by mutableStateOf(false)
}

@Composable
fun rememberFocusMemory(): FocusMemory {
    var saved by rememberSaveable { mutableStateOf<String?>(null) }
    val memory = remember { FocusMemory(saved) }
    LaunchedEffect(memory) {
        snapshotFlow { memory.key }.collect { saved = it }
    }
    return memory
}

/**
 * Marks an item of the page. The remembered item carries the memory's requester. Each item derives
 * whether it is that one, so a focus move recomposes the item left and the item reached only.
 */
fun Modifier.remembered(memory: FocusMemory, key: String): Modifier = this
    .composed {
        val carriesRequester by remember(memory, key) { derivedStateOf { memory.key == key } }
        if (carriesRequester) Modifier.focusRequester(memory.requester) else Modifier
    }
    .onFocusChanged {
        if (it.isFocused) {
            memory.key = key
            memory.restored = true
        }
    }

/**
 * Puts the focus on the remembered item, or on first when nothing is remembered yet or the
 * remembered item is gone. Each request waits a frame, so the item draws its focused look.
 */
suspend fun FocusMemory.restore(first: FocusRequester) {
    restored = false
    if (key != null) {
        requester.requestFocusWhenPlaced { restored }
        if (restored) return
    }
    first.requestFocusWhenPlaced { restored }
}
