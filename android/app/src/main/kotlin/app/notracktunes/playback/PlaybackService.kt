package app.notracktunes.playback

import android.app.PendingIntent
import android.content.Intent
import android.net.Uri
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.Player
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.DataSourceBitmapLoader
import androidx.media3.session.CacheBitmapLoader
import com.google.common.util.concurrent.MoreExecutors
import java.util.concurrent.Executors
import androidx.media3.datasource.okhttp.OkHttpDataSource
import app.notracktunes.data.LiveCommand
import app.notracktunes.data.LocalLibrary
import android.os.Build
import kotlin.math.roundToInt
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.session.LibraryResult
import androidx.media3.session.MediaLibraryService
import androidx.media3.session.MediaLibraryService.LibraryParams
import androidx.media3.session.MediaLibraryService.MediaLibrarySession
import androidx.media3.session.MediaSession
import com.google.common.collect.ImmutableList
import com.google.common.util.concurrent.SettableFuture
import app.notracktunes.MainActivity
import app.notracktunes.ui.toMediaItem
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
class PlaybackService : MediaLibraryService() {
    private var session: MediaLibrarySession? = null
    private val browser by lazy { Browser(app) }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var ticker: Job? = null
    private var scrobbling = false

    // Listening-time tracking for play counts / scrobbles (seeking doesn't count).
    private var playedMs = 0L
    private var reported = false
    private var startedAt = 0.0
    private var lastSave = 0L

    private val app get() = application as NttApp
    private var sound: SoundEngine? = null
    private val soundPrefs = android.content.SharedPreferences.OnSharedPreferenceChangeListener { _, _ -> sound?.apply() }
    private val outputs = object : android.media.AudioDeviceCallback() {
        override fun onAudioDevicesAdded(added: Array<out android.media.AudioDeviceInfo>?) { sound?.apply() }
        override fun onAudioDevicesRemoved(removed: Array<out android.media.AudioDeviceInfo>?) { sound?.apply() }
    }

    override fun onCreate() {
        super.onCreate()
        // content:// for music on the phone, http(s) via the authenticated client for the server.
        val dataSource = DefaultDataSource.Factory(this, OkHttpDataSource.Factory(app.http))
        // Mono mixing has to be part of the audio pipeline (see Sound.kt).
        val renderers = object : androidx.media3.exoplayer.DefaultRenderersFactory(this) {
            override fun buildAudioSink(context: android.content.Context, enableFloatOutput: Boolean,
                                        enableAudioTrackPlaybackParams: Boolean): androidx.media3.exoplayer.audio.AudioSink =
                androidx.media3.exoplayer.audio.DefaultAudioSink.Builder(context).setAudioProcessors(arrayOf(Sound.mixer)).build()
        }
        val player = ExoPlayer.Builder(this, renderers)
            .setMediaSourceFactory(DefaultMediaSourceFactory(this).setDataSourceFactory(dataSource))
            .setAudioAttributes(
                AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(),
                /* handleAudioFocus = */ true,
            )
            .setHandleAudioBecomingNoisy(true) // pause when headphones are unplugged
            .setWakeMode(C.WAKE_MODE_NETWORK)
            .build()
        player.addListener(listener)
        SleepTimer.attach(player)
        // Equalizer & sound: per output (speaker / headphones / Bluetooth), re-applied when either changes.
        sound = SoundEngine(this, player).also { it.apply() }
        Sound.prefs(this).registerOnSharedPreferenceChangeListener(soundPrefs)
        (getSystemService(AUDIO_SERVICE) as android.media.AudioManager).registerAudioDeviceCallback(outputs, null)

        val openApp = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        session = MediaLibrarySession.Builder(this, player, callback)
            .setSessionActivity(openApp)
            // Load artwork through the authenticated client (the default loader wouldn't send the token).
            .setBitmapLoader(CacheBitmapLoader(DataSourceBitmapLoader(
                MoreExecutors.listeningDecorator(Executors.newSingleThreadExecutor()),
                DefaultDataSource.Factory(this, OkHttpDataSource.Factory(app.http)))))
            .build()

        scope.launch { scrobbling = runCatching { app.api()?.features()?.get("scrobbling") == true }.getOrDefault(false) }

        // Remote control: show up as a player on the server so other devices can control this phone.
        app.live.onCommand = { cmd -> session?.player?.let { handleCommand(it, cmd) } }
        scope.launch {
            app.settings.collect { s ->
                val base = s?.takeIf { it.hasServer }?.let { app.api()?.base }
                if (base == null) app.live.stop() else app.live.start(base, deviceName())
            }
        }
    }

