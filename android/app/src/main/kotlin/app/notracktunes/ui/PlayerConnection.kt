package app.notracktunes.ui

import android.content.ComponentName
import android.content.Context
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.Player
import androidx.media3.session.MediaController
import androidx.media3.session.SessionToken
import app.notracktunes.data.Track
import app.notracktunes.data.mediaId
import app.notracktunes.playback.PlaybackService
import com.google.common.util.concurrent.MoreExecutors

/** Compose-observable view of the playback service, via a Media3 MediaController. */
class PlayerConnection(context: Context) {
    var controller: MediaController? by mutableStateOf(null)
        private set
    var title by mutableStateOf<String?>(null); private set
    var artist by mutableStateOf<String?>(null); private set
    var album by mutableStateOf<String?>(null); private set
    var artworkUri by mutableStateOf<String?>(null); private set
    var artworkData by mutableStateOf<ByteArray?>(null); private set
    var isPlaying by mutableStateOf(false); private set
    var currentId by mutableStateOf<String?>(null); private set  // mediaId
    var index by mutableIntStateOf(0); private set
    var count by mutableIntStateOf(0); private set
    var position by mutableLongStateOf(0L); private set
    var duration by mutableLongStateOf(0L); private set
    var error by mutableStateOf<String?>(null); private set
    private var errorId: String? = null   // song the error belongs to: playing another clears it
    private val errorTimer = android.os.Handler(android.os.Looper.getMainLooper())
    fun dismissError() { error = null; errorId = null; errorTimer.removeCallbacksAndMessages(null) }
    var shuffle by mutableStateOf(false); private set
    var repeat by mutableIntStateOf(Player.REPEAT_MODE_OFF); private set

    private val listener = object : Player.Listener {
        override fun onEvents(player: Player, events: Player.Events) = refresh(player)
        override fun onPlayerError(e: androidx.media3.common.PlaybackException) {
            error = if (e.errorCode == androidx.media3.common.PlaybackException.ERROR_CODE_IO_BAD_HTTP_STATUS)
                "The server refused the stream (token or file problem)" else "Playback error: ${e.errorCodeName}"
            errorId = controller?.currentMediaItem?.mediaId
            errorTimer.removeCallbacksAndMessages(null)
            errorTimer.postDelayed({ dismissError() }, 8000)
        }
    }

    init {
        val token = SessionToken(context, ComponentName(context, PlaybackService::class.java))
        val future = MediaController.Builder(context, token).buildAsync()
        future.addListener({
            controller = runCatching { future.get() }.getOrNull()?.also { it.addListener(listener); refresh(it) }
        }, MoreExecutors.directExecutor())
    }

    fun refresh(player: Player? = controller) {
        val p = player ?: return
        val md = p.mediaMetadata
        title = md.title?.toString(); artist = md.artist?.toString(); album = md.albumTitle?.toString()
        artworkUri = md.artworkUri?.toString()
        if (artworkData !== md.artworkData) artworkData = md.artworkData
        isPlaying = p.isPlaying
        currentId = p.currentMediaItem?.mediaId
        index = p.currentMediaItemIndex; count = p.mediaItemCount
        position = p.currentPosition.coerceAtLeast(0)
        duration = p.duration.takeIf { it > 0 } ?: 0
        if (error != null && (p.isPlaying || currentId != errorId)) dismissError()
        shuffle = p.shuffleModeEnabled; repeat = p.repeatMode
    }

    fun toggleShuffle() { controller?.let { it.shuffleModeEnabled = !it.shuffleModeEnabled; refresh(it) } }
    /** Off → whole queue → this song → off. */
    fun cycleRepeat() {
        controller?.let {
            it.repeatMode = when (it.repeatMode) { Player.REPEAT_MODE_OFF -> Player.REPEAT_MODE_ALL; Player.REPEAT_MODE_ALL -> Player.REPEAT_MODE_ONE; else -> Player.REPEAT_MODE_OFF }
            refresh(it)
        }
    }

    fun play(tracks: List<Track>, startIndex: Int, startMs: Long = 0, autoplay: Boolean = true) {
        val c = controller ?: return
        c.setMediaItems(tracks.map { it.toMediaItem() }, startIndex, startMs)
        c.prepare()
        if (autoplay) c.play()
    }

    fun release() { controller?.release(); controller = null }
}

fun Track.toMediaItem(): MediaItem = MediaItem.Builder()
    .setMediaId(mediaId)
    .setMediaMetadata(
        MediaMetadata.Builder()
            .setTitle(title)
            .setArtist(artist)
            .setAlbumTitle(album)
            .setAlbumArtist(albumartist)
            .setTrackNumber(trackNo)
            .setIsPlayable(true)
            .setIsBrowsable(false)
            .build()
    )
    .apply {
        if ((startTime ?: 0.0) > 0 || stopTime != null) setClippingConfiguration(
            MediaItem.ClippingConfiguration.Builder()
                .setStartPositionMs(((startTime ?: 0.0) * 1000).toLong())
                .apply { stopTime?.let { setEndPositionMs((it * 1000).toLong()) } }
                .build())
    }
    .build()
