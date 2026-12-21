package com.kinora.tv.ui

import android.app.Application
import androidx.compose.foundation.focusable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.key
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.requestFocus
import androidx.compose.ui.unit.dp
import com.kinora.tv.ui.components.FocusMemory
import com.kinora.tv.ui.components.remembered
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** Counts how often items compose, which is what a focus move costs on a slow TV. */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [36])
class ScrollCostTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun aFocusMoveComposesOnlyTheItemsItTouches() {
        val memory = FocusMemory(null)
        var composed = 0
        compose.setContent {
            Column {
                repeat(ITEMS) { index ->
                    key(index) {
                        Item(memory, index) { composed++ }
                    }
                }
            }
        }
        compose.onNodeWithTag("item0").requestFocus()
        compose.waitForIdle()
        composed = 0
        compose.onNodeWithTag("item5").requestFocus()
        compose.waitForIdle()
        assertEquals("5", memory.key)
        assertTrue("$composed of $ITEMS items composed", composed <= 2)
    }

    @Composable
    private fun Item(memory: FocusMemory, index: Int, onComposed: () -> Unit) {
        SideEffect(onComposed)
        Box(Modifier.testTag("item$index").remembered(memory, "$index").focusable().size(20.dp))
    }

    private companion object {
        const val ITEMS = 30
    }
}
