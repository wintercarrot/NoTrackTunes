package app.notracktunes.data

import android.content.ContentUris
import android.content.Context
import android.net.Uri
import android.provider.MediaStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** Music stored on this phone, read through Android's media index. Nothing leaves the device. */
object LocalLibrary {
    private val collection: Uri = MediaStore.Audio.Media.EXTERNAL_CONTENT_URI

    fun uriFor(id: Long): Uri = ContentUris.withAppendedId(collection, id)

    suspend fun load(context: Context): List<Track> = withContext(Dispatchers.IO) {
        val cols = arrayOf(
            MediaStore.Audio.Media._ID, MediaStore.Audio.Media.TITLE, MediaStore.Audio.Media.ARTIST,
            MediaStore.Audio.Media.ALBUM, MediaStore.Audio.Media.DURATION, MediaStore.Audio.Media.TRACK,
            MediaStore.Audio.Media.YEAR,
        )
        val out = ArrayList<Track>()
        runCatching {
            context.contentResolver.query(
                collection, cols, "${MediaStore.Audio.Media.IS_MUSIC} != 0", null,
                "${MediaStore.Audio.Media.ARTIST} COLLATE NOCASE, ${MediaStore.Audio.Media.ALBUM} COLLATE NOCASE, ${MediaStore.Audio.Media.TRACK}",
            )?.use { c ->
                while (c.moveToNext()) {
                    val id = c.getLong(0)
                    if (id > Int.MAX_VALUE) continue
                    fun str(i: Int) = c.getString(i)?.takeIf { it.isNotBlank() && it != MediaStore.UNKNOWN_STRING }
                    out += Track(
                        id = id.toInt(), title = str(1), artist = str(2), album = str(3),
                        duration = c.getLong(4).takeIf { it > 0 }?.div(1000.0),
                        trackNo = c.getInt(5).takeIf { it > 0 }?.rem(1000), year = c.getInt(6).takeIf { it > 0 },
                        localUri = uriFor(id).toString(),
                    )
                }
            }
        }
        out
    }

    fun albums(tracks: List<Track>): List<Album> = tracks.filter { it.album != null }
        .groupBy { it.album!! }
        .map { (name, ts) -> Album(name, ts.firstNotNullOfOrNull { it.artist }, ts.firstNotNullOfOrNull { it.year }, ts.size) }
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
