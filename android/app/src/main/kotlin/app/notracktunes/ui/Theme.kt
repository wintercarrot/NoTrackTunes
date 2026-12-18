package app.notracktunes.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.platform.LocalContext

@Composable
fun NttTheme(content: @Composable () -> Unit) {
    val dark = when (Appearance.mode) { "light" -> false; "dark", "black" -> true; else -> isSystemInDarkTheme() }
    val black = Appearance.mode == "black"
    val ctx = LocalContext.current
    var colors = if (Appearance.accent == "dynamic" && Appearance.dynamicAvailable) {
        if (dark) dynamicDarkColorScheme(ctx) else dynamicLightColorScheme(ctx)
    } else {
        val a = Appearance.ACCENTS[Appearance.accent] ?: Appearance.ACCENTS.getValue("green")
        if (dark) darkColorScheme(
            primary = lerp(a, Color.White, 0.15f), onPrimary = Color.Black,
            primaryContainer = lerp(a, Color.Black, 0.55f), onPrimaryContainer = lerp(a, Color.White, 0.8f),
            secondaryContainer = lerp(a, Color(0xFF1B1E23), 0.8f),
            background = Color(0xFF121417), surface = Color(0xFF1B1E23), surfaceContainer = Color(0xFF1F2328),
        ) else lightColorScheme(
            primary = lerp(a, Color.Black, 0.15f), onPrimary = Color.White,
            primaryContainer = lerp(a, Color.White, 0.8f), onPrimaryContainer = lerp(a, Color.Black, 0.6f),
            secondaryContainer = lerp(a, Color.White, 0.88f),
        )
    }
    if (black) colors = colors.copy(background = Color.Black, surface = Color.Black, surfaceContainer = Color(0xFF0C0C0C),
        surfaceContainerLow = Color(0xFF080808), surfaceContainerHigh = Color(0xFF141414), surfaceVariant = Color(0xFF161616))
    MaterialTheme(colorScheme = colors, content = content)
}
