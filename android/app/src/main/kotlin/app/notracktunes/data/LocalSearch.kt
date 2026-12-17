package app.notracktunes.data

import java.text.Normalizer

/** Same matching as the server's search, for offline mode / when the server is away. */
object LocalSearch {
    private val marks = Regex("\\p{M}+")
    private val nonWord = Regex("[^\\p{L}\\p{N}]+")

    fun fold(s: String?): String {
        if (s.isNullOrBlank()) return ""
        val d = Normalizer.normalize(s.lowercase(), Normalizer.Form.NFKD).replace(marks, "")
        return d.replace(nonWord, " ").trim()
    }

    private fun score(name: String?, terms: List<String>, whole: String): Int {
        val f = fold(name)
        if (f.isEmpty() || !terms.all { it in f }) return 0
        if (f == whole) return 100
        if (f.startsWith(whole)) return 80
        val words = f.split(' ')
        return if (terms.all { t -> words.any { it.startsWith(t) } }) 60 else 40
    }

    fun search(tracks: List<Track>, q: String, playlists: List<Playlist> = emptyList(), limit: Int = 8): SearchResult {
        val whole = fold(q)
        val terms = whole.split(' ').filter { it.isNotEmpty() }.take(10)
        if (terms.isEmpty()) return SearchResult()
        fun <T> ranked(items: List<T>, key: (T) -> String?) =
            items.map { score(key(it), terms, whole) to it }.filter { it.first > 0 }
                .sortedWith(compareBy({ -it.first }, { fold(key(it.second)) })).take(limit).map { it.second }
        val artists = tracks.mapNotNull { it.artist }.groupingBy { it }.eachCount().map { NameCount(it.key, it.value) }
        val genres = tracks.mapNotNull { it.genre }.groupingBy { it }.eachCount().map { NameCount(it.key, it.value) }
        val albums = tracks.filter { it.album != null }.groupBy { it.album!! to (it.albumartist ?: it.artist) }
            .map { (k, v) -> Album(k.first, k.second, v.mapNotNull { it.year }.minOrNull(), v.size) }
        val songs = tracks.mapNotNull { t ->
            val hay = fold(listOf(t.title, t.artist, t.albumartist, t.album, t.genre).joinToString(" ") { it ?: "" })
            if (terms.all { it in hay }) (score(t.title, terms, whole) + 10).coerceAtLeast(20) to t else null
        }.sortedWith(compareBy({ -it.first }, { fold(it.second.artist) }, { fold(it.second.album) }, { it.second.trackNo ?: 0 }))
        return SearchResult(ranked(artists) { it.name }, ranked(albums) { it.album }, ranked(genres) { it.name },
            ranked(playlists) { it.name }, emptyList(), songs.take(50).map { it.second }, songs.size)
    }
}
