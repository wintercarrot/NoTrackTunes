package app.notracktunes.playback

import android.content.Context
import androidx.media3.common.C
import androidx.media3.common.Metadata
import androidx.media3.common.Tracks
import androidx.media3.extractor.metadata.id3.TextInformationFrame
import androidx.media3.extractor.metadata.vorbis.VorbisComment
import kotlin.math.min
import kotlin.math.pow

/**
 * Volume leveling from the ReplayGain tags of the playing file (ID3 TXXX or Vorbis comments).
 * Gains are only ever applied as attenuation (the player can't amplify), limited by the peak so
 * nothing clips. Mode is per phone: off / track / album.
 */
object ReplayGain {
    private const val PREFS = "playback"
    private const val KEY = "replaygain"

    fun mode(context: Context): String = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY, "track") ?: "track"
    fun setMode(context: Context, mode: String) =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY, mode).apply()

    /** Linear volume factor (0..1) for the current tracks, or 1 when untagged / off. */
    fun factor(tracks: Tracks, mode: String): Float {
        if (mode == "off") return 1f
        val tags = HashMap<String, Float>()
        for (group in tracks.groups) {
            if (group.type != C.TRACK_TYPE_AUDIO) continue
            for (i in 0 until group.length) group.getTrackFormat(i).metadata?.let { collect(it, tags) }
        }
        val gain = if (mode == "album") tags["replaygain_album_gain"] ?: tags["replaygain_track_gain"]
                   else tags["replaygain_track_gain"] ?: tags["replaygain_album_gain"]
        val peak = if (mode == "album") tags["replaygain_album_peak"] ?: tags["replaygain_track_peak"]
                   else tags["replaygain_track_peak"] ?: tags["replaygain_album_peak"]
        gain ?: return 1f
        var f = 10.0.pow(gain / 20.0).toFloat()
        if (peak != null && peak > 0f) f = min(f, 1f / peak)
        return f.coerceIn(0.01f, 1f)
    }

    private val NUMBER = Regex("""^\s*([+-]?\d{1,3}(?:\.\d+)?)""")

    private fun put(key: String?, value: String?, into: MutableMap<String, Float>) {
        val k = key?.lowercase() ?: return
        if (!k.startsWith("replaygain_")) return
        val n = value?.let { NUMBER.find(it)?.groupValues?.get(1)?.toFloatOrNull() } ?: return
        val ok = if (k.endsWith("gain")) n in -60f..30f else n > 0f && n <= 10f
        if (ok) into[k] = n
    }

    @Suppress("DEPRECATION")
    private fun collect(md: Metadata, into: MutableMap<String, Float>) {
        for (i in 0 until md.length()) when (val e = md.get(i)) {
            is TextInformationFrame -> if (e.id == "TXXX") put(e.description, e.values.firstOrNull(), into)
            is VorbisComment -> put(e.key, e.value, into)
        }
    }
}
