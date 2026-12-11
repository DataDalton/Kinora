package com.kinora.tv.player

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import com.kinora.tv.core.playback.FrameRateMatching
import com.kinora.tv.core.playback.FrameRates
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.theme.KinoraColors
import kotlinx.coroutines.launch

/**
 * The frame rate matching choice for the settings screen. Each press moves to the next choice.
 * Switch display mode is offered only when the screen has more than one refresh rate at its
 * current resolution.
 */
@Composable
fun FrameRateSetting() {
    val context = LocalContext.current
    val settings = remember { PlayerServices.get(context).settings }
    val scope = rememberCoroutineScope()
    val current by settings.frameRateMatching.collectAsStateWithLifecycle(initialValue = FrameRateMatching.SEAMLESS)
    val canSwitch = remember { DeviceProbe.displayModes(context).let { (modes, mode) -> FrameRates.canSwitch(modes, mode) } }
    val choices = FrameRateMatching.entries.filter { it != FrameRateMatching.SWITCH || canSwitch || current == FrameRateMatching.SWITCH }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                "Frame rate matching",
                style = MaterialTheme.typography.titleMedium,
                color = KinoraColors.Muted,
                modifier = Modifier.width(200.dp),
            )
            KinoraButton(current.label, onClick = {
                val next = choices[(choices.indexOf(current) + 1) % choices.size]
                scope.launch { settings.setFrameRateMatching(next) }
            })
        }
        Text(
            when (current) {
                FrameRateMatching.OFF -> "The screen keeps its own refresh rate."

                FrameRateMatching.SEAMLESS -> "The screen follows the video's frame rate where it can change without going dark."

                FrameRateMatching.SWITCH ->
                    "The screen switches to a refresh rate that matches the video. Some screens go dark for a moment."
            },
            style = MaterialTheme.typography.bodyMedium,
            color = KinoraColors.Muted,
        )
    }
}
