package app.notracktunes.playback

import android.os.Handler
import android.os.Looper
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

/**
 * Sleep timer: stop after X minutes (the last 30 s fade out) or at the end of the current song.
 * Lives in the app process next to the player; the UI sets it through [start]/[cancel].
 */
object SleepTimer {
    data class State(val endsAt: Long? = null, val endOfSong: Boolean = false) {
        val active get() = endsAt != null || endOfSong
    }

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state
    private val main = Handler(Looper.getMainLooper())
    private var player: androidx.media3.exoplayer.ExoPlayer? = null
    private var baseVolume = 1f
    private var fading = false

    fun attach(p: androidx.media3.exoplayer.ExoPlayer) { player = p }
    fun detach() { cancel(); player = null }

    fun start(minutes: Int) {
        cancel()
        _state.value = State(endsAt = System.currentTimeMillis() + minutes * 60_000L)
        main.post(tick)
    }

    fun endOfSong() {
        cancel()
        _state.value = State(endOfSong = true)
        player?.pauseAtEndOfMediaItems = true
    }

    fun cancel() {
        main.removeCallbacks(tick)
        if (fading) player?.volume = baseVolume
        fading = false
        if (_state.value.endOfSong) player?.pauseAtEndOfMediaItems = false
        _state.value = State()
    }

    /** Called by the service when a song ended with "end of song" set (it paused by itself). */
    fun onPausedAtEnd() { if (_state.value.endOfSong) cancel() }

    private val tick = object : Runnable {
        override fun run() {
            val p = player ?: return
            val end = _state.value.endsAt ?: return
            val left = end - System.currentTimeMillis()
            if (left <= 0) {
                p.pause()
                cancel()
                return
            }
            if (left < 30_000) {
                if (!fading) { fading = true; baseVolume = p.volume }
                p.volume = baseVolume * (left / 30_000f)
                main.postDelayed(this, 250)
            } else main.postDelayed(this, 5_000)
        }
    }
}
