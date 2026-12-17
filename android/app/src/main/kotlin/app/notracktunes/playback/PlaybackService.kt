package app.notracktunes.playback

import android.app.PendingIntent
import android.content.Intent
import android.net.Uri
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.Player
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.session.MediaSession
import androidx.media3.session.MediaSessionService
import app.notracktunes.MainActivity
import app.notracktunes.NttApp
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * Native playback: background audio, notification, lock screen, headset/Bluetooth buttons.
 * Streams from the NoTrackTunes server with the same authenticated HTTP client as the API.
 */
class PlaybackService : MediaSessionService() {
    private var session: MediaSession? = null
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var ticker: Job? = null
    private var scrobbling = false

    // Listening-time tracking for play counts / scrobbles (seeking doesn't count).
    private var playedMs = 0L
    private var reported = false
    private var startedAt = 0.0
    private var lastSave = 0L

    private val app get() = application as NttApp

    override fun onCreate() {
        super.onCreate()
        val dataSource = OkHttpDataSource.Factory(app.http)
        val player = ExoPlayer.Builder(this)
            .setMediaSourceFactory(DefaultMediaSourceFactory(this).setDataSourceFactory(dataSource))
            .setAudioAttributes(
                AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(),
                /* handleAudioFocus = */ true,
            )
            .setHandleAudioBecomingNoisy(true) // pause when headphones are unplugged
            .setWakeMode(C.WAKE_MODE_NETWORK)
            .build()
        player.addListener(listener)

        val openApp = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        session = MediaSession.Builder(this, player)
            .setSessionActivity(openApp)
            .setCallback(callback)
            .build()

        scope.launch { scrobbling = runCatching { app.api()?.features()?.get("scrobbling") == true }.getOrDefault(false) }
    }

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo): MediaSession? = session

    override fun onTaskRemoved(rootIntent: Intent?) {
        val p = session?.player
        if (p == null || !p.playWhenReady || p.mediaItemCount == 0) stopSelf()
    }

    override fun onDestroy() {
        session?.player?.let { savePosition(it, force = true) }
        scope.cancel()
        session?.run { player.release(); release() }
        session = null
        super.onDestroy()
    }

    private val callback = object : MediaSession.Callback {
        override fun onConnect(session: MediaSession, controller: MediaSession.ControllerInfo): MediaSession.ConnectionResult {
            // Only our own UI and trusted system components (lock screen, Bluetooth, Android Auto)
            // may control playback; other apps on the device are refused.
            if (controller.packageName != packageName && !controller.isTrusted) {
                return MediaSession.ConnectionResult.reject()
            }
            return super.onConnect(session, controller)
        }

        // Controllers can't send URIs; resolve each item (mediaId = track id) to its stream URL here.
        override fun onAddMediaItems(
            mediaSession: MediaSession, controller: MediaSession.ControllerInfo, mediaItems: MutableList<MediaItem>,
        ): ListenableFuture<MutableList<MediaItem>> {
            val api = app.api() ?: return Futures.immediateFuture(mutableListOf())
            val resolved = mediaItems.mapNotNull { item ->
                val id = item.mediaId.toIntOrNull() ?: return@mapNotNull null
                item.buildUpon().setUri(Uri.parse(api.streamUrl(id))).build()
            }.toMutableList()
            return Futures.immediateFuture(resolved)
        }
    }

    private val listener = object : Player.Listener {
        override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) {
            playedMs = 0; reported = false; startedAt = System.currentTimeMillis() / 1000.0
        }

        override fun onIsPlayingChanged(isPlaying: Boolean) {
            val p = session?.player ?: return
            if (isPlaying) startTicker(p) else { ticker?.cancel(); savePosition(p, force = true) }
        }
    }

    private fun startTicker(p: Player) {
        ticker?.cancel()
        ticker = scope.launch {
            var last = System.currentTimeMillis()
            while (isActive) {
                delay(1000)
                val now = System.currentTimeMillis()
                if (p.isPlaying) playedMs += now - last
                last = now
                maybeReport(p)
                savePosition(p, force = false)
            }
        }
    }

    private fun currentTrackId(p: Player): Int? = p.currentMediaItem?.mediaId?.toIntOrNull()

    private fun maybeReport(p: Player) {
        if (reported) return
        val id = currentTrackId(p) ?: return
        val durMs = p.duration.takeIf { it != C.TIME_UNSET && it > 0 }
        val thresholdMs = if (durMs != null) minOf(240_000L, durMs / 2) else 240_000L
        if (playedMs < thresholdMs) return
        reported = true
        val played = playedMs / 1000.0
        val started = startedAt
        val api = app.api() ?: return
        scope.launch(Dispatchers.IO) {
            runCatching { api.recordPlay(id) }
            if (scrobbling) runCatching { api.listen(id, played, started) }
        }
    }

    /** Save the position on the server for handoff ("resume where you left off"). */
    private fun savePosition(p: Player, force: Boolean) {
        val now = System.currentTimeMillis()
        if (!force && now - lastSave < 10_000) return
        val id = currentTrackId(p) ?: return
        lastSave = now
        val index = p.currentMediaItemIndex
        val seconds = p.currentPosition / 1000.0
        val api = app.api() ?: return
        scope.launch(Dispatchers.IO) { runCatching { api.setPosition(index, seconds, id) } }
    }
}
