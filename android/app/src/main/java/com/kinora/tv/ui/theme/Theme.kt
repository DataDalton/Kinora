package com.kinora.tv.ui.theme

import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Typography
import androidx.tv.material3.darkColorScheme
import com.kinora.tv.R

/** The colors of the web Watch mode, so the TV and the browser look alike. */
object KinoraColors {
    val Background = Color(0xFF0A0A0A)
    val Surface = Color(0xFF171717)
    val SurfaceRaised = Color(0xFF262626)
    val Text = Color(0xFFF5F5F5)
    val Muted = Color(0xFFA3A3A3)
    val Accent = Color(0xFF3B82F6)
    val Danger = Color(0xFFEF4444)
    val Success = Color(0xFF22C55E)
    val FocusBorder = Color(0xFFFFFFFF)
}

/**
 * Spacing that keeps content inside the area every TV shows. Televisions that overscan cut
 * up to five percent from each edge of the 1280 by 720 dp layout.
 */
object Overscan {
    val horizontal = 64.dp
    val vertical = 36.dp
    val padding = PaddingValues(horizontal = horizontal, vertical = vertical)
}

/** Inter, the typeface of the web app, bundled under the SIL Open Font License. */
val Inter = FontFamily(
    Font(R.font.inter_regular, FontWeight.Normal),
    Font(R.font.inter_medium, FontWeight.Medium),
    Font(R.font.inter_semibold, FontWeight.SemiBold),
    Font(R.font.inter_bold, FontWeight.Bold),
)

private fun TextStyle.inInter() = copy(fontFamily = Inter)

/** The default TV type scale set in Inter. */
private val InterTypography = Typography().run {
    Typography(
        displayLarge = displayLarge.inInter(),
        displayMedium = displayMedium.inInter(),
        displaySmall = displaySmall.inInter(),
        headlineLarge = headlineLarge.inInter(),
        headlineMedium = headlineMedium.inInter(),
        headlineSmall = headlineSmall.inInter(),
        titleLarge = titleLarge.inInter(),
        titleMedium = titleMedium.inInter(),
        titleSmall = titleSmall.inInter(),
        bodyLarge = bodyLarge.inInter(),
        bodyMedium = bodyMedium.inInter(),
        bodySmall = bodySmall.inInter(),
        labelLarge = labelLarge.inInter(),
        labelMedium = labelMedium.inInter(),
        labelSmall = labelSmall.inInter(),
    )
}

/**
 * How much of its natural size the interface is drawn at. A television reports a 960 by 540 dp
 * screen, which draws every control large. At three quarters the same screen lays out as 1280 by
 * 720 dp, so more fits and each control covers less of the picture.
 */
const val INTERFACE_SCALE = 0.75f

@Composable
fun KinoraTheme(content: @Composable () -> Unit) {
    val density = LocalDensity.current
    val scaled = remember(density) { Density(density.density * INTERFACE_SCALE, density.fontScale) }
    CompositionLocalProvider(LocalDensity provides scaled) { KinoraColorsAndType(content) }
}

@Composable
private fun KinoraColorsAndType(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = darkColorScheme(
            primary = KinoraColors.Accent,
            onPrimary = Color.White,
            background = KinoraColors.Background,
            onBackground = KinoraColors.Text,
            surface = KinoraColors.Surface,
            onSurface = KinoraColors.Text,
            surfaceVariant = KinoraColors.SurfaceRaised,
            onSurfaceVariant = KinoraColors.Muted,
            error = KinoraColors.Danger,
            border = KinoraColors.FocusBorder,
        ),
        typography = InterTypography,
        content = content,
    )
}
