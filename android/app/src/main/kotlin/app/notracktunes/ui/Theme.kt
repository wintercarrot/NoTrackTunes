package app.notracktunes.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

private val Accent = Color(0xFF4FB38A)

@Composable
fun NttTheme(content: @Composable () -> Unit) {
    val colors = if (isSystemInDarkTheme())
        darkColorScheme(primary = Accent, background = Color(0xFF121417), surface = Color(0xFF1B1E23))
    else lightColorScheme(primary = Color(0xFF2E8F67))
    MaterialTheme(colorScheme = colors, content = content)
}
