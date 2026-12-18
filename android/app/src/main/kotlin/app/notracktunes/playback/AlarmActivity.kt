package app.notracktunes.playback

import android.os.Build
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.lifecycleScope
import app.notracktunes.NttApp
import app.notracktunes.data.LocalLibrary
import app.notracktunes.data.Track
import app.notracktunes.ui.NttTheme
import app.notracktunes.ui.PlayerConnection
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.text.DateFormat
import java.util.Date

/** Shown over the lock screen when the alarm rings: plays the chosen music, getting louder. */
class AlarmActivity : ComponentActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= 27) { setShowWhenLocked(true); setTurnScreenOn(true) }
        else @Suppress("DEPRECATION") window.addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val cfg = Alarm.load(this)
        lifecycleScope.launch { AlarmPlayback.start(this@AlarmActivity) }
        setContent {
            NttTheme {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.fillMaxSize().padding(32.dp), verticalArrangement = Arrangement.Center,
                        horizontalAlignment = Alignment.CenterHorizontally) {
                        Text("⏰", style = MaterialTheme.typography.displayLarge)
                        Text(DateFormat.getTimeInstance(DateFormat.SHORT).format(Date()), style = MaterialTheme.typography.displayMedium)
                        Spacer(Modifier.height(8.dp))
                        Text(cfg.sourceName, style = MaterialTheme.typography.titleMedium)
                        Text(AlarmPlayback.status, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        Spacer(Modifier.height(32.dp))
                        Button(onClick = { AlarmPlayback.release(); AlarmReceiver.cancelNotification(this@AlarmActivity); finish() },
                            Modifier.fillMaxWidth().height(56.dp)) { Text("I'm awake — keep playing") }
                        Spacer(Modifier.height(12.dp))
                        OutlinedButton(onClick = { AlarmPlayback.stop(); AlarmReceiver.cancelNotification(this@AlarmActivity); Alarm.snooze(this@AlarmActivity); finish() },
                            Modifier.fillMaxWidth()) { Text("Snooze 10 minutes") }
                        Spacer(Modifier.height(12.dp))
                        OutlinedButton(onClick = { AlarmPlayback.stop(); AlarmReceiver.cancelNotification(this@AlarmActivity); finish() },
                            Modifier.fillMaxWidth()) { Text("Stop") }
                    }
                }
            }
        }
    }

}
