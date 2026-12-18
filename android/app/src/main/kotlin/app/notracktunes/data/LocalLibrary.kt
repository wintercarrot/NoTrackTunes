package app.notracktunes.data

import android.content.ContentUris
import android.content.Context
import android.net.Uri
import android.provider.MediaStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * Music stored on this phone, read through Android's media index — every folder on every storage
 * (internal + SD card), minus folders you hide. Nothing leaves the device.
 */
object LocalLibrary {
    private val collection: Uri =
        if (android.os.Build.VERSION.SDK_INT >= 29) MediaStore.Audio.Media.getContentUri(MediaStore.VOLUME_EXTERNAL)
        else MediaStore.Audio.Media.EXTERNAL_CONTENT_URI
    private const val PREFS = "local_library"

    private fun prefs(c: Context) = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    fun excluded(c: Context): Set<String> = prefs(c).getStringSet("excluded", emptySet()) ?: emptySet()
    fun setExcluded(c: Context, folders: Set<String>) = prefs(c).edit().putStringSet("excluded", folders).apply()
    /** Also list audio that Android doesn't count as music (voice recordings, podcasts, audiobooks). */
    fun allAudio(c: Context) = prefs(c).getBoolean("all_audio", false)
    fun setAllAudio(c: Context, on: Boolean) = prefs(c).edit().putBoolean("all_audio", on).apply()
    /** Skip very short files (sounds, voice notes) — seconds; 0 = keep all. */
    fun minSeconds(c: Context) = prefs(c).getInt("min_seconds", 0)
    fun setMinSeconds(c: Context, s: Int) = prefs(c).edit().putInt("min_seconds", s).apply()

    private fun hidden(folder: String?, ex: Set<String>) = folder != null && ex.any { folder == it || folder.startsWith("$it/") }

    fun folders(tracks: List<Track>): List<Folder> = tracks.groupBy { it.folder ?: "?" }
        .map { (path, ts) -> Folder(path, path.substringAfterLast('/'), path.substringBeforeLast('/', ""), ts.size) }
        .sortedBy { it.path.lowercase() }

    /** Ask Android to (re)index the audio files in these folders, e.g. after copying music over USB. */
    suspend fun rescan(context: Context, folders: Collection<String>) = withContext(Dispatchers.IO) {
        val roots = folders.ifEmpty {
            listOf(android.os.Environment.getExternalStoragePublicDirectory(android.os.Environment.DIRECTORY_MUSIC).path,
                   android.os.Environment.getExternalStoragePublicDirectory(android.os.Environment.DIRECTORY_DOWNLOADS).path)
        }
        val files = ArrayList<String>()
        fun walk(f: java.io.File, depth: Int) {
            if (depth > 8 || files.size > 20000) return
            f.listFiles()?.forEach { if (it.isDirectory) walk(it, depth + 1) else if (it.extension.lowercase() in AUDIO_EXT) files += it.path }
        }
        roots.forEach { walk(java.io.File(it), 0) }
        if (files.isEmpty()) return@withContext
        kotlinx.coroutines.suspendCancellableCoroutine<Unit> { cont ->
            var left = files.size
            android.media.MediaScannerConnection.scanFile(context, files.toTypedArray(), null) { _, _ ->
                if (--left == 0 && cont.isActive) cont.resume(Unit) {}
            }
        }
    }
    private val AUDIO_EXT = setOf("mp3", "flac", "ogg", "opus", "m4a", "aac", "wav", "aiff", "aif", "wma", "mka", "alac", "ape", "wv")

    fun uriFor(id: Long): Uri = ContentUris.withAppendedId(collection, id)

    suspend fun load(context: Context): List<Track> = withContext(Dispatchers.IO) {
        val cols = arrayOf(
            MediaStore.Audio.Media._ID, MediaStore.Audio.Media.TITLE, MediaStore.Audio.Media.ARTIST,
            MediaStore.Audio.Media.ALBUM, MediaStore.Audio.Media.DURATION, MediaStore.Audio.Media.TRACK,
            MediaStore.Audio.Media.YEAR, MediaStore.Audio.Media.DATA,
        )
        val ex = excluded(context)
        val minMs = minSeconds(context) * 1000L
        val where = if (allAudio(context))
            "${MediaStore.Audio.Media.IS_RINGTONE} = 0 AND ${MediaStore.Audio.Media.IS_NOTIFICATION} = 0 AND ${MediaStore.Audio.Media.IS_ALARM} = 0"
        else "${MediaStore.Audio.Media.IS_MUSIC} != 0"
        val out = ArrayList<Track>()
        runCatching {
            context.contentResolver.query(
                collection, cols, where, null,
                "${MediaStore.Audio.Media.ARTIST} COLLATE NOCASE, ${MediaStore.Audio.Media.ALBUM} COLLATE NOCASE, ${MediaStore.Audio.Media.TRACK}",
            )?.use { c ->
                while (c.moveToNext()) {
                    val id = c.getLong(0)
                    if (id > Int.MAX_VALUE) continue
                    fun str(i: Int) = c.getString(i)?.takeIf { it.isNotBlank() && it != MediaStore.UNKNOWN_STRING }
                    val folder = c.getString(7)?.substringBeforeLast('/', "")?.takeIf { it.isNotEmpty() }
                    if (hidden(folder, ex)) continue
                    if (minMs > 0 && c.getLong(4) in 1 until minMs) continue
                    out += Track(
                        id = id.toInt(), title = str(1), artist = str(2), album = str(3),
                        duration = c.getLong(4).takeIf { it > 0 }?.div(1000.0),
                        trackNo = c.getInt(5).takeIf { it > 0 }?.rem(1000), year = c.getInt(6).takeIf { it > 0 },
                        localUri = uriFor(id).toString(), folder = folder,
                    )
                }
            }
        }
        out
    }

    fun albums(tracks: List<Track>): List<Album> = tracks.filter { it.album != null }
        .groupBy { it.album!! }
        .map { (name, ts) -> Album(name, ts.firstNotNullOfOrNull { it.artist }, ts.firstNotNullOfOrNull { it.year }, ts.size,
            ts.maxOf { it.id }, ts.firstNotNullOfOrNull { it.localUri }) }
        .sortedBy { it.album.lowercase() }

    fun search(tracks: List<Track>, q: String): List<Track> {
        val words = q.lowercase().split(' ').filter { it.isNotBlank() }
        if (words.isEmpty()) return tracks
        return tracks.filter { t ->
            val hay = listOfNotNull(t.title, t.artist, t.album).joinToString(" ").lowercase()
            words.all { it in hay }
        }
    }
}
