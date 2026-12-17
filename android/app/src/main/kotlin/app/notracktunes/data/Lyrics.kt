package app.notracktunes.data

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import java.io.File

@Serializable data class LyricLine(val t: Double, val line: String)
@Serializable data class Lyrics(val source: String = "", val synced: List<LyricLine>? = null, val plain: String? = null)

/**
 * Lyrics come from the server: the song's own file, a .lrc next to it, or (if enabled there) LRCLIB.
 * They're cached on the phone, and fetched together with downloads, so they also show offline.
 * "No lyrics" is only remembered for a day, so lyrics added later (or found online) show up.
 */
class LyricsStore(context: Context) {
    private val dir = File(context.filesDir, "lyrics").apply { mkdirs() }
    private val memory = HashMap<Int, Lyrics?>()
    private val none = Lyrics()

    private fun file(id: Int) = File(dir, "$id.json")

    suspend fun get(api: Api?, id: Int, online: Boolean = false): Lyrics? = withContext(Dispatchers.IO) {
        if (online && api != null) {
            val r = fetch(api, id, true)
            synchronized(memory) { memory[id] = r?.takeIf { it != none } }
            return@withContext r?.takeIf { it != none }
        }
        synchronized(memory) { if (memory.containsKey(id)) return@withContext memory[id] }
        var cached = runCatching { json.decodeFromString(Lyrics.serializer(), file(id).readText()) }.getOrNull()
        if (cached == none && api != null && System.currentTimeMillis() - file(id).lastModified() > 86_400_000L) cached = null
        val result = cached ?: api?.let { fetch(it, id) }
        if (result != null) synchronized(memory) { memory[id] = result.takeIf { it != none } }
        result?.takeIf { it != none }
    }

    /** Fetch and cache; returns `none` when the file has no lyrics, null when the server can't be reached. */
    suspend fun fetch(api: Api, id: Int, online: Boolean = false): Lyrics? = try {
        val l = api.lyrics(id, online)
        file(id).writeText(json.encodeToString(Lyrics.serializer(), l)); l
    } catch (e: ApiException) {
        if (e.code == 404) { file(id).writeText(json.encodeToString(Lyrics.serializer(), none)); none } else null
    }
}
