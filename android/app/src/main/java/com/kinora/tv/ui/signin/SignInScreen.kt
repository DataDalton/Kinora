package com.kinora.tv.ui.signin

import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import com.kinora.tv.core.auth.DeviceSignInState
import com.kinora.tv.core.model.DeviceStartResponse
import com.kinora.tv.ui.components.ErrorPanel
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan
import okio.ByteString.Companion.decodeBase64

/** The QR code and user code, full screen, until a signed-in phone approves this TV. */
@Composable
fun SignInScreen(viewModel: SignInViewModel, onSignedIn: (needsProfile: Boolean) -> Unit, onChangeServer: () -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    LaunchedEffect(state) {
        (state as? SignInUiState.Done)?.let { onSignedIn(it.needsProfile) }
    }
    Box(Modifier.fillMaxSize().padding(Overscan.padding), contentAlignment = Alignment.Center) {
        when (val step = (state as? SignInUiState.Linking)?.state) {
            null, DeviceSignInState.Starting, DeviceSignInState.Approved -> LoadingIndicator()

            is DeviceSignInState.Waiting -> LinkCode(step.link, step.problem, onChangeServer)

            DeviceSignInState.Denied -> Column(horizontalAlignment = Alignment.CenterHorizontally) {
                ErrorPanel("The sign-in was declined on the phone.", onRetry = viewModel::restart)
            }

            DeviceSignInState.Expired -> Column(horizontalAlignment = Alignment.CenterHorizontally) {
                ErrorPanel("The sign-in code expired.", onRetry = viewModel::restart)
            }

            is DeviceSignInState.Failed -> Column(horizontalAlignment = Alignment.CenterHorizontally) {
                ErrorPanel(step.message, onRetry = viewModel::restart)
                KinoraButton("Change server", onClick = onChangeServer, icon = LucideIcons.Server)
            }
        }
    }
}

@Composable
private fun LinkCode(link: DeviceStartResponse, problem: String?, onChangeServer: () -> Unit) {
    val qr = remember(link.qrCode) { decodeDataUrl(link.qrCode) }
    Row(horizontalArrangement = Arrangement.spacedBy(56.dp), verticalAlignment = Alignment.CenterVertically) {
        Box(
            Modifier.size(340.dp).background(Color.White, RoundedCornerShape(16.dp)).padding(16.dp),
            contentAlignment = Alignment.Center,
        ) {
            if (qr != null) {
                Image(
                    bitmap = qr,
                    contentDescription = "QR code for ${link.verificationUrlComplete}",
                    filterQuality = FilterQuality.None,
                    modifier = Modifier.fillMaxSize(),
                )
            } else {
                Text(link.verificationUrl, color = Color.Black, style = MaterialTheme.typography.titleMedium)
            }
        }
        Column(Modifier.width(460.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            Text("Sign in to Kinora", style = MaterialTheme.typography.displaySmall, color = KinoraColors.Text)
            Text(
                "Scan the code with a phone that is signed in to Kinora, or open ${link.verificationUrl} and enter this code.",
                style = MaterialTheme.typography.titleMedium,
                color = KinoraColors.Muted,
            )
            Text(
                formatUserCode(link.userCode),
                style = MaterialTheme.typography.displayMedium.copy(fontFamily = FontFamily.Monospace, letterSpacing = 6.sp),
                color = KinoraColors.Text,
            )
            Text(
                "This TV shows as ${link.deviceName}.",
                style = MaterialTheme.typography.bodyLarge,
                color = KinoraColors.Muted,
            )
            if (problem != null) {
                Text(problem, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Danger)
            }
            KinoraButton("Change server", onClick = onChangeServer, icon = LucideIcons.Server)
        }
    }
}

/** The user code split in two halves with a dash, the way the server and the phone show it. */
fun formatUserCode(code: String): String {
    if (code.length < 2 || code.contains('-')) return code
    val half = code.length / 2
    return code.substring(0, half) + "-" + code.substring(half)
}

/** The image inside a base64 PNG data URL, or null when it does not decode. */
private fun decodeDataUrl(dataUrl: String?): ImageBitmap? {
    val encoded = dataUrl?.substringAfter("base64,", missingDelimiterValue = "")?.takeIf { it.isNotEmpty() } ?: return null
    val bytes = encoded.decodeBase64()?.toByteArray() ?: return null
    return BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap()
}
