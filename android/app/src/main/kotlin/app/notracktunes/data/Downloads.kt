package app.notracktunes.data

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.serialization.Serializable
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.util.concurrent.TimeUnit

data class DownloadProgress(val done: Int, val total: Int, val current: String?, val failed: Int)

/**
 * Copies of server tracks saved on the phone, so they play without the server.
 *
 * Files go to Music/NoTrackTunes/<Artist>/<Album>/ (visible to other music apps, kept if the app is
 * uninstalled). The index, the pending queue and the "keep downloaded" playlists live in the app's
 * private storage. The actual work runs in [DownloadWorker] (WorkManager), so it continues when the
 * app is closed, waits for a network and retries after failures.
 */
class Downloads(private val context: Context, private val http: OkHttpClient) {
    @Serializable
    data class SavedTrack(val id: Int, val title: String? = null, val artist: String? = null, val album: String? = null,
                          val albumartist: String? = null, val duration: Double? = null, val trackNo: Int? = null,
                          val year: Int? = null, val format: String? = null)

    @Serializable
    private data class Entry(val uri: String, val track: SavedTrack)

    @Serializable
    private data class Index(val entries: Map<Int, Entry> = emptyMap(), val queue: List<SavedTrack> = emptyList(),
                             val pinned: Set<Int> = emptySet(), val failed: Int = 0, val batch: Int = 0)

    private val indexFile = File(context.filesDir, "downloads.json")
    private val lock = Any()
    private val state = MutableStateFlow(load())

    private val _ids = MutableStateFlow(state.value.entries.mapValues { it.value.uri })
    /** Track id -> file uri of everything on the phone. */
    val ids: StateFlow<Map<Int, String>> = _ids
    private val _pinned = MutableStateFlow(state.value.pinned)
    /** Playlists kept downloaded automatically (new songs are fetched too). */
    val pinned: StateFlow<Set<Int>> = _pinned
    private val _progress = MutableStateFlow<DownloadProgress?>(null)
    val progress: StateFlow<DownloadProgress?> = _progress
    @Volatile var current: String? = null

    private fun load(): Index = runCatching { json.decodeFromString<Index>(indexFile.readText()) }.getOrElse {
        // Older format: a plain id -> entry map.
        runCatching { Index(entries = json.decodeFromString<Map<Int, Entry>>(indexFile.readText())) }.getOrDefault(Index())
    }

    private fun update(f: (Index) -> Index) = synchronized(lock) {
        val next = f(state.value)
        state.value = next
        val tmp = File(context.filesDir, "downloads.json.tmp")
        tmp.writeText(json.encodeToString(Index.serializer(), next))
        tmp.renameTo(indexFile)
        _ids.value = next.entries.mapValues { it.value.uri }
        _pinned.value = next.pinned
        publish()
    }

    private fun publish() {
        val s = state.value
        _progress.value = if (s.batch == 0) null
            else DownloadProgress((s.batch - s.queue.size).coerceAtLeast(0), s.batch, current, s.failed)
    }

    fun uriFor(trackId: Int): Uri? = state.value.entries[trackId]?.uri?.let(Uri::parse)

    /** Downloaded tracks as library entries (used when the server can't be reached). */
    fun tracks(): List<Track> = state.value.entries.values.map { e ->
        val t = e.track
        Track(t.id, t.title, t.artist, t.album, t.albumartist, duration = t.duration, trackNo = t.trackNo, year = t.year, format = t.format)
    }.sortedWith(compareBy({ it.artist?.lowercase() }, { it.album?.lowercase() }, { it.trackNo ?: 0 }))

    /** Drop index entries whose file was deleted outside the app. */
    fun prune() {
        val alive = state.value.entries.filter { (_, e) ->
            val u = Uri.parse(e.uri)
            if (u.scheme == "file") File(u.path!!).exists()
            else runCatching { context.contentResolver.openFileDescriptor(u, "r")?.close(); true }.getOrDefault(false)
        }
        if (alive.size != state.value.entries.size) update { it.copy(entries = alive) }
    }

    // ---- queue ----

    fun download(tracks: List<Track>) {
        update { s ->
            val have = s.entries.keys + s.queue.map { it.id }
            val add = tracks.filter { it.localUri == null && it.id !in have }.distinctBy { it.id }.map {
                SavedTrack(it.id, it.title, it.artist, it.album, it.albumartist, it.duration, it.trackNo, it.year, it.format)
            }
            if (add.isEmpty()) s
            else s.copy(queue = s.queue + add, batch = (if (s.queue.isEmpty()) 0 else s.batch) + add.size,
                        failed = if (s.queue.isEmpty()) 0 else s.failed)
        }
        if (state.value.queue.isNotEmpty()) schedule()
    }

    fun cancel() {
        WorkManager.getInstance(context).cancelUniqueWork(WORK)
        update { it.copy(queue = emptyList(), batch = 0, failed = 0) }
    }

    fun clearProgress() { if (state.value.queue.isEmpty()) update { it.copy(batch = 0, failed = 0) } }

    fun setPinned(playlistId: Int, keep: Boolean) {
        update { it.copy(pinned = if (keep) it.pinned + playlistId else it.pinned - playlistId) }
        schedulePinnedRefresh()
    }

