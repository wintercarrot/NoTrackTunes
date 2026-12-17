package app.notracktunes.ui

import android.app.Application
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import app.notracktunes.NttApp
import app.notracktunes.data.Album
import app.notracktunes.data.Api
import app.notracktunes.data.ApiException
import app.notracktunes.data.Playlist
import app.notracktunes.data.PlaylistDetail
import app.notracktunes.data.Queue
import app.notracktunes.data.Stats
import app.notracktunes.data.Track
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

class MainViewModel(application: Application) : AndroidViewModel(application) {
    private val app = application as NttApp
    private fun api(): Api? = app.api()

    var tracks by mutableStateOf<List<Track>>(emptyList()); private set
    var albums by mutableStateOf<List<Album>>(emptyList()); private set
    var playlists by mutableStateOf<List<Playlist>>(emptyList()); private set
    var detail by mutableStateOf<PlaylistDetail?>(null); private set
    var albumTracks by mutableStateOf<List<Track>>(emptyList()); private set
    var serverQueue by mutableStateOf<Queue?>(null); private set
    var stats by mutableStateOf<Stats?>(null); private set
    var query by mutableStateOf(""); private set
    var loading by mutableStateOf(false); private set
    var error by mutableStateOf<String?>(null)

    private var searchJob: Job? = null

    private fun launchSafe(block: suspend () -> Unit) = viewModelScope.launch {
        loading = true
        try { block(); error = null } catch (e: ApiException) { error = e.message } finally { loading = false }
    }

    fun refreshAll() = launchSafe {
        val a = api() ?: return@launchSafe
        stats = a.stats()
        tracks = a.tracks(query)
        albums = a.albums()
        playlists = a.playlists()
        serverQueue = a.queue()
    }

    fun search(q: String) {
        query = q
        searchJob?.cancel()
        searchJob = viewModelScope.launch {
            delay(250)
            try { tracks = api()?.tracks(q) ?: emptyList(); error = null } catch (e: ApiException) { error = e.message }
        }
    }

    fun openPlaylist(id: Int) = launchSafe { detail = api()?.playlist(id) }
    fun openAlbum(album: String) = launchSafe { albumTracks = api()?.tracks(album = album) ?: emptyList() }

    /** Play a list: update the shared server queue (so other devices see it) and play natively. */
    fun play(player: PlayerConnection, list: List<Track>, index: Int) {
        if (list.isEmpty()) return
        player.play(list, index)
        viewModelScope.launch {
            try { serverQueue = api()?.setQueue(list.map { it.id }, index) } catch (_: ApiException) {}
        }
    }

    fun shuffle(player: PlayerConnection, list: List<Track>) = play(player, list.shuffled(), 0)

    /** Handoff: load the server's queue at the saved position, paused, if nothing is loaded yet. */
    fun restoreQueue(player: PlayerConnection) = viewModelScope.launch {
        if ((player.controller?.mediaItemCount ?: 0) > 0) return@launch
        val q = try { api()?.queue() } catch (_: ApiException) { null } ?: return@launch
        serverQueue = q
        if (q.tracks.isEmpty()) return@launch
        val pos = q.position
        val idx = pos?.queueIndex?.takeIf { it in q.tracks.indices && q.tracks[it].id == pos.trackId } ?: q.current
        val ms = if (pos != null && idx == pos.queueIndex) (pos.position * 1000).toLong() else 0L
        player.play(q.tracks, idx.coerceIn(q.tracks.indices), ms, autoplay = false)
    }

    suspend fun connect(url: String, token: String): String? {
        val base = Api.parseBase(url) ?: return "That doesn't look like a server address"
        val probe = Api(base, okhttp3.OkHttpClient.Builder().followRedirects(false).addInterceptor { chain ->
            val r = chain.request()
            chain.proceed(if (token.isNotBlank()) r.newBuilder().header("Authorization", "Bearer $token").build() else r)
        }.build())
        return try {
            val status = probe.status()
            if (status.authRequired && token.isBlank()) return "This server needs an access token"
            probe.stats() // checks the token
            app.settingsRepo.save(base.toString(), token.ifBlank { null })
            null
        } catch (e: ApiException) {
            e.message
        }
    }

    fun disconnect() = viewModelScope.launch { app.settingsRepo.clear() }
}
