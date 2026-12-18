package app.notracktunes.playback

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import androidx.media3.session.MediaController
import androidx.media3.session.SessionToken
import app.notracktunes.MainActivity
import app.notracktunes.R
import com.google.common.util.concurrent.ListenableFuture
import com.google.common.util.concurrent.MoreExecutors

/**
 * Optional ("Stay reachable" in the More tab): keeps the playback service — and with it the live
 * connection to your server — running while the app is closed, so your other devices can still
 * see this phone and start music on it. Shows a silent, low-priority notification (Android requires one).
 */
class ReachableService : Service() {
    private var controller: ListenableFuture<MediaController>? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val n = notification()
        if (Build.VERSION.SDK_INT >= 34) startForeground(ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        else startForeground(ID, n)
        if (controller == null) {
            // Being connected keeps PlaybackService alive (it owns the player and the live connection).
            controller = MediaController.Builder(this, SessionToken(this, ComponentName(this, PlaybackService::class.java))).buildAsync()
        }
        return START_STICKY
    }

    override fun onDestroy() {
        controller?.let { MediaController.releaseFuture(it) }
        controller = null
        super.onDestroy()
    }

    private fun notification(): Notification {
        val nm = getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(CHANNEL) == null)
            nm.createNotificationChannel(NotificationChannel(CHANNEL, "Remote control", NotificationManager.IMPORTANCE_MIN).apply {
                description = "Shown while this phone stays reachable for your other devices"
            })
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        return NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_devices)
            .setContentTitle("Reachable for your devices")
            .setContentText("Your computer can play music on this phone. Turn off in NoTrackTunes → More.")
            .setContentIntent(open).setOngoing(true).setSilent(true)
            .setPriority(NotificationCompat.PRIORITY_MIN)
            .build()
    }

    companion object {
        private const val CHANNEL = "reachable"
        private const val ID = 3001
        private const val PREFS = "playback"
        private const val KEY = "reachable"

        fun enabled(context: Context) = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(KEY, false)

        fun set(context: Context, on: Boolean) {
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean(KEY, on).apply()
            if (on) start(context) else context.stopService(Intent(context, ReachableService::class.java))
        }

        fun start(context: Context) {
            runCatching { ContextCompat.startForegroundService(context, Intent(context, ReachableService::class.java)) }
        }
    }
}

/** Restores "Stay reachable" after a reboot. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED) return
        if (ReachableService.enabled(context)) ReachableService.start(context)
        Alarm.schedule(context)   // alarms don't survive a reboot
    }
}
