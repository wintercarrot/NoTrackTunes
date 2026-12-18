package app.notracktunes.playback

import android.content.Context
import android.content.SharedPreferences
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.media.audiofx.BassBoost
import android.media.audiofx.Equalizer
import android.media.audiofx.LoudnessEnhancer
import androidx.media3.common.PlaybackParameters
import androidx.media3.common.audio.ChannelMixingAudioProcessor
import androidx.media3.common.audio.ChannelMixingMatrix
import androidx.media3.exoplayer.ExoPlayer
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlin.math.abs
import kotlin.math.ln

/**
 * Equalizer & sound settings, one profile per kind of output (phone speaker / headphones / Bluetooth),
 * so the EQ for your headphones doesn't change how the speaker sounds. Everything stays on the phone.
 *
 * Uses Android's built-in audio effects on the player's audio session (equalizer, bass boost,
 * loudness), Media3's channel mixer for mono, and the player's playback speed.
 */
@Serializable
data class SoundProfile(
    val eq: Boolean = false,
    val preset: String = "Flat",
    val gains: List<Float> = List(BANDS.size) { 0f },   // dB at BANDS
    val bass: Int = 0,                                  // 0..1000
    val boost: Int = 0,                                 // 0..1000 mB extra loudness
    val speed: Float = 1f,
    val mono: Boolean = false,
)

/** The 10-band curve we store (Hz); mapped onto whatever bands the phone's equalizer has. */
val BANDS = listOf(31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)

val PRESETS: Map<String, List<Float>> = linkedMapOf(
    "Flat" to List(10) { 0f },
    "Bass boost" to listOf(6f, 5f, 4f, 2f, 0f, 0f, 0f, 0f, 0f, 0f),
    "Treble boost" to listOf(0f, 0f, 0f, 0f, 0f, 1f, 2f, 4f, 5f, 6f),
    "Vocal" to listOf(-2f, -2f, -1f, 1f, 3f, 4f, 3f, 1f, 0f, -1f),
    "Rock" to listOf(4f, 3f, 2f, 0f, -1f, -1f, 1f, 2f, 3f, 4f),
    "Pop" to listOf(-1f, 0f, 2f, 3f, 4f, 3f, 1f, 0f, -1f, -1f),
    "Jazz" to listOf(3f, 2f, 1f, 2f, -1f, -1f, 0f, 1f, 2f, 3f),
    "Classical" to listOf(4f, 3f, 2f, 1f, -1f, -1f, 0f, 2f, 3f, 4f),
    "Electronic" to listOf(5f, 4f, 1f, 0f, -2f, 1f, 0f, 1f, 4f, 5f),
    "Loudness" to listOf(5f, 4f, 2f, 0f, -1f, 0f, 0f, 2f, 4f, 5f),
    "Podcast / speech" to listOf(-4f, -3f, -1f, 1f, 3f, 4f, 4f, 2f, 0f, -2f),
)

object Sound {
    private const val PREFS = "sound"
    private val json = Json { ignoreUnknownKeys = true }
    val OUTPUTS = linkedMapOf("speaker" to "Speaker", "headphones" to "Headphones", "bluetooth" to "Bluetooth")

    fun prefs(c: Context): SharedPreferences = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    fun get(c: Context, output: String): SoundProfile =
        prefs(c).getString(output, null)?.let { runCatching { json.decodeFromString(SoundProfile.serializer(), it) }.getOrNull() } ?: SoundProfile()
    fun put(c: Context, output: String, p: SoundProfile) =
        prefs(c).edit().putString(output, json.encodeToString(SoundProfile.serializer(), p)).apply()

    /** Kind of output the audio currently goes to. */
    fun currentOutput(c: Context): String {
        val am = c.getSystemService(Context.AUDIO_SERVICE) as AudioManager
        val types = am.getDevices(AudioManager.GET_DEVICES_OUTPUTS).map { it.type }.toSet()
        return when {
            types.any { it in setOf(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, AudioDeviceInfo.TYPE_BLE_HEADSET, AudioDeviceInfo.TYPE_BLE_SPEAKER, AudioDeviceInfo.TYPE_BLE_BROADCAST) } -> "bluetooth"
            types.any { it in setOf(AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_USB_HEADSET) } -> "headphones"
            else -> "speaker"
        }
    }

    /** Mono needs to sit in the audio pipeline from the start; create it before building the player. */
    val mixer = ChannelMixingAudioProcessor().also { setMono(it, false) }

    fun setMono(m: ChannelMixingAudioProcessor, mono: Boolean) {
        for (n in 1..8) {
            val coeffs = FloatArray(n * n) { i -> if (mono && n == 2) 0.5f else if (i / n == i % n) 1f else 0f }
            m.putChannelMixingMatrix(ChannelMixingMatrix(n, n, coeffs))
        }
    }
}

/** Applies the current output's profile to a player; re-apply on output or settings changes. */
class SoundEngine(private val context: Context, private val player: ExoPlayer) {
    private var eq: Equalizer? = null
    private var bass: BassBoost? = null
    private var loud: LoudnessEnhancer? = null
    private var session = 0
    var lastOutput = ""; private set

    private fun ensure() {
        val sid = player.audioSessionId
        if (sid == session && eq != null) return
        release()
        session = sid
        if (sid == 0) return
        eq = runCatching { Equalizer(0, sid) }.getOrNull()
        bass = runCatching { BassBoost(0, sid) }.getOrNull()
        loud = runCatching { LoudnessEnhancer(sid) }.getOrNull()
    }

    fun apply() {
        ensure()
        lastOutput = Sound.currentOutput(context)
        val p = Sound.get(context, lastOutput)
        eq?.let { e ->
            runCatching {
                e.enabled = p.eq
                if (p.eq) {
                    val (lo, hi) = e.bandLevelRange.let { it[0].toInt() to it[1].toInt() }
                    for (b in 0 until e.numberOfBands) {
                        val center = e.getCenterFreq(b.toShort()) / 1000.0      // mHz -> Hz
                        val mb = (interpolate(p.gains, center) * 100).toInt().coerceIn(lo, hi)
                        e.setBandLevel(b.toShort(), mb.toShort())
                    }
                }
            }
        }
        bass?.let { b -> runCatching { b.enabled = p.bass > 0; if (p.bass > 0 && b.strengthSupported) b.setStrength(p.bass.toShort()) } }
        loud?.let { l -> runCatching { l.enabled = p.boost > 0; if (p.boost > 0) l.setTargetGain(p.boost) } }
        val speed = p.speed.coerceIn(0.5f, 2f)
        if (abs(player.playbackParameters.speed - speed) > 0.001f) player.playbackParameters = PlaybackParameters(speed)
        Sound.setMono(Sound.mixer, p.mono)   // takes effect from the next song (when the audio format is set up)
    }

    fun release() {
        listOf(eq, bass, loud).forEach { runCatching { it?.release() } }
        eq = null; bass = null; loud = null; session = 0
    }

    /** Linear interpolation of the stored 10-band curve on a log-frequency axis. */
    private fun interpolate(g: List<Float>, hz: Double): Float {
        if (g.size != BANDS.size) return 0f
        if (hz <= BANDS.first()) return g.first()
        if (hz >= BANDS.last()) return g.last()
        val i = BANDS.indexOfLast { it <= hz }
        val f = (ln(hz) - ln(BANDS[i].toDouble())) / (ln(BANDS[i + 1].toDouble()) - ln(BANDS[i].toDouble()))
        return (g[i] + (g[i + 1] - g[i]) * f).toFloat()
    }
}
