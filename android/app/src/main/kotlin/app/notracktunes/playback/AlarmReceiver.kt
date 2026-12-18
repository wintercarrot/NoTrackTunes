package app.notracktunes.playback

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import app.notracktunes.NttApp
import app.notracktunes.R
import app.notracktunes.data.LocalLibrary
import app.notracktunes.data.Track
import app.notracktunes.ui.PlayerConnection
import kotlinx.coroutines.delay

/** The alarm rang: start the music (getting louder) and show the alarm notification / screen. */
class AlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val app = context.applicationContext
        when (intent.action) {
            RING -> {
                // The music starts in the alarm screen: Android only gives audio focus to apps in the foreground.
                Alarm.rang(app)
                notify(app)
            }
            STOP -> { AlarmPlayback.stop(); cancelNotification(app) }
            SNOOZE -> { AlarmPlayback.stop(); cancelNotification(app); Alarm.snooze(app) }
        }
    }

    companion object {
        const val RING = "app.notracktunes.ALARM_RING"
        const val STOP = "app.notracktunes.ALARM_STOP"
        const val SNOOZE = "app.notracktunes.ALARM_SNOOZE"
        private const val CHANNEL = "alarm"
        const val NOTIFICATION_ID = 4711

        private fun action(c: Context, a: String, code: Int) = PendingIntent.getBroadcast(c, code,
            Intent(c, AlarmReceiver::class.java).setAction(a), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

        fun notify(c: Context) {
            val nm = c.getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(NotificationChannel(CHANNEL, "Wake-up alarm", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "Shown when your NoTrackTunes alarm rings"; setSound(null, null)
            })
            val screen = PendingIntent.getActivity(c, 5, Intent(c, AlarmActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_USER_ACTION), PendingIntent.FLAG_IMMUTABLE)
            val n = NotificationCompat.Builder(c, CHANNEL)
                .setSmallIcon(R.drawable.ic_stat_devices)
                .setContentTitle("⏰ Good morning")
                .setContentText(Alarm.load(c).sourceName)
                .setCategory(NotificationCompat.CATEGORY_ALARM)
                .setPriority(NotificationCompat.PRIORITY_MAX)
                .setFullScreenIntent(screen, true)
                .setContentIntent(screen)
                .setOngoing(true)
                .addAction(0, "Snooze 10 min", action(c, SNOOZE, 6))
                .addAction(0, "Stop", action(c, STOP, 7))
                .build()
            runCatching { nm.notify(NOTIFICATION_ID, n) }
        }

        fun cancelNotification(c: Context) = c.getSystemService(NotificationManager::class.java).cancel(NOTIFICATION_ID)
    }
}

/** Plays the alarm's music through the normal player service, from 10 % to full volume over a minute. */
object AlarmPlayback {
    private var conn: PlayerConnection? = null
    private var started = 0L
    var status: String = ""; private set

    suspend fun start(context: Context) {
        if (System.currentTimeMillis() - started < 60_000) return   // already ringing (screen re-created)
        started = System.currentTimeMillis()
        val app = context.applicationContext as NttApp
        val cfg = Alarm.load(app)
        val c0 = conn ?: PlayerConnection(app).also { conn = it }
        repeat(50) { if (c0.controller == null) delay(100) }
        val c = c0.controller ?: run { status = "Couldn't start the player"; return }
        val list: List<Track> = runCatching {
            val api = app.api()
            when {
                cfg.source.startsWith("playlist:") && api != null -> api.playlist(cfg.source.removePrefix("playlist:").toInt()).tracks
                cfg.source.startsWith("smart:") && api != null -> api.smart(cfg.source.removePrefix("smart:").toInt()).tracks
                cfg.source == "favourites" && api != null -> api.favourites().shuffled()
                api != null -> api.tracks(limit = 300).shuffled()
                else -> null
            }
        }.getOrNull()?.takeIf { it.isNotEmpty() }
            ?: app.downloads.tracks().shuffled().takeIf { it.isNotEmpty() }      // server away: downloaded songs
            ?: LocalLibrary.load(app).shuffled().take(100)                        // or the phone's own music
        if (list.isEmpty()) { status = "No music found"; return }
        status = "Playing ${list.size} songs"
        c.volume = 0.1f
        c0.play(list, 0)
        for (i in 1..30) { if (conn == null) return; c.volume = 0.1f + 0.9f * i / 30f; delay(2000) }
    }

    fun stop() {
        started = 0
        conn?.controller?.let { it.pause(); it.volume = 1f }
        conn?.release(); conn = null
    }

    /** "I'm awake": keep playing, just let go of the alarm. */
    fun release() { conn?.controller?.volume = 1f; conn?.release(); conn = null }
}