    private fun deviceName(): String =
        (android.provider.Settings.Global.getString(contentResolver, "device_name") ?: Build.MODEL ?: "Android phone")

    private fun handleCommand(p: Player, c: LiveCommand) {
        when (c.action) {
            "play" -> p.play()
            "pause" -> p.pause()
            "toggle" -> if (p.isPlaying) p.pause() else p.play()
            "next" -> p.seekToNextMediaItem()
            "prev" -> p.seekToPrevious()
            "seek" -> p.seekTo(((c.position ?: 0.0) * 1000).toLong())
            "volume" -> {  // the phone's media volume, same as its hardware buttons
                val max = audio.getStreamMaxVolume(android.media.AudioManager.STREAM_MUSIC)
                audio.setStreamVolume(android.media.AudioManager.STREAM_MUSIC, ((c.volume ?: 1.0) * max).roundToInt(), 0)
            }
            "load" -> scope.launch {
                // "Continue here": load the shared server queue at the given track and position.
                val api = app.api() ?: return@launch
                val q = runCatching { api.queue() }.getOrNull() ?: return@launch
                val idx = c.queueIndex?.takeIf { it in q.tracks.indices } ?: return@launch
                p.setMediaItems(q.tracks.map { t -> resolve(t.toMediaItem()) }, idx, ((c.position ?: 0.0) * 1000).toLong())
                p.prepare()
                if (c.autoplay) p.play()
            }
        }
        reportLive(p, force = true)
    }

    private val audio by lazy { getSystemService(android.media.AudioManager::class.java) }
    private fun systemVolume(): Double = audio.getStreamVolume(android.media.AudioManager.STREAM_MUSIC).toDouble() /
        audio.getStreamMaxVolume(android.media.AudioManager.STREAM_MUSIC).coerceAtLeast(1)
    private var lastLive = 0L
    private fun reportLive(p: Player, force: Boolean) {
        val now = System.currentTimeMillis()
        if (!force && now - lastLive < 2000) return
        lastLive = now
        val md = p.mediaMetadata
        app.live.reportState(
            currentTrackId(p), md.title?.toString(), md.artist?.toString(), md.albumTitle?.toString(),
            p.currentPosition.coerceAtLeast(0) / 1000.0, p.duration.takeIf { it > 0 }?.div(1000.0) ?: 0.0,
            !p.isPlaying, systemVolume(), p.currentMediaItemIndex,
        )
    }

