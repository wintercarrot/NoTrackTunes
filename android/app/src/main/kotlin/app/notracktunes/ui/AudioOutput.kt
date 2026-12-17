package app.notracktunes.ui

import android.content.Context
import android.content.Intent
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.media.MediaRouter2
import android.os.Build
import android.provider.Settings
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import kotlin.math.roundToInt

/** Where the phone's audio currently goes: "Phone speaker", or the Bluetooth/wired device name. */
@Composable
fun rememberOutputName(): String {
    val context = LocalContext.current
    val am = remember { context.getSystemService(Context.AUDIO_SERVICE) as AudioManager }
    var name by remember { mutableStateOf(currentOutput(am)) }
    DisposableEffect(am) {
        val cb = object : AudioDeviceCallback() {
            override fun onAudioDevicesAdded(added: Array<out AudioDeviceInfo>?) { name = currentOutput(am) }
            override fun onAudioDevicesRemoved(removed: Array<out AudioDeviceInfo>?) { name = currentOutput(am) }
        }
        am.registerAudioDeviceCallback(cb, null)
        onDispose { am.unregisterAudioDeviceCallback(cb) }
    }
    return name
}

private val PRIORITY = listOf(
    AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, AudioDeviceInfo.TYPE_BLE_HEADSET, AudioDeviceInfo.TYPE_BLE_SPEAKER,
    AudioDeviceInfo.TYPE_USB_HEADSET, AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_WIRED_HEADSET,
)

private fun currentOutput(am: AudioManager): String {
    val outs = am.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
    val best = PRIORITY.firstNotNullOfOrNull { type -> outs.firstOrNull { it.type == type } } ?: return "Phone speaker"
    return best.productName?.toString()?.takeIf { it.isNotBlank() && it != Build.MODEL } ?: when (best.type) {
        AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_WIRED_HEADSET -> "Headphones"
        AudioDeviceInfo.TYPE_USB_HEADSET -> "USB headset"
        else -> "Bluetooth"
    }
}

/** Android's own output picker (Bluetooth speakers/headphones); falls back to Bluetooth settings. */
fun openOutputSwitcher(context: Context) {
    if (Build.VERSION.SDK_INT >= 34 && runCatching { MediaRouter2.getInstance(context).showSystemOutputSwitcher() }.getOrDefault(false)) return
    runCatching { context.startActivity(Intent(Settings.ACTION_BLUETOOTH_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
}

/** The phone's media volume (same as the hardware buttons), as 0..1, kept in sync with button presses. */
class SystemVolume(private val am: AudioManager) {
    private val max = am.getStreamMaxVolume(AudioManager.STREAM_MUSIC).coerceAtLeast(1)
    var value by mutableStateOf(read()); private set
    fun read() = am.getStreamVolume(AudioManager.STREAM_MUSIC).toFloat() / max
    fun refresh() { value = read() }
    fun set(v: Float) {
        am.setStreamVolume(AudioManager.STREAM_MUSIC, (v.coerceIn(0f, 1f) * max).roundToInt(), 0)
        value = read()
    }
}

@Composable
fun rememberSystemVolume(): SystemVolume {
    val context = LocalContext.current
    val vol = remember { SystemVolume(context.getSystemService(Context.AUDIO_SERVICE) as AudioManager) }
    DisposableEffect(vol) {
        val observer = object : android.database.ContentObserver(android.os.Handler(android.os.Looper.getMainLooper())) {
            override fun onChange(selfChange: Boolean) = vol.refresh()
        }
        context.contentResolver.registerContentObserver(Settings.System.CONTENT_URI, true, observer)
        onDispose { context.contentResolver.unregisterContentObserver(observer) }
    }
    return vol
}
