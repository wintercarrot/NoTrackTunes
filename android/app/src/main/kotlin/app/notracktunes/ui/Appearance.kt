package app.notracktunes.ui

import android.content.Context
import android.os.Build
import androidx.compose.foundation.text.InlineTextContent
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.TextUnit
import java.util.Locale
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.size
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp

/** Theme + language, chosen in More → Appearance & language. Stored on the phone only. */
object Appearance {
    /** "system", "light", "dark", "black" (true black for OLED screens). */
    var mode by mutableStateOf("system")
    /** One of [ACCENTS] keys, or "dynamic" (Android 12+: colours from the wallpaper). */
    var accent by mutableStateOf("green")
    /** "system", "en", "de". */
    var language by mutableStateOf("system")

    val ACCENTS = linkedMapOf(
        "green" to Color(0xFF3FA57A), "blue" to Color(0xFF3B82F6), "purple" to Color(0xFF8B5CF6), "pink" to Color(0xFFE0457B),
        "red" to Color(0xFFE5484D), "orange" to Color(0xFFF08A24), "teal" to Color(0xFF14A3A3), "gold" to Color(0xFFC9A227),
    )
    val dynamicAvailable get() = Build.VERSION.SDK_INT >= 31

    private fun prefs(c: Context) = c.getSharedPreferences("appearance", Context.MODE_PRIVATE)
    fun load(c: Context) {
        val p = prefs(c)
        mode = p.getString("mode", "system")!!; accent = p.getString("accent", "green")!!; language = p.getString("language", "system")!!
    }
    fun save(c: Context) {
        prefs(c).edit().putString("mode", mode).putString("accent", accent).putString("language", language).apply()
        applyIcon(c)
    }

    /** Switch the launcher icon to the accent colour ("dynamic" keeps green; themed icons follow the wallpaper). */
    fun applyIcon(c: Context) {
        val want = if (accent in ACCENTS) accent else "green"
        val pm = c.packageManager
        ACCENTS.keys.forEach { k ->
            val comp = android.content.ComponentName(c, "app.notracktunes.Launcher_$k")
            val state = if (k == want) android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED
                        else android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DISABLED
            if (pm.getComponentEnabledSetting(comp) != state && !(k == "green" && k == want &&
                    pm.getComponentEnabledSetting(comp) == android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DEFAULT))
                runCatching { pm.setComponentEnabledSetting(comp, state, android.content.pm.PackageManager.DONT_KILL_APP) }
        }
    }

    val german: Boolean get() = when (language) { "de" -> true; "en" -> false; else -> Locale.getDefault().language == "de" }
}

/** Translate a UI text (English is the source). Unknown texts stay English. */
fun tr(s: String): String {
    if (!Appearance.german) return s
    German.words[s]?.let { return it }
    for ((re, f) in German.patterns) re.matchEntire(s)?.let { return f(it.groupValues) }
    return s
}

/** The app's Text: like Material's, but translated. Every screen in this package uses it. */
@Composable
fun Text(
    text: String, modifier: Modifier = Modifier, color: Color = Color.Unspecified, fontSize: TextUnit = TextUnit.Unspecified,
    fontStyle: FontStyle? = null, fontWeight: FontWeight? = null, textAlign: TextAlign? = null,
    lineHeight: TextUnit = TextUnit.Unspecified, overflow: TextOverflow = TextOverflow.Clip, softWrap: Boolean = true,
    maxLines: Int = Int.MAX_VALUE, minLines: Int = 1, onTextLayout: ((TextLayoutResult) -> Unit)? = null,
    style: TextStyle = androidx.compose.material3.LocalTextStyle.current,
) = androidx.compose.material3.Text(tr(text), modifier, color = color, fontSize = fontSize, fontStyle = fontStyle,
    fontWeight = fontWeight, textAlign = textAlign, lineHeight = lineHeight, overflow = overflow, softWrap = softWrap,
    maxLines = maxLines, minLines = minLines, onTextLayout = onTextLayout, style = style)

@Composable
fun Text(
    text: androidx.compose.ui.text.AnnotatedString, modifier: Modifier = Modifier, color: Color = Color.Unspecified,
    style: TextStyle = androidx.compose.material3.LocalTextStyle.current, maxLines: Int = Int.MAX_VALUE,
    inlineContent: Map<String, InlineTextContent> = emptyMap(),
) = androidx.compose.material3.Text(text, modifier, color, maxLines = maxLines, inlineContent = inlineContent, style = style)

/** More → Appearance & language: theme, accent colour, language (applied right away). */
@Composable
fun AppearanceSettings() {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    @Composable
    fun chips(options: List<Pair<String, String>>, current: String, pick: (String) -> Unit) =
        androidx.compose.foundation.layout.FlowRow(horizontalArrangement = androidx.compose.foundation.layout.Arrangement.spacedBy(8.dp)) {
            options.forEach { (k, l) ->
                androidx.compose.material3.FilterChip(current == k, { pick(k); Appearance.save(ctx) }, label = { Text(l) })
            }
        }
    Text("Theme", style = androidx.compose.material3.MaterialTheme.typography.labelLarge)
    chips(listOf("system" to "System", "light" to "Light", "dark" to "Dark", "black" to "Black"), Appearance.mode) { Appearance.mode = it }
    Text("Colour", style = androidx.compose.material3.MaterialTheme.typography.labelLarge)
    androidx.compose.foundation.layout.FlowRow(horizontalArrangement = androidx.compose.foundation.layout.Arrangement.spacedBy(10.dp),
        verticalArrangement = androidx.compose.foundation.layout.Arrangement.spacedBy(8.dp)) {
        Appearance.ACCENTS.forEach { (k, c) ->
            val sel = Appearance.accent == k
            androidx.compose.foundation.layout.Box(Modifier.size(if (sel) 40.dp else 34.dp)
                .clip(androidx.compose.foundation.shape.CircleShape).background(c)
                .clickable { Appearance.accent = k; Appearance.save(ctx) }, contentAlignment = androidx.compose.ui.Alignment.Center) {
                if (sel) androidx.compose.material3.Text("✓", color = Color.White)
            }
        }
        if (Appearance.dynamicAvailable) androidx.compose.material3.FilterChip(Appearance.accent == "dynamic",
            { Appearance.accent = "dynamic"; Appearance.save(ctx) }, label = { Text("From wallpaper") })
    }
    Text("Language", style = androidx.compose.material3.MaterialTheme.typography.labelLarge)
    chips(listOf("system" to "System", "en" to "English", "de" to "Deutsch"), Appearance.language) { Appearance.language = it }
}