    /** Give an item its playable URI: a phone file (local:<id>) or the server stream. */
    private fun resolve(item: MediaItem): MediaItem {
        val id = item.mediaId
        if (id.startsWith("ep:")) {   // podcast episode, streamed from the server
            val ep = id.removePrefix("ep:").toIntOrNull() ?: return item
            return app.api()?.let { item.buildUpon().setUri(Uri.parse(it.episodeStreamUrl(ep))).build() } ?: item
        }
        // Prefer a downloaded copy on the phone (works without the server), then the server stream.
        val uri = if (id.startsWith("local:")) id.removePrefix("local:").toLongOrNull()?.let { LocalLibrary.uriFor(it) }
                  else id.toIntOrNull()?.let { n -> app.downloads.uriFor(n) ?: app.api()?.let { Uri.parse(it.streamUrl(n)) } }
        if (uri == null) return item
        val b = item.buildUpon().setUri(uri)
        // Server cover for the notification / lock screen (downloaded and phone files carry their own embedded art).
        val n = id.toIntOrNull()
        if (n != null && app.downloads.uriFor(n) == null && item.mediaMetadata.artworkUri == null)
            app.api()?.let { b.setMediaMetadata(item.mediaMetadata.buildUpon().setArtworkUri(Uri.parse(it.coverUrl(n))).build()) }
        return b.build()
    }

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo): MediaLibrarySession? = session

    /** Run a suspending browse call and hand the result to Media3 as a future. */
    private fun <T> future(block: suspend () -> LibraryResult<T>): ListenableFuture<LibraryResult<T>> {
        val f = SettableFuture.create<LibraryResult<T>>()
        scope.launch {
            @Suppress("UNCHECKED_CAST")
            f.set(try { block() } catch (e: Exception) { LibraryResult.ofError<Any>(LibraryResult.RESULT_ERROR_IO) as LibraryResult<T> })
        }
        return f
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        val p = session?.player
        if (p == null || !p.playWhenReady || p.mediaItemCount == 0) stopSelf()
    }

    override fun onDestroy() {
        session?.player?.let { savePosition(it, force = true); saveResume(it) }
        SleepTimer.detach()
        NowPlayingWidget.update(this, NowPlayingWidget.Info(null, null, false, null))
        app.live.onCommand = null
        app.live.stop()
        Sound.prefs(this).unregisterOnSharedPreferenceChangeListener(soundPrefs)
        (getSystemService(AUDIO_SERVICE) as android.media.AudioManager).unregisterAudioDeviceCallback(outputs)
        sound?.release(); sound = null
        scope.cancel()
        session?.run { player.release(); release() }
        session = null
        super.onDestroy()
    }

    private val callback = object : MediaLibrarySession.Callback {
        override fun onConnect(session: MediaSession, controller: MediaSession.ControllerInfo): MediaSession.ConnectionResult {
            // Only our own UI and trusted system components (lock screen, Bluetooth, Android Auto)
            // may control playback; other apps on the device are refused.
            if (controller.packageName != packageName && !controller.isTrusted && controller.packageName !in CAR_APPS) {
                return MediaSession.ConnectionResult.reject()
            }
            return super.onConnect(session, controller)
        }

        // Controllers can't send URIs; resolve each item (mediaId = track id) to its stream URL here.
        override fun onAddMediaItems(
            mediaSession: MediaSession, controller: MediaSession.ControllerInfo, mediaItems: MutableList<MediaItem>,
        ): ListenableFuture<MutableList<MediaItem>> {
            val resolved = mediaItems.map { resolve(it) }.filter { it.localConfiguration != null }.toMutableList()
            return Futures.immediateFuture(resolved)
        }

        // A single song picked in the car / system UI: play its whole album or playlist from there.
        override fun onSetMediaItems(
            mediaSession: MediaSession, controller: MediaSession.ControllerInfo, mediaItems: MutableList<MediaItem>,
            startIndex: Int, startPositionMs: Long,
        ): ListenableFuture<MediaSession.MediaItemsWithStartPosition> {
            val expanded = if (mediaItems.size == 1 && controller.packageName != packageName) browser.expand(mediaItems[0]) else null
            val (items, index) = expanded ?: (mediaItems.toList() to startIndex)
            val resolved = items.map { resolve(it) }.filter { it.localConfiguration != null }
            return Futures.immediateFuture(MediaSession.MediaItemsWithStartPosition(resolved, index.coerceIn(0, (resolved.size - 1).coerceAtLeast(0)), startPositionMs))
        }

        // Play pressed on the widget / headset while the player wasn't running: continue the last queue.
        override fun onPlaybackResumption(mediaSession: MediaSession, controller: MediaSession.ControllerInfo):
                ListenableFuture<MediaSession.MediaItemsWithStartPosition> {
            val f = SettableFuture.create<MediaSession.MediaItemsWithStartPosition>()
            scope.launch {
                val q = runCatching { app.api()?.queue() }.getOrNull()
                val items = q?.tracks?.map { resolve(it.toMediaItem()) }?.filter { it.localConfiguration != null }.orEmpty()
                    .ifEmpty { app.downloads.tracks().map { resolve(it.toMediaItem()) }.filter { it.localConfiguration != null } }
                val idx = (q?.position?.queueIndex ?: q?.current ?: 0).coerceIn(0, (items.size - 1).coerceAtLeast(0))
                val pos = ((q?.position?.position ?: 0.0) * 1000).toLong()
                f.set(MediaSession.MediaItemsWithStartPosition(items, idx, if (items.isEmpty()) 0 else pos))
            }
            return f
        }

        override fun onGetLibraryRoot(session: MediaLibrarySession, browser: MediaSession.ControllerInfo, params: LibraryParams?) =
            Futures.immediateFuture(LibraryResult.ofItem(this@PlaybackService.browser.root(), params))

        override fun onGetChildren(session: MediaLibrarySession, controller: MediaSession.ControllerInfo, parentId: String,
                                   page: Int, pageSize: Int, params: LibraryParams?) = future {
            val all = browser.children(parentId)
            val from = (page.toLong() * pageSize).coerceAtMost(all.size.toLong()).toInt()
            LibraryResult.ofItemList(ImmutableList.copyOf(all.subList(from, (from + pageSize).coerceAtMost(all.size))), params)
        }

        override fun onGetItem(session: MediaLibrarySession, controller: MediaSession.ControllerInfo, mediaId: String) =
            Futures.immediateFuture(LibraryResult.ofItem(MediaItem.Builder().setMediaId(mediaId).build(), null))

        private var lastResults: List<MediaItem> = emptyList()
        override fun onSearch(session: MediaLibrarySession, controller: MediaSession.ControllerInfo, query: String, params: LibraryParams?) = future {
            lastResults = browser.search(query)
            session.notifySearchResultChanged(controller, query, lastResults.size, params)
            LibraryResult.ofVoid()
        }

        override fun onGetSearchResult(session: MediaLibrarySession, controller: MediaSession.ControllerInfo, query: String,
                                       page: Int, pageSize: Int, params: LibraryParams?) = future {
            if (lastResults.isEmpty()) lastResults = browser.search(query)
            val from = (page.toLong() * pageSize).coerceAtMost(lastResults.size.toLong()).toInt()
            LibraryResult.ofItemList(ImmutableList.copyOf(lastResults.subList(from, (from + pageSize).coerceAtMost(lastResults.size))), params)
        }
    }

    companion object {
        /** Android Auto (phone projection). Android Automotive's media center is a system app and is "trusted". */
        private val CAR_APPS = setOf("com.google.android.projection.gearhead")
    }

    private val listener = object : Player.Listener {
        override fun onAudioSessionIdChanged(audioSessionId: Int) { sound?.apply() }

        override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) {
            session?.player?.let { saveResume(it, previous = true) }
            playedMs = 0; reported = false; startedAt = System.currentTimeMillis() / 1000.0
            resumeChecked = null
        }

        override fun onPlayWhenReadyChanged(playWhenReady: Boolean, reason: Int) {
            if (!playWhenReady && reason == Player.PLAY_WHEN_READY_CHANGE_REASON_END_OF_MEDIA_ITEM) SleepTimer.onPausedAtEnd()
        }

        override fun onPlaybackStateChanged(state: Int) {
            val p = session?.player ?: return
            if (state == Player.STATE_READY) restoreResume(p)
        }

        // Volume leveling: re-evaluate when the file's tags become known.
        override fun onTracksChanged(tracks: androidx.media3.common.Tracks) {
            session?.player?.volume = ReplayGain.factor(tracks, ReplayGain.mode(this@PlaybackService))
        }

        override fun onEvents(player: Player, events: Player.Events) {
            if (events.containsAny(Player.EVENT_IS_PLAYING_CHANGED, Player.EVENT_MEDIA_ITEM_TRANSITION,
                    Player.EVENT_POSITION_DISCONTINUITY, Player.EVENT_VOLUME_CHANGED)) reportLive(player, force = true)
            if (events.containsAny(Player.EVENT_IS_PLAYING_CHANGED, Player.EVENT_MEDIA_METADATA_CHANGED,
                    Player.EVENT_MEDIA_ITEM_TRANSITION)) updateWidget(player)
        }

        override fun onIsPlayingChanged(isPlaying: Boolean) {
            val p = session?.player ?: return
            if (isPlaying) startTicker(p) else { ticker?.cancel(); savePosition(p, force = true); saveResume(p) }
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
                lastPos = p.currentPosition
                maybeReport(p)
                savePosition(p, force = false)
                if (System.currentTimeMillis() - lastResume > 15_000) saveResume(p)
                reportLive(p, force = false)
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
        val at = System.currentTimeMillis() / 1000.0
        scope.launch(Dispatchers.IO) {
            // Offline (e.g. a downloaded song away from home): keep the play and send it later.
            try { api.recordPlay(id, at) } catch (e: app.notracktunes.data.ApiException) { if (e.code == 0) app.outbox.addPlay(id, at) }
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

    // ---- remembered position for long files (audiobooks, mixes) and podcast episodes ----
    private val resumePrefs by lazy { getSharedPreferences("resume", MODE_PRIVATE) }
    private var lastResume = 0L
    private var resumeChecked: String? = null
    private var lastItem: Pair<String, Long>? = null   // mediaId, duration: for saving when switching songs

    private fun isLong(p: Player) = p.duration != C.TIME_UNSET && p.duration >= LONG_MS

    private fun saveResume(p: Player, previous: Boolean = false) {
        lastResume = System.currentTimeMillis()
        val (id, dur, pos) = if (previous) {
            val li = lastItem ?: return
            Triple(li.first, li.second, lastPos)
        } else {
            val id = p.currentMediaItem?.mediaId ?: return
            if (!isLong(p) && !id.startsWith("ep:")) return
            Triple(id, p.duration, p.currentPosition)
        }
        if (dur < LONG_MS && !id.startsWith("ep:")) return
        val done = pos < 15_000 || pos > dur - 20_000
        resumePrefs.edit().apply { if (done) remove(id) else putLong(id, pos) }.apply()
        val api = app.api() ?: return
        val sec = pos / 1000.0
        scope.launch(Dispatchers.IO) {
            runCatching {
                if (id.startsWith("ep:")) api.saveEpisodePosition(id.removePrefix("ep:").toInt(), if (pos > dur - 20_000) dur / 1000.0 else sec)
                else id.toIntOrNull()?.let { api.saveResume(it, sec) }
            }
        }
    }
    private var lastPos = 0L

    private fun restoreResume(p: Player) {
        val id = p.currentMediaItem?.mediaId ?: return
        lastItem = id to p.duration
        if (resumeChecked == id) return
        resumeChecked = id
        if (!isLong(p) || p.currentPosition > 5_000) return
        val saved = resumePrefs.getLong(id, 0L)
        if (saved > 0) { p.seekTo(saved); return }
        val n = id.toIntOrNull() ?: return
        val api = app.api() ?: return
        scope.launch {
            val r = runCatching { api.resume(n) }.getOrNull() ?: return@launch
            if (r.position > 0 && p.currentMediaItem?.mediaId == id && p.currentPosition < 5_000) p.seekTo((r.position * 1000).toLong())
        }
    }

    // ---- home-screen widget ----
    private var widgetJob: com.google.common.util.concurrent.ListenableFuture<android.graphics.Bitmap>? = null
    private fun updateWidget(p: Player) {
        lastPos = p.currentPosition
        p.currentMediaItem?.mediaId?.let { lastItem = it to p.duration }
        val md = p.mediaMetadata
        val base = NowPlayingWidget.Info(md.title?.toString(), md.artist?.toString(), p.isPlaying, null)
        NowPlayingWidget.update(this, base)
        val loader = session?.bitmapLoader ?: return
        widgetJob?.cancel(false)
        val f = loader.loadBitmapFromMetadata(md) ?: return
        widgetJob = f
        f.addListener({
            val bmp = runCatching { f.get() }.getOrNull() ?: return@addListener
            NowPlayingWidget.update(this, base.copy(playing = p.isPlaying, cover = NowPlayingWidget.small(bmp)))
        }, androidx.core.content.ContextCompat.getMainExecutor(this))
    }
}

private const val LONG_MS = 20 * 60 * 1000L
