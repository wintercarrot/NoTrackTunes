package app.notracktunes

import android.Manifest
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import app.notracktunes.ui.ConnectScreen
import app.notracktunes.ui.MainScreen
import app.notracktunes.ui.MainViewModel
import app.notracktunes.ui.NttTheme
import app.notracktunes.ui.PlayerConnection

private const val LOCAL_NET = "android.permission.ACCESS_LOCAL_NETWORK"

class MainActivity : ComponentActivity() {
    private val vm: MainViewModel by viewModels()
    private var player: PlayerConnection? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        // Notifications: playback controls on the lock screen / shade (13+).
        // Local network: Android 17 blocks connections to devices on the home network (the server, Sonos, …)
        // unless the app has this permission — without it, connecting by address fails.
        val perms = buildList {
            if (Build.VERSION.SDK_INT >= 33) add(Manifest.permission.POST_NOTIFICATIONS)
            if (Build.VERSION.SDK_INT >= 37) add(Manifest.permission.ACCESS_LOCAL_NETWORK)
        }.filter { checkSelfPermission(it) != android.content.pm.PackageManager.PERMISSION_GRANTED }
        if (perms.isNotEmpty()) {
            registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { res ->
                if (res[LOCAL_NET] == true) vm.ping()
            }.launch(perms.toTypedArray())
        }
        val conn = PlayerConnection(this).also { player = it }
        if (app.notracktunes.playback.ReachableService.enabled(this)) app.notracktunes.playback.ReachableService.start(this)
        val app = application as NttApp
        handlePairLink(intent)
        setContent {
            NttTheme {
                Surface(Modifier.fillMaxSize()) {
                    val settings by app.settings.collectAsStateWithLifecycle()
                    val s = settings
                    when {
                        s == null -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
                        !s.configured -> ConnectScreen(vm)
                        else -> MainScreen(vm, conn, s)
                    }
                }
            }
        }
    }

    /** Volume keys change the volume of the device you're controlling (otherwise: the phone's, as usual). */
    override fun onKeyDown(keyCode: Int, event: android.view.KeyEvent?): Boolean {
        if (keyCode == android.view.KeyEvent.KEYCODE_VOLUME_UP || keyCode == android.view.KeyEvent.KEYCODE_VOLUME_DOWN) {
            val v = vm.stepRemoteVolume(keyCode == android.view.KeyEvent.KEYCODE_VOLUME_UP)
            if (v != null) {
                volumeToast?.cancel()
                volumeToast = android.widget.Toast.makeText(this, app.notracktunes.ui.tr("Volume") + " ${(v * 100).toInt()} %",
                    android.widget.Toast.LENGTH_SHORT).also { it.show() }
                return true
            }
        }
        return super.onKeyDown(keyCode, event)
    }
    private var volumeToast: android.widget.Toast? = null

    override fun onNewIntent(intent: android.content.Intent) {
        super.onNewIntent(intent)
        handlePairLink(intent)
    }

    /** notracktunes://pair?… opened from the camera app: only used on the Connect screen. */
    private fun handlePairLink(intent: android.content.Intent?) {
        val p = intent?.dataString?.let { app.notracktunes.data.Pairing.parse(it) } ?: return
        intent.data = null
        val s = (application as NttApp).settings.value
        if (s == null || !s.configured) vm.pendingPairing = p
        else android.widget.Toast.makeText(this, "Disconnect first (More → Disconnect) to pair with a new server.", android.widget.Toast.LENGTH_LONG).show()
    }

    override fun onDestroy() {
        player?.release()  // the playback service keeps playing in the background
        super.onDestroy()
    }
}
