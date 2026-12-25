package app.notracktunes.data

import java.io.ByteArrayOutputStream
import java.io.File
import java.io.RandomAccessFile
import java.nio.ByteBuffer

/** Writes title/artist/album/year/cover into an .m4a file (iTunes-style "ilst" tags). Only for files this app made. */
object Mp4Tags {
    class Tags(val title: String?, val artist: String?, val album: String? = null, val date: String? = null, val jpeg: ByteArray? = null)
    private class Box(val type: String, val start: Long, val size: Long)

    private fun box(type: String, vararg parts: ByteArray): ByteArray {
        val size = 8 + parts.sumOf { it.size }
        return ByteBuffer.allocate(size).putInt(size).put(type.toByteArray(Charsets.ISO_8859_1)).apply { parts.forEach { put(it) } }.array()
    }

    private fun item(type: String, kind: Int, value: ByteArray) =
        box(type, box("data", ByteBuffer.allocate(8).putInt(kind).putInt(0).array(), value))

    internal fun udta(t: Tags): ByteArray {
        val items = ByteArrayOutputStream()
        fun text(type: String, v: String?) { if (!v.isNullOrBlank()) items.write(item(type, 1, v.toByteArray())) }
        text("\u00a9nam", t.title); text("\u00a9ART", t.artist); text("\u00a9alb", t.album); text("\u00a9day", t.date)
        if (t.album != null) text("aART", t.artist)
        t.jpeg?.let { items.write(item("covr", 13, it)) }
        val hdlr = box("hdlr", ByteArray(8), "mdirappl".toByteArray(), ByteArray(9))
        return box("udta", box("meta", ByteArray(4), hdlr, box("ilst", items.toByteArray())))
    }

    private fun boxes(b: ByteBuffer, from: Int, to: Int): List<Box> {
        val out = ArrayList<Box>()
        var p = from
        while (p + 8 <= to) {
            val size = b.getInt(p)
            require(size >= 8 && p + size <= to) { "Unexpected MP4 structure" }
            out += Box(String(b.array(), p + 4, 4, Charsets.ISO_8859_1), p.toLong(), size.toLong())
            p += size
        }
        return out
    }

    fun write(file: File, tags: Tags) = RandomAccessFile(file, "rw").use { f ->
        var pos = 0L
        var moov: Box? = null
        while (pos + 8 <= f.length()) {
            f.seek(pos)
            var size = f.readInt().toLong() and 0xffffffffL
            val type = ByteArray(4).also { f.readFully(it) }.toString(Charsets.ISO_8859_1)
            if (size == 1L) size = f.readLong() else if (size == 0L) size = f.length() - pos
            require(size >= 8 && pos + size <= f.length()) { "Unexpected MP4 structure" }
            if (type == "moov") moov = Box(type, pos, size)
            pos += size
        }
        val m = requireNotNull(moov) { "Not an MP4 file" }
        require(m.size < 64 * 1024 * 1024) { "Unexpected MP4 structure" }
        val old = ByteArray(m.size.toInt()).also { f.seek(m.start); f.readFully(it) }
        val b = ByteBuffer.wrap(old)
        val kept = boxes(b, 8, old.size).filter { it.type != "udta" && it.type != "meta" }
            .map { old.copyOfRange(it.start.toInt(), (it.start + it.size).toInt()) }
        val fresh = box("moov", *kept.toTypedArray(), udta(tags))
        val end = m.start + m.size
        // Samples stored after moov move by this much: their addresses must follow.
        if (end < f.length()) shift(ByteBuffer.wrap(fresh), 8, fresh.size, end, (fresh.size - old.size).toLong())
        val rest = ByteArray((f.length() - end).toInt()).also { f.seek(end); f.readFully(it) }
        f.seek(m.start); f.write(fresh); f.write(rest); f.setLength(f.filePointer)
    }

    private fun shift(b: ByteBuffer, from: Int, to: Int, after: Long, by: Long) {
        for (x in boxes(b, from, to)) {
            val p = x.start.toInt()
            when (x.type) {
                "trak", "mdia", "minf", "stbl" -> shift(b, p + 8, p + x.size.toInt(), after, by)
                "stco" -> repeat(b.getInt(p + 12)) { i ->
                    val at = p + 16 + 4 * i; val v = b.getInt(at).toLong() and 0xffffffffL
                    if (v >= after) b.putInt(at, (v + by).toInt())
                }
                "co64" -> repeat(b.getInt(p + 12)) { i ->
                    val at = p + 16 + 8 * i; val v = b.getLong(at)
                    if (v >= after) b.putLong(at, v + by)
                }
            }
        }
    }
}
