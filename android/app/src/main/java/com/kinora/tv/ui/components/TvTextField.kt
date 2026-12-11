package com.kinora.tv.ui.components

import android.view.inputmethod.InputMethodManager
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.input.OutputTransformation
import androidx.compose.foundation.text.input.TextFieldLineLimits
import androidx.compose.foundation.text.input.rememberTextFieldState
import androidx.compose.foundation.text.input.setTextAndPlaceCursorAtEnd
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusProperties
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.ui.theme.KinoraColors

/**
 * A text field for the remote. Moving the focus across it does not open the keyboard. Pressing
 * select starts typing, and Done, Back or a D-pad press up or down hands the focus back to the
 * field, so it never traps the focus. Typing ends with the keyboard hidden through the input
 * method service as well as Compose, and the text node loses the focus, so the next Back press
 * reaches the screen. A Back press the text node still sees ends typing and passes on to the
 * screen, since the keyboard takes Back for itself while it shows.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun TvTextField(
    value: String,
    onValueChange: (String) -> Unit,
    placeholder: String,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
    keyboardType: KeyboardType = KeyboardType.Text,
    imeAction: ImeAction = ImeAction.Done,
    onDone: () -> Unit = {},
    surfaceFocusRequester: FocusRequester = remember { FocusRequester() },
    startEditing: Boolean = false,
    secret: Boolean = false,
) {
    var editing by remember { mutableStateOf(false) }
    val fieldFocus = remember { FocusRequester() }
    val keyboard = LocalSoftwareKeyboardController.current
    val shape = RoundedCornerShape(10.dp)
    val fieldState = rememberTextFieldState(value)

    // The field owns the text while typing and reports each change to the caller. A change made
    // by the caller is shown only when no typing is in progress, so a late echo of an earlier
    // value never replaces characters typed since.
    val currentValue by rememberUpdatedState(value)
    val currentOnChange by rememberUpdatedState(onValueChange)
    LaunchedEffect(fieldState) {
        snapshotFlow { fieldState.text.toString() }.collect { typed -> if (typed != currentValue) currentOnChange(typed) }
    }
    LaunchedEffect(value, editing) {
        if (!editing && fieldState.text.toString() != value) fieldState.setTextAndPlaceCursorAtEnd(value)
    }

    val view = LocalView.current
    val focusManager = LocalFocusManager.current

    fun hideKeyboard() {
        keyboard?.hide()
        view.context.getSystemService(InputMethodManager::class.java)?.hideSoftInputFromWindow(view.windowToken, 0)
    }

    fun finish(submit: Boolean) {
        editing = false
        hideKeyboard()
        val moved = try {
            surfaceFocusRequester.requestFocus()
        } catch (_: IllegalStateException) {
            false
        }
        if (!moved) focusManager.clearFocus(force = true)
        if (submit) onDone()
    }

    // A field that leaves the screen while typing takes its keyboard with it.
    DisposableEffect(Unit) {
        onDispose { if (editing) hideKeyboard() }
    }

    LaunchedEffect(editing) {
        if (editing) {
            fieldFocus.tryRequestFocus()
            keyboard?.show()
        }
    }
    // Back on the remote closes the keyboard without a key event reaching the field, so typing
    // ends when the keyboard goes away after it was shown.
    val imeVisible = WindowInsets.isImeVisible
    var imeShown by remember { mutableStateOf(false) }
    LaunchedEffect(imeVisible, editing) {
        if (editing && imeVisible) imeShown = true
        if (editing && imeShown && !imeVisible) {
            imeShown = false
            finish(submit = false)
        }
        if (!editing) imeShown = false
    }
    LaunchedEffect(startEditing) {
        if (startEditing) editing = true
    }

    Surface(
        onClick = { editing = true },
        modifier = modifier.fillMaxWidth().focusRequester(surfaceFocusRequester),
        shape = ClickableSurfaceDefaults.shape(shape),
        border = focusBorder(shape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.02f),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = KinoraColors.SurfaceRaised,
            contentColor = KinoraColors.Text,
            focusedContainerColor = KinoraColors.SurfaceRaised,
            focusedContentColor = KinoraColors.Text,
        ),
    ) {
        Row(Modifier.padding(horizontal = 18.dp, vertical = 14.dp), verticalAlignment = Alignment.CenterVertically) {
            if (icon != null) {
                Icon(icon, contentDescription = null, tint = KinoraColors.Muted, modifier = Modifier.size(24.dp))
                Spacer(Modifier.width(12.dp))
            }
            Box(Modifier.fillMaxWidth()) {
                if (value.isEmpty()) {
                    Text(placeholder, style = MaterialTheme.typography.titleMedium, color = KinoraColors.Muted)
                }
                BasicTextField(
                    state = fieldState,
                    lineLimits = TextFieldLineLimits.SingleLine,
                    // A secret such as a PIN shows one dot per character.
                    outputTransformation = if (secret) SecretMask else null,
                    textStyle = MaterialTheme.typography.titleMedium.copy(color = KinoraColors.Text),
                    cursorBrush = SolidColor(KinoraColors.Accent),
                    keyboardOptions = KeyboardOptions(keyboardType = keyboardType, imeAction = imeAction, autoCorrectEnabled = false),
                    onKeyboardAction = { finish(submit = true) },
                    modifier = Modifier
                        .fillMaxWidth()
                        .focusRequester(fieldFocus)
                        .focusProperties { canFocus = editing }
                        .onFocusChanged {
                            if (!it.isFocused && editing) {
                                editing = false
                                hideKeyboard()
                            }
                        }
                        .onPreviewKeyEvent { event ->
                            if (event.type != KeyEventType.KeyDown) return@onPreviewKeyEvent false
                            when (event.key) {
                                Key.Back, Key.Escape -> {
                                    if (editing) finish(submit = false)
                                    false
                                }

                                Key.DirectionUp, Key.DirectionDown -> {
                                    finish(submit = false)
                                    true
                                }

                                else -> false
                            }
                        },
                )
            }
        }
    }
}

private val SecretMask = OutputTransformation { replace(0, length, "•".repeat(length)) }
