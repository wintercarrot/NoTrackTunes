package app.notracktunes.ui

import app.notracktunes.data.Pairing
import app.notracktunes.data.LocalSearch
import app.notracktunes.data.LocalRadio
import app.notracktunes.data.Pinning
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
import app.notracktunes.data.LocalLibrary
import app.notracktunes.data.NetPolicy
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
    /** For the tool screens; throws ApiException with a readable message. */
    suspend fun raw(method: String, path: String, body: kotlinx.serialization.json.JsonElement? = null,
                    query: Map<String, String> = emptyMap()): kotlinx.serialization.json.JsonElement =
        (api() ?: throw ApiException("Not connected to a server")).raw(method, path, body, query)
    var serverFeatures by mutableStateOf<Map<String, Boolean>>(emptyMap()); private set
    /** Open tool screen (downloads, tags, duplicates, import, smart editor), shown above the tabs. */
    var tool by mutableStateOf<Tool?>(null)

    /** Offline mode: the phone's own music, no server at all. */
    /** Chosen "Use without a server". */
    val noServer: Boolean get() = app.settings.value?.let { it.localOnly && !it.hasServer } == true
    /** Playing from the phone's own music: no server, or the server can't be reached right now. */
    val localOnly: Boolean get() = noServer || serverOnline == false
    private var localTracks: List<Track> = emptyList()

    var tracks by mutableStateOf<List<Track>>(emptyList()); private set
    var albums by mutableStateOf<List<Album>>(emptyList()); private set
    var playlists by mutableStateOf<List<Playlist>>(emptyList()); private set
    var detail by mutableStateOf<PlaylistDetail?>(null); private set
    var smartLists by mutableStateOf<List<app.notracktunes.data.SmartPlaylist>>(emptyList()); private set
    var smartDetail by mutableStateOf<app.notracktunes.data.SmartDetail?>(null); private set
    suspend fun lyrics(trackId: Int, online: Boolean = false) = app.lyrics.get(api(), trackId, online)
    /** Server has "Lyrics from LRCLIB" turned on. */
    var lyricsOnline by mutableStateOf(false); private set
    fun openSmart(id: Int) = launchSafe { smartDetail = api()?.smart(id) }
    fun reloadLists() = launchSafe {
        val a = api() ?: return@launchSafe
        playlists = a.playlists(); smartLists = try { a.smartPlaylists() } catch (_: ApiException) { emptyList() }
    }
    var albumTracks by mutableStateOf<List<Track>>(emptyList()); private set
    var artists by mutableStateOf<List<String>>(emptyList()); private set
    var genres by mutableStateOf<List<String>>(emptyList()); private set
    /** Tracks of the artist/genre being browsed. */
    var browseTracks by mutableStateOf<List<Track>>(emptyList()); private set
    var message by mutableStateOf<String?>(null)
    var serverQueue by mutableStateOf<Queue?>(null); private set
    var stats by mutableStateOf<Stats?>(null); private set
    var query by mutableStateOf(""); private set
    var loading by mutableStateOf(false); private set
    var error by mutableStateOf<String?>(null)
    /** null = unknown yet. When false, the lists show the last loaded data plus downloaded tracks. */
    var serverOnline by mutableStateOf<Boolean?>(null); private set
    /** The server answered but refused our token (device removed / token changed). */
    var accessRevoked by mutableStateOf(false); private set
    /** Device whose playback the phone is showing/controlling (null = this phone). */
    var target by mutableStateOf<String?>(null)

    val downloads get() = app.downloads

    fun coverUrl(trackId: Int?): String? = trackId?.takeIf { !localOnly }?.let { api()?.coverUrl(it) }
    fun albumCoverUrl(album: String, artist: String?): String? = if (localOnly) null else api()?.albumCoverUrl(album, artist)

    private var searchJob: Job? = null

    private fun launchSafe(block: suspend () -> Unit) = viewModelScope.launch {
        loading = true
        try { block(); error = null } catch (e: ApiException) { error = e.message } finally { loading = false }
    }

    private suspend fun loadPhoneLibrary() {
            localTracks = LocalLibrary.load(app)
            tracks = LocalLibrary.search(localTracks, query)
            albums = LocalLibrary.albums(localTracks)
            playlists = emptyList()
            artists = localTracks.mapNotNull { it.artist }.distinct().sortedBy { it.lowercase() }
            genres = emptyList()
            stats = Stats(localTracks.size, localTracks.mapNotNull { it.artist }.distinct().size, albums.size)
    }

    fun refreshAll() = launchSafe {
        if (noServer) { loadPhoneLibrary(); return@launchSafe }
        val a = api() ?: return@launchSafe
        try {
            // Quick check first: an unreachable server (away from home) shouldn't make the phone wait for the long
            // connect timeout before it shows its own music.
            if (!a.reachable()) throw ApiException("Couldn't reach the server")
            stats = a.stats()
        } catch (e: ApiException) {
            // Server unreachable (or our access was removed): play the phone's own music, downloaded songs included
            // (they're ordinary files in Music/NoTrackTunes). ping() switches back when the server returns.
            serverOnline = false
            accessRevoked = e.code == 401
            loadPhoneLibrary()
            return@launchSafe
        }
        serverOnline = true
        accessRevoked = false
        if (app.outbox.pending > 0) app.outbox.schedule()
        tracks = if (query.isBlank()) a.allTracks() else a.tracks(query)
        albums = a.albums()
        playlists = a.playlists()
        smartLists = try { a.smartPlaylists() } catch (_: ApiException) { emptyList() }  // older servers
        artists = a.artists()
        genres = a.genres()
        serverQueue = a.queue()
        serverFeatures = try { a.features() } catch (_: ApiException) { emptyMap() }
        lyricsOnline = serverFeatures["lyrics_online"] == true
    }

    // ---- one search for everything (shown above every tab) ----
    var searchText by mutableStateOf(""); private set
    var searchResult by mutableStateOf<app.notracktunes.data.SearchResult?>(null); private set
    private var globalJob: kotlinx.coroutines.Job? = null
    fun globalSearch(q: String) {
        searchText = q
        globalJob?.cancel()
        if (q.isBlank()) { searchResult = null; return }
        globalJob = viewModelScope.launch {
            delay(180)
            val offline = localOnly || serverOnline == false
            searchResult = if (offline) {
                val pool = if (localOnly) localTracks else (tracks + app.downloads.tracks()).distinctBy { it.id }
                kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) {
                    LocalSearch.search(pool, q, playlists)
                }
            } else try { api()?.search(q) } catch (e: ApiException) {
                kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) {
                    LocalSearch.search(tracks, q, playlists)
                }
            }
        }
    }

    fun search(q: String) {
        query = q
        searchJob?.cancel()
        searchJob = viewModelScope.launch {
            delay(250)
            if (localOnly) { tracks = LocalLibrary.search(localTracks, q); return@launch }
            try { tracks = api()?.tracks(q) ?: emptyList(); error = null } catch (e: ApiException) { error = e.message }
        }
    }

    /** Cheap reachability check; reloads the library when the server comes back. */
    fun ping() = viewModelScope.launch {
        if (noServer) return@launch
        val a = api() ?: return@launch
        val ok = a.reachable() && try { a.status(); true } catch (_: ApiException) { false }
        val wasOffline = serverOnline == false
        if (ok && wasOffline) { serverOnline = true; refreshAll() }
        else if (!ok && !wasOffline) refreshAll()   // just went away: switch to the phone's music
    }

    fun download(list: List<Track>) = viewModelScope.launch(kotlinx.coroutines.Dispatchers.IO) { app.downloads.download(list) }
    fun removeDownloads() = viewModelScope.launch(kotlinx.coroutines.Dispatchers.IO) { app.downloads.removeAll() }
    fun downloadAll() = viewModelScope.launch {
        val a = api() ?: return@launch
        try { app.downloads.download(a.allTracks()) } catch (e: ApiException) { error = e.message }
    }

    fun openArtist(name: String) = launchSafe {
        browseTracks = if (localOnly) localTracks.filter { it.artist == name } else api()?.tracks(artist = name) ?: emptyList()
    }
    // ---- folders (phone + server) ----
    var phoneFolders by mutableStateOf<List<app.notracktunes.data.Folder>>(emptyList()); private set
    var serverFolders by mutableStateOf<List<app.notracktunes.data.Folder>>(emptyList()); private set
    private var phoneTracks: List<Track> = emptyList()
    fun loadFolders() = launchSafe {
        phoneTracks = LocalLibrary.load(app)
        phoneFolders = LocalLibrary.folders(phoneTracks)
        serverFolders = if (localOnly || serverOnline == false) emptyList() else try { api()?.folders() ?: emptyList() } catch (_: ApiException) { emptyList() }
    }
    fun openFolder(f: app.notracktunes.data.Folder, onPhone: Boolean) = launchSafe {
        browseTracks = if (onPhone) phoneTracks.filter { it.folder == f.path }.sortedWith(compareBy({ it.trackNo ?: 0 }, { it.title?.lowercase() }))
                       else api()?.folderTracks(f.path) ?: emptyList()
    }
    fun hideFolder(path: String) {
        LocalLibrary.setExcluded(app, LocalLibrary.excluded(app) + path); refreshAll(); loadFolders()
    }
    fun unhideFolder(path: String) {
        LocalLibrary.setExcluded(app, LocalLibrary.excluded(app) - path); refreshAll(); loadFolders()
    }
    fun rescanPhone() = launchSafe { LocalLibrary.rescan(app, phoneFolders.map { it.path }); refreshAll(); loadFolders() }

    /** Music on the phone changed (copied over USB, downloaded, deleted): reload after things settle. */
    private var phoneChangeJob: Job? = null
    fun phoneMusicChanged() {
        phoneChangeJob?.cancel()
        phoneChangeJob = viewModelScope.launch {
            delay(3000)
            if (localOnly) refreshAll().join()
            if (phoneFolders.isNotEmpty()) loadFolders()
            if (searchText.isNotBlank()) globalSearch(searchText)   // search results showed the old files
        }
    }

    // ---- ratings & favourites ----
    var favourites by mutableStateOf<List<Track>>(emptyList()); private set
    var continueList by mutableStateOf<List<Track>>(emptyList()); private set
    fun loadFavourites() = launchSafe { favourites = api()?.favourites() ?: emptyList() }
    fun loadContinue() = launchSafe { continueList = api()?.continueListening() ?: emptyList() }
    fun rate(t: Track, rating: Int? = null, loved: Boolean? = null) = launchSafe {
        val a = api() ?: return@launchSafe
        a.rate(t.id, rating, loved)
        fun up(l: List<Track>) = l.map { if (it.id == t.id) it.copy(rating = rating ?: it.rating, loved = loved?.let { b -> if (b) 1 else 0 } ?: it.loved) else it }
        tracks = up(tracks); browseTracks = up(browseTracks); albumTracks = up(albumTracks)
        favourites = if (loved == true && favourites.none { it.id == t.id }) listOf(up(listOf(t))[0]) + favourites else up(favourites).filter { it.loved == 1 }
        detail = detail?.let { d -> d.copy(tracks = up(d.tracks)) }
        message = when { loved == true -> "❤ Added to favourites"; loved == false -> "Removed from favourites"; rating == 0 -> "Rating cleared"; else -> "Rated ${"★".repeat(rating ?: 0)}" }
    }
    /** Best known copy of a track (with its rating), e.g. for the now-playing song. */
    fun known(id: Int?): Track? = id?.let { i -> (favourites + tracks + browseTracks + albumTracks).firstOrNull { it.id == i } }

    // ---- offline radio: "more like this" from your own library ----
    var radioOn by mutableStateOf(false); private set
    private val radioSeen = mutableSetOf<Int>()
    fun startRadio(player: PlayerConnection, seed: Track? = null, artist: String? = null, genre: String? = null) = launchSafe {
        val list = if (localOnly) {
            val s = seed ?: localTracks.filter { (artist != null && it.artist == artist) || (genre != null && it.genre == genre) }.randomOrNull()
            s?.let { LocalRadio.mix(localTracks, it) }
        } else api()?.radio(seed?.id, artist, genre)?.tracks
        if (list.isNullOrEmpty()) { message = "Nothing similar found in your library"; return@launchSafe }
        play(player, list, 0)
        radioOn = true
        radioSeen.clear(); radioSeen += list.map { it.id }
        message = "📻 Radio: ${seed?.title ?: artist ?: genre ?: ""} — more songs are added as it plays"
    }
    /** Called while playing: near the end of a radio queue, add more similar songs. */
    fun extendRadio(player: PlayerConnection) {
        val c = player.controller ?: return
        if (!radioOn || c.mediaItemCount == 0 || c.mediaItemCount - c.currentMediaItemIndex > 3) return
        val last = c.getMediaItemAt(c.mediaItemCount - 1).mediaId
        radioOn = false  // one request at a time
        launchSafe {
            val more = if (localOnly) {
                val seed = localTracks.firstOrNull { "local:${it.id}" == last }
                seed?.let { LocalRadio.mix(localTracks, it, 25, radioSeen).drop(1) }
            } else last.toIntOrNull()?.let { api()?.radio(it, exclude = radioSeen.toList(), limit = 25)?.tracks?.filter { t -> t.id.toString() != last } }
            if (!more.isNullOrEmpty()) {
                radioSeen += more.map { it.id }
                player.controller?.addMediaItems(more.map { it.toMediaItem() }); pushQueue(player)
            }
            radioOn = true
        }
    }

    // ---- podcasts (episodes stream from the server; position is remembered there) ----
    fun playEpisode(player: PlayerConnection, id: Int, title: String?, podcast: String?, duration: Double?, position: Double) {
        radioOn = false; target = null
        player.play(listOf(Track(id = -id, title = title, artist = podcast, album = "Podcast", duration = duration)), 0,
            if (duration != null && position > duration - 20) 0 else (position * 1000).toLong())
    }

    fun openGenre(name: String) = launchSafe {
        browseTracks = if (localOnly) localTracks.filter { it.genre == name } else api()?.tracks(genre = name) ?: emptyList()
    }

    // ---- playlist editing ----
    private fun edit(done: String? = null, block: suspend (Api) -> Unit) = launchSafe {
        val a = api() ?: return@launchSafe
        block(a)
        playlists = a.playlists()
        done?.let { message = it }
    }
    fun createPlaylist(name: String, add: List<Track> = emptyList()) = edit("Created “$name”") { a ->
        val p = a.createPlaylist(name)
        if (add.isNotEmpty()) a.addToPlaylist(p.id, add.map { it.id })
    }
    fun renamePlaylist(id: Int, name: String) = edit { a -> detail = a.renamePlaylist(id, name) }
    fun deletePlaylist(id: Int) = edit("Playlist deleted") { a -> a.deletePlaylist(id); if (detail?.id == id) detail = null }
    fun addToPlaylist(id: Int, add: List<Track>) = launchSafe {
        val name = playlists.firstOrNull { it.id == id }?.name ?: "playlist"
        val a = api() ?: return@launchSafe
        val ids = add.filter { it.localUri == null }.map { it.id }
        try {
            val d = a.addToPlaylist(id, ids)
            if (detail?.id == id) detail = d
            playlists = a.playlists()
            message = "Added to “$name”"
        } catch (e: ApiException) {
            if (e.code != 0) throw e
            app.outbox.addAppend(id, ids)
            detail?.takeIf { it.id == id }?.let { d -> detail = d.copy(tracks = d.tracks + add.filter { it.localUri == null }) }
            message = "Added on this phone; syncs when the server is back"
        }
    }
    fun savePlaylist(id: Int, tracks: List<Track>) = launchSafe {
        val a = api() ?: return@launchSafe
        val base = detail?.takeIf { it.id == id }?.tracks?.map { it.id }
        try {
            detail = a.setPlaylistTracks(id, tracks.map { it.id })
            playlists = a.playlists()
        } catch (e: ApiException) {
            if (e.code != 0 || base == null) throw e
            app.outbox.addEdit(id, base, tracks.map { it.id })   // merged on the server later
            detail = detail?.copy(tracks = tracks)
            message = "Saved on this phone; syncs when the server is back"
        }
    }

    // ---- two-way sync: uploads of songs that only exist on the phone ----
    val outbox get() = app.outbox.state
    fun uploadPhoneMusic() = launchSafe {
        val phone = LocalLibrary.load(app)
        if (phone.isEmpty()) { message = "No music found on this phone"; return@launchSafe }
        app.outbox.upload(phone.mapNotNull { it.localUri?.let { u -> android.net.Uri.parse(u).lastPathSegment?.toLongOrNull() } })
        message = "Uploading ${phone.size} songs (songs already on the server are skipped)"
    }
    fun cancelUploads() = app.outbox.cancelUploads()

    // ---- queue editing (kept in sync with the server so other devices and "transfer" agree) ----
    fun playNext(player: PlayerConnection, t: Track) {
        val c = player.controller ?: return
        if (c.mediaItemCount == 0) return play(player, listOf(t), 0)
        c.addMediaItem(c.currentMediaItemIndex + 1, t.toMediaItem()); pushQueue(player); message = "Plays next"
    }
    fun addToQueue(player: PlayerConnection, tracks: List<Track>) {
        val c = player.controller ?: return
        if (c.mediaItemCount == 0) return play(player, tracks, 0)
        c.addMediaItems(tracks.map { it.toMediaItem() }); pushQueue(player); message = "Added to queue"
    }
    fun moveInQueue(player: PlayerConnection, from: Int, to: Int) {
        val c = player.controller ?: return
        if (to !in 0 until c.mediaItemCount) return
        c.moveMediaItem(from, to); pushQueue(player)
    }
    fun removeFromQueue(player: PlayerConnection, index: Int) { player.controller?.removeMediaItem(index); pushQueue(player) }
    fun clearQueue(player: PlayerConnection) { player.controller?.clearMediaItems(); pushQueue(player) }

    /** The phone plays its own second stream: keep its queue to itself, or the other device's next/prev would jump into it. */
    var ownStream = false

    fun pushQueue(player: PlayerConnection) {
        if (localOnly || ownStream) return
        val c = player.controller ?: return
        val ids = (0 until c.mediaItemCount).mapNotNull { c.getMediaItemAt(it).mediaId.toIntOrNull() }
        if (ids.size != c.mediaItemCount) return  // mixed with phone files: keep the server queue as is
        val cur = c.currentMediaItemIndex.coerceAtLeast(0)
        viewModelScope.launch { try { serverQueue = api()?.setQueue(ids, cur) } catch (_: ApiException) {} }
    }

    fun openPlaylist(id: Int) = launchSafe { detail = api()?.playlist(id) }
    fun openAlbum(album: String) = launchSafe {
        albumTracks = if (localOnly) localTracks.filter { it.album == album }.sortedBy { it.trackNo ?: 0 }
                      else api()?.tracks(album = album) ?: emptyList()
    }

    /** Play a list: update the shared server queue (so other devices see it) and play natively. */
    /** Play a list: here, or on the device picked in Devices (Spotify-style "play on …"). */
    /** A song was tapped while another device is playing and none is picked: ask where (see PlayWhereDialog). */
    class PendingPlay(val list: List<Track>, val index: Int, val deviceId: String, val deviceName: String)
    var pendingPlay by mutableStateOf<PendingPlay?>(null)
    private val prefs get() = app.getSharedPreferences("playback", android.content.Context.MODE_PRIVATE)
    /** "ask" (default), "there" (play on the device that's playing), "here" (start a second stream on the phone). */
    var tapWhere: String
        get() = prefs.getString("tap_where", "ask") ?: "ask"
        set(v) { prefs.edit().putString("tap_where", v).apply() }

    /** Another device that is playing while the phone isn't (what the mini player shows without a picked target). */
    private fun watching(player: PlayerConnection): app.notracktunes.data.LivePlayer? {
        if (target != null || player.isPlaying || localOnly) return null
        val me = app.live.me.value
        // Only devices that reported recently: a closed laptop or a frozen tab keeps saying "playing" forever,
        // and asking about it on every tap made playback on the phone feel broken.
        val fresh = System.currentTimeMillis() / 1000.0 - 45
        return app.live.players.value.firstOrNull { it.id != me && !it.state.paused && it.state.title != null && it.state.updated > fresh }
    }

    fun play(player: PlayerConnection, list: List<Track>, index: Int, where: String? = null) {
        if (list.isEmpty()) return
        val w = watching(player)
        var second = false
        if (w != null && list.all { it.localUri == null }) {
            when (where ?: tapWhere) {
                "there" -> target = w.id
                "here" -> second = true
                else -> { pendingPlay = PendingPlay(list, index, w.id, w.name); return }
            }
        }
        radioOn = false
        // A Sonos speaker the phone controls itself: phone files and downloads play there, no server involved.
        target?.takeIf { it.startsWith("direct:") && app.live.players.value.any { p -> p.id == it } }?.let { d ->
            app.sonos.play(d, list, index)
            if (player.isPlaying) player.controller?.pause()
            return
        }
        val remote = target?.takeIf { t -> !t.startsWith("direct:") && !localOnly && app.live.players.value.any { it.id == t } }
        if (remote != null && list.any { it.localUri != null }) {
            android.widget.Toast.makeText(app, tr("This song is only on the phone, so it plays here."), android.widget.Toast.LENGTH_LONG).show()
        }
        if (remote != null && list.all { it.localUri == null }) {
            viewModelScope.launch {
                try {
                    serverQueue = api()?.setQueue(list.map { it.id }, index)
                    app.live.command(remote, "load", position = 0.0, queueIndex = index)
                    if (player.isPlaying) player.controller?.pause()  // one device at a time
                } catch (e: ApiException) { error = e.message }
            }
            return
        }
        player.play(list, index)
        target = null  // playing here now
        // Keep a running second stream separate until the phone plays alone again.
        ownStream = second || (ownStream && app.live.players.value.any { it.id != app.live.me.value && !it.state.paused })
        if (localOnly || ownStream) return
        viewModelScope.launch {
            try { serverQueue = api()?.setQueue(list.map { it.id }, index) } catch (_: ApiException) {}
        }
    }

    /** Play the server's shared queue (set by the web page in the More tab) natively. */
    fun playServerQueue(player: PlayerConnection, index: Int, positionSec: Long) = viewModelScope.launch {
        val q = try { api()?.queue() } catch (e: ApiException) { error = e.message; null } ?: return@launch
        if (q.tracks.isEmpty()) return@launch
        serverQueue = q
        target = null
        player.play(q.tracks, index.coerceIn(q.tracks.indices), positionSec * 1000)
    }

    fun shuffle(player: PlayerConnection, list: List<Track>) = play(player, list.shuffled(), 0)

    /** Handoff: load the server's queue at the saved position, paused, if nothing is loaded yet. */
    fun restoreQueue(player: PlayerConnection) = viewModelScope.launch {
        if (localOnly || (player.controller?.mediaItemCount ?: 0) > 0) return@launch
        val q = try { api()?.queue() } catch (_: ApiException) { null } ?: return@launch
        serverQueue = q
        if (q.tracks.isEmpty()) return@launch
        val pos = q.position
        val idx = pos?.queueIndex?.takeIf { it in q.tracks.indices && q.tracks[it].id == pos.trackId } ?: q.current
        val ms = if (pos != null && idx == pos.queueIndex) (pos.position * 1000).toLong() else 0L
        player.play(q.tracks, idx.coerceIn(q.tracks.indices), ms, autoplay = false)
    }

    suspend fun connect(url: String, token: String, pin: String? = null): String? {
        Pairing.parse(url)?.let { return connect(it.url, it.token, it.pin) }
        val base = Api.parseBase(url) ?: return "That doesn't look like a server address"
        if (android.os.Build.VERSION.SDK_INT >= 37 && app.checkSelfPermission("android.permission.ACCESS_LOCAL_NETWORK") !=
            android.content.pm.PackageManager.PERMISSION_GRANTED && base.host.let { h -> h.startsWith("192.168.") || h.startsWith("10.") || h.startsWith("172.") || h.endsWith(".local") })
            return "Android blocks the home network for this app. Allow it: phone Settings → Apps → NoTrackTunes → Permissions → Nearby devices."
        if (!NetPolicy.cleartextAllowed(base))
            return "Plain http:// only works with an IP address on your home network or VPN (like 192.168.x.x or 10.x.x.x). For other addresses use https://"
        val trust = Pinning.PinnedTrust { pin }
        val probe = Api(base, okhttp3.OkHttpClient.Builder().followRedirects(false)
            .sslSocketFactory(Pinning.socketFactory(trust), trust)
            .hostnameVerifier(Pinning.hostnameVerifier(okhttp3.internal.tls.OkHostnameVerifier, { base.host }, { pin }))
            .addInterceptor { chain ->
            val r = chain.request()
            chain.proceed(if (token.isNotBlank()) r.newBuilder().header("Authorization", "Bearer $token").build() else r)
        }.build())
        return try {
            val status = probe.status()
            if (status.authRequired && token.isBlank()) return "This server needs an access token"
            probe.stats() // checks the token
            app.settingsRepo.save(base.toString(), token.ifBlank { null }, pin)
            null
        } catch (e: ApiException) {
            e.message
        }
    }

    val pin: String? get() = app.settings.value?.pin

    /** A notracktunes://pair link opened from the camera app or another app. */
    var pendingPairing by mutableStateOf<Pairing?>(null)

    /** Turns a server feature on or off; the server restarts itself for that (a few seconds). */
    suspend fun setServerFeature(name: String, on: Boolean) {
        val r = raw("PUT", "api/settings", kotlinx.serialization.json.buildJsonObject {
            put("features", kotlinx.serialization.json.buildJsonObject { put(name, kotlinx.serialization.json.JsonPrimitive(on)) })
        }) as? kotlinx.serialization.json.JsonObject
        if (r?.get("restarting")?.toString() != "true") throw ApiException("Saved. Restart NoTrackTunes on your computer to apply it.")
        delay(1500)
        for (i in 1..20) {
            val f = try { api()?.features() } catch (_: ApiException) { null }
            if (f != null && f[name] == on) { serverFeatures = f; lyricsOnline = f["lyrics_online"] == true; return }
            delay(700)
        }
        throw ApiException("Saved, but the server isn't back yet. Try again in a moment.")
    }
    /** For previews on the download screen (adds the server login only for the server's own address). */
    val http get() = app.http
    val serverSettings get() = app.settings.value
    fun serverUrl(path: String): String? = api()?.url(path)?.toString()

    fun disconnect() = viewModelScope.launch { app.settingsRepo.clear() }

    fun useLocalOnly() = viewModelScope.launch { app.settingsRepo.useLocalOnly() }

    // ---- remote control (live hub) ----
    val livePlayers get() = app.live.players
    val liveMe get() = app.live.me
    fun remote(target: String, action: String) = app.live.command(target, action)
    fun remoteSeek(target: String, seconds: Double) = app.live.command(target, "seek", position = seconds)
    fun remoteLoad(target: String, queueIndex: Int) = app.live.command(target, "load", position = 0.0, queueIndex = queueIndex)
    fun refreshQueue() = viewModelScope.launch { try { serverQueue = api()?.queue() } catch (_: ApiException) {} }
    fun remoteVolume(target: String, volume: Float) = app.live.command(target, "volume", volume = volume.toDouble())

    private var keyVolume: Pair<String, Double>? = null
    private var keyVolumeAt = 0L
    /** Volume keys while another device is the target: change that device's volume. false = not handled. */
    fun stepRemoteVolume(up: Boolean): Double? {
        val t = target ?: return null
        if (localOnly && !t.startsWith("direct:")) return null
        val p = app.live.players.value.firstOrNull { it.id == t } ?: return null
        val reported = p.state.volume ?: return null
        // Quick presses build on the last value sent (the device's report may not be back yet).
        val now = System.currentTimeMillis()
        val base = keyVolume?.takeIf { it.first == t && now - keyVolumeAt < 2000 }?.second ?: reported
        val v = (base + if (up) 0.05 else -0.05).coerceIn(0.0, 1.0)
        keyVolume = t to v; keyVolumeAt = now
        app.live.command(t, "volume", volume = v)
        return v
    }
    fun transfer(source: String, target: String) = app.live.transfer(source, target)

    // ---- Sonos without the server ----
    val sonosSearching get() = app.sonos.searching
    val sonosMessage get() = app.sonos.message
    fun searchSonos() = app.sonos.search()

    /** Device switch where the phone's own Sonos control is involved (from/to "direct:…"). */
    fun switchDirect(player: PlayerConnection, to: String?) {
        val from = target
        target = to
        if (from == to) return
        // What's playing now (phone or direct speaker) moves along.
        val moving: Triple<List<Track>, Int, Double>? = when {
            from == null -> player.controller?.takeIf { player.isPlaying }?.let { c ->
                val items = (0 until c.mediaItemCount).map { c.getMediaItemAt(it) }
                Triple(items.map { it.toTrack() }, c.currentMediaItemIndex, c.currentPosition / 1000.0)
            }
            from.startsWith("direct:") -> if (app.sonos.isPlaying(from)) app.sonos.takeBack(from) else { app.sonos.takeBack(from); null }
            else -> null   // a server device: it keeps playing, songs you tap now go to the new target
        }
        moving ?: return
        val (list, index, pos) = moving
        when {
            to == null -> player.play(list, index, (pos * 1000).toLong())
            to.startsWith("direct:") -> { app.sonos.play(to, list, index, pos); if (from == null) player.controller?.pause() }
        }
    }

    private fun androidx.media3.common.MediaItem.toTrack(): Track {
        val md = mediaMetadata
        val local = mediaId.removePrefix("local:").takeIf { mediaId.startsWith("local:") }?.toLongOrNull()
        return Track(id = (if (local != null) local.toInt() else mediaId.toIntOrNull()) ?: 0, title = md.title?.toString(),
            artist = md.artist?.toString(), album = md.albumTitle?.toString(),
            localUri = local?.let { LocalLibrary.uriFor(it).toString() },
            startTime = clippingConfiguration.startPositionMs.takeIf { it > 0 }?.let { it / 1000.0 },
            stopTime = clippingConfiguration.endPositionMs.takeIf { it != Long.MIN_VALUE }?.let { it / 1000.0 })
    }
}
