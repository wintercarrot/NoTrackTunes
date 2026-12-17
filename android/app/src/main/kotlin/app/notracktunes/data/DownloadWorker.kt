package app.notracktunes.data

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.content.pm.ServiceInfo
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.work.CoroutineWorker
import androidx.work.ForegroundInfo
import androidx.work.WorkerParameters
import app.notracktunes.NttApp
import app.notracktunes.R
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** Downloads the queued songs in the background, with a progress notification. */
class DownloadWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    private val app get() = applicationContext as NttApp

    override suspend fun getForegroundInfo(): ForegroundInfo = info(null, 0, 0)

    private fun info(title: String?, done: Int, total: Int): ForegroundInfo {
        val nm = applicationContext.getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 26 && nm.getNotificationChannel(CHANNEL) == null)
            nm.createNotificationChannel(NotificationChannel(CHANNEL, "Downloads", NotificationManager.IMPORTANCE_LOW))
        val n = NotificationCompat.Builder(applicationContext, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_download)
            .setContentTitle(if (total > 0) "Downloading ${done + 1} of $total" else "Downloading music")
            .setContentText(title ?: "")
            .setProgress(total, done, total == 0)
            .setOngoing(true).setSilent(true)
            .build()
        return if (Build.VERSION.SDK_INT >= 29) ForegroundInfo(NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
               else ForegroundInfo(NOTIF_ID, n)
    }

    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val api = app.awaitApi() ?: return@withContext Result.failure()
        runCatching { setForeground(info(null, 0, 0)) }  // keeps going when the app is closed
        val ok = app.downloads.runQueue(api) { title, done, total -> runCatching { setForegroundAsync(info(title, done, total)) } }
        if (ok) Result.success() else Result.retry()
    }

    companion object {
        const val CHANNEL = "downloads"
        const val NOTIF_ID = 2001
    }
}

/** Adds new songs of the "keep downloaded" playlists to the download queue. */
class PinnedPlaylistsWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val app = applicationContext as NttApp
        val api = app.awaitApi() ?: return Result.failure()
        return try {
            val tracks = app.downloads.pinnedIds().flatMap { id ->
                try { api.playlist(id).tracks } catch (e: ApiException) { if (e.code == 404) emptyList() else throw e }
            }
            app.downloads.download(tracks)
            Result.success()
        } catch (_: ApiException) {
            Result.retry()
        }
    }
}