    private fun schedule() {
        val req = OneTimeWorkRequestBuilder<DownloadWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(WORK, ExistingWorkPolicy.KEEP, req)
    }

    /** Twice a day, fetch new songs of "keep downloaded" playlists (and once right away). */
    fun schedulePinnedRefresh() {
        val wm = WorkManager.getInstance(context)
        if (state.value.pinned.isEmpty()) { wm.cancelUniqueWork(PINNED); return }
        val c = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()
        wm.enqueueUniquePeriodicWork(PINNED, ExistingPeriodicWorkPolicy.KEEP,
            PeriodicWorkRequestBuilder<PinnedPlaylistsWorker>(12, TimeUnit.HOURS).setConstraints(c).build())
        wm.enqueueUniqueWork("$PINNED-now", ExistingWorkPolicy.REPLACE,
            OneTimeWorkRequestBuilder<PinnedPlaylistsWorker>().setConstraints(c).build())
    }

    /** Called by the worker: process the queue until empty. Returns false if it should retry later. */
    internal fun runQueue(api: Api, onProgress: (String?, Int, Int) -> Unit): Boolean {
        if (state.value.queue.isNotEmpty() && state.value.batch == 0) update { it.copy(batch = it.queue.size) }
        while (true) {
            val next = state.value.queue.firstOrNull() ?: break
            current = next.title; publish()
            onProgress(next.title, state.value.batch - state.value.queue.size, state.value.batch)
            val result = runCatching { fetch(api, next) }
            val uri = result.getOrNull()
            when {
                uri != null -> {
                    update { s -> s.copy(entries = s.entries + (next.id to Entry(uri.toString(), next)), queue = s.queue.drop(1)) }
                    // Lyrics too, so they show offline.
                    runCatching { kotlinx.coroutines.runBlocking { (context.applicationContext as app.notracktunes.NttApp).lyrics.fetch(api, next.id) } }
                }
                result.exceptionOrNull() is java.io.IOException -> { current = null; publish(); return false } // network: retry later
                else -> update { s -> s.copy(queue = s.queue.drop(1), failed = s.failed + 1) }              // e.g. 404: skip
            }
        }
        current = null; publish()
        return true
    }

    internal fun pinnedIds(): Set<Int> = state.value.pinned

    private fun safe(s: String?, fallback: String) =
        (s ?: fallback).replace(Regex("""[\\/:*?"<>|\u0000-\u001f]"""), "_").trim().trimStart('.').take(80).ifEmpty { fallback }

    /** Download one file. Throws IOException on network trouble; returns null if the server refused it. */
    private fun fetch(api: Api, t: SavedTrack): Uri? {
        val ext = t.format?.takeIf { it.matches(Regex("[a-z0-9]{1,5}")) } ?: "mp3"
        val name = "${t.trackNo?.let { "%02d ".format(it) } ?: ""}${safe(t.title, "Track ${t.id}")}.$ext"
        val artist = safe(t.albumartist ?: t.artist, "Unknown artist")
        val album = safe(t.album, "Unknown album")
        http.newCall(Request.Builder().url(api.streamUrl(t.id)).build()).execute().use { resp ->
            if (!resp.isSuccessful) {
                if (resp.code >= 500) throw java.io.IOException("HTTP ${resp.code}")
                return null
            }
            val body = resp.body
            if (Build.VERSION.SDK_INT >= 29) {
                val resolver = context.contentResolver
                val values = ContentValues().apply {
                    put(MediaStore.Audio.Media.DISPLAY_NAME, name)
                    put(MediaStore.Audio.Media.RELATIVE_PATH, "${Environment.DIRECTORY_MUSIC}/NoTrackTunes/$artist/$album")
                    put(MediaStore.Audio.Media.IS_PENDING, 1)
                }
                val uri = resolver.insert(MediaStore.Audio.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY), values) ?: return null
                try {
                    resolver.openOutputStream(uri)!!.use { out -> body.byteStream().copyTo(out) }
                    resolver.update(uri, ContentValues().apply { put(MediaStore.Audio.Media.IS_PENDING, 0) }, null, null)
                } catch (e: Exception) {
                    resolver.delete(uri, null, null); throw e  // no half files
                }
                return uri
            }
            // Android 8/9: app-specific music folder (no storage permission needed).
            val dir = File(context.getExternalFilesDir(Environment.DIRECTORY_MUSIC), "$artist/$album").apply { mkdirs() }
            val f = File(dir, name)
            val part = File(dir, "$name.part")
            try {
                part.outputStream().use { out -> body.byteStream().copyTo(out) }
                part.renameTo(f)
            } finally { part.delete() }
            return Uri.fromFile(f)
        }
    }

    /** Delete all downloaded copies (only files this app created) and stop pending work. */
    fun removeAll() {
        WorkManager.getInstance(context).cancelUniqueWork(WORK)
        state.value.entries.values.forEach { e ->
            val u = Uri.parse(e.uri)
            runCatching { if (u.scheme == "file") File(u.path!!).delete() else context.contentResolver.delete(u, null, null) }
        }
        update { it.copy(entries = emptyMap(), queue = emptyList(), batch = 0, failed = 0) }
    }

    companion object {
        const val WORK = "ntt-downloads"
        const val PINNED = "ntt-pinned-playlists"
    }
}
