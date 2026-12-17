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

class MainActivity : ComponentActivity() {
    private val vm: MainViewModel by viewModels()
    private var player: PlayerConnection? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (Build.VERSION.SDK_INT >= 33) {
            // For the playback notification (lock screen / notification shade controls).
            registerForActivityResult(ActivityResultContracts.RequestPermission()) {}.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        val conn = PlayerConnection(this).also { player = it }
        if (app.notracktunes.playback.ReachableService.enabled(this)) app.notracktunes.playback.ReachableService.start(this)
        val app = application as NttApp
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

    override fun onDestroy() {
        player?.release()  // the playback service keeps playing in the background
        super.onDestroy()
    }
}
