package app.notracktunes.data

/** "More like this" for the phone's own music (offline mode): same artist, genre, era and album artist. */
object LocalRadio {
    fun mix(all: List<Track>, seed: Track, limit: Int = 50, exclude: Set<Int> = emptySet()): List<Track> {
        fun genres(t: Track) = t.genre?.lowercase()?.split('/', ';', ',')?.map { it.trim() }?.filter { it.isNotEmpty() }?.toSet() ?: emptySet()
        val sg = genres(seed)
        val scored = all.filter { it.id != seed.id && it.id !in exclude }.map { t ->
            var s = 0.0
            if (t.artist != null && t.artist.equals(seed.artist, true)) s += 3
            if (t.albumartist != null && t.albumartist.equals(seed.albumartist, true)) s += 1
            s += minOf(2, (genres(t) intersect sg).size) * 2.0
            if (seed.year != null && t.year != null) { val d = kotlin.math.abs(t.year - seed.year); s += if (d <= 3) 1.5 else if (d <= 8) 0.75 else 0.0 }
            s += t.loved * 1.5 + maxOf(0, t.rating - 3) * 0.75
            if (s <= 0) s = -10.0
            s + Math.random() * 2.5 to t
        }.sortedByDescending { it.first }
        val similar = scored.filter { it.first > -5 }.map { it.second }
        val filler = if (similar.size < 10) scored.filter { it.first <= -5 }.map { it.second } else emptyList()
        val out = mutableListOf(seed)
        val perArtist = mutableMapOf<String?, Int>()
        val pool = (similar + filler).toMutableList()
        while (pool.isNotEmpty() && out.size < limit) {
            val i = pool.indexOfFirst { (perArtist[it.artist?.lowercase()] ?: 0) < maxOf(3, limit / 5) && it.artist != out.last().artist }
                .takeIf { it >= 0 } ?: 0
            val t = pool.removeAt(i)
            perArtist[t.artist?.lowercase()] = (perArtist[t.artist?.lowercase()] ?: 0) + 1
            out += t
        }
        return out
    }
}
