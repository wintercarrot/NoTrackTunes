package app.notracktunes.data

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.Serializable
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File

data class DownloadProgress(val done: Int, val total: Int, val current: String?, val failed: Int)

/**
 * Copies of server tracks saved on the phone, so they play without the server.
 * Files go to Music/NoTrackTunes/<Artist>/<Album>/ (visible to other music apps and kept if
 * NoTrackTunes is uninstalled). The index (track id -> file) lives in the app's private storage.
 */
class Downloads(private val context: Context, private val http: OkHttpClient, private val scope: CoroutineScope) {
    @Serializable
    private data class Entry(val uri: String, val track: SavedTrack)

    @Serializable
    data class SavedTrack(val id: Int, val title: String? = null, val artist: String? = null, val album: String? = null,
                          val duration: Double? = null, val trackNo: Int? = null, val year: Int? = null, val format: String? = null)

    private val indexFile = File(context.filesDir, "downloads.json")
    private val entries = MutableStateFlow(load())
    /** Track ids that are on the phone. */
    val ids: StateFlow<Map<Int, String>> = MutableStateFlow(entries.value.mapValues { it.value.uri }).also { flow ->
        scope.launch { entries.collect { e -> flow.value = e.mapValues { it.value.uri } } }
    }
    private val _progress = MutableStateFlow<DownloadProgress?>(null)
    val progress: StateFlow<DownloadProgress?> = _progress
    private var job: Job? = null

    private fun load(): Map<Int, Entry> = runCatching {
        json.decodeFromString<Map<Int, Entry>>(indexFile.readText())
    }.getOrDefault(emptyMap())

    private fun save(m: Map<Int, Entry>) {
        entries.value = m
        val tmp = File(context.filesDir, "downloads.json.tmp")
        tmp.writeText(json.encodeToString(kotlinx.serialization.serializer<Map<Int, Entry>>(), m))
        tmp.renameTo(indexFile)
    }

    fun uriFor(trackId: Int): Uri? = entries.value[trackId]?.uri?.let(Uri::parse)

    /** Downloaded tracks as library entries (used when the server can't be reached). */
    fun tracks(): List<Track> = entries.value.values.map { e ->
        val t = e.track
        Track(t.id, t.title, t.artist, t.album, duration = t.duration, trackNo = t.trackNo, year = t.year, format = t.format)
    }.sortedWith(compareBy({ it.artist?.lowercase() }, { it.album?.lowercase() }, { it.trackNo ?: 0 }))

    /** Drop index entries whose file was deleted outside the app. */
    fun prune() = scope.launch(Dispatchers.IO) {
        val alive = entries.value.filter { (_, e) ->
            runCatching { context.contentResolver.openFileDescriptor(Uri.parse(e.uri), "r")?.close(); true }.getOrDefault(false) ||
                (e.uri.startsWith("file:") && File(Uri.parse(e.uri).path!!).exists())
        }
        if (alive.size != entries.value.size) save(alive)
    }

    fun download(api: Api, tracks: List<Track>) {
        if (job?.isActive == true) return
        val todo = tracks.filter { it.localUri == null && it.id !in entries.value }.distinctBy { it.id }
        if (todo.isEmpty()) return
        job = scope.launch(Dispatchers.IO) {
            var failed = 0
            todo.forEachIndexed { i, t ->
                if (!isActive) return@launch
                _progress.value = DownloadProgress(i, todo.size, t.title, failed)
                val uri = runCatching { fetch(api, t) }.getOrNull()
                if (uri == null) failed++ else save(entries.value + (t.id to Entry(uri.toString(),
                    SavedTrack(t.id, t.title, t.artist, t.album, t.duration, t.trackNo, t.year, t.format))))
            }
            _progress.value = DownloadProgress(todo.size, todo.size, null, failed)
        }
    }

    fun cancel() { job?.cancel(); _progress.value = null }

    fun clearProgress() { if (job?.isActive != true) _progress.value = null }

    private fun safe(s: String?, fallback: String) =
        (s ?: fallback).replace(Regex("""[\\/:*?"<>|\u0000-\u001f]"""), "_").trim().take(80).ifEmpty { fallback }

    private fun fetch(api: Api, t: Track): Uri? {
        val ext = t.format?.takeIf { it.matches(Regex("[a-z0-9]{1,5}")) } ?: "mp3"
        val name = "${t.trackNo?.let { "%02d ".format(it) } ?: ""}${safe(t.title, "Track ${t.id}")}.$ext"
        val artist = safe(t.albumartist ?: t.artist, "Unknown artist")
        val album = safe(t.album, "Unknown album")
        http.newCall(Request.Builder().url(api.streamUrl(t.id)).build()).execute().use { resp ->
            if (!resp.isSuccessful) return null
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
                    resolver.delete(uri, null, null); throw e
                }
                return uri
            }
            // Android 8/9: app-specific music folder (no storage permission needed).
            val dir = File(context.getExternalFilesDir(Environment.DIRECTORY_MUSIC), "$artist/$album").apply { mkdirs() }
            val f = File(dir, name)
            f.outputStream().use { out -> body.byteStream().copyTo(out) }
            return Uri.fromFile(f)
        }
    }

    /** Delete all downloaded copies (only files this app created). */
    fun removeAll() = scope.launch(Dispatchers.IO) {
        job?.cancel()
        entries.value.values.forEach { e ->
            val u = Uri.parse(e.uri)
            runCatching { if (u.scheme == "file") File(u.path!!).delete() else context.contentResolver.delete(u, null, null) }
        }
        save(emptyMap()); _progress.value = null
    }
}
