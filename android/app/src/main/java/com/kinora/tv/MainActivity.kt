package com.kinora.tv

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.tv.material3.LocalContentColor
import com.kinora.tv.navigation.KinoraNavHost
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.KinoraTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Lets Compose see the keyboard insets, which the text fields read to end typing.
        enableEdgeToEdge()
        val container = (application as KinoraApplication).container
        setContent {
            KinoraTheme {
                CompositionLocalProvider(LocalContentColor provides KinoraColors.Text) {
                    Box(Modifier.fillMaxSize().background(KinoraColors.Background)) {
                        KinoraNavHost(container)
                    }
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        // Continues an update install once the viewer allowed Kinora to install apps.
        (application as KinoraApplication).updates.onResume()
        // Moves back to the server's local address when the TV was using its public one.
        (application as KinoraApplication).container.client.onForeground()
    }
}
