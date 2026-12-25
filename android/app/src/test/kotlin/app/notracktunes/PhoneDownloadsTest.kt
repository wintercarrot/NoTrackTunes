package app.notracktunes

import app.notracktunes.data.Mp4Tags
import app.notracktunes.data.SongNames
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.ByteBuffer

class PhoneDownloadsTest {
    private fun box(type: String, vararg parts: ByteArray): ByteArray {
        val n = 8 + parts.sumOf { it.size }
        return ByteBuffer.allocate(n).putInt(n).put(type.toByteArray(Charsets.ISO_8859_1)).apply { parts.forEach { put(it) } }.array()
    }
    private fun stco(at: Int) = box("moov", box("trak", box("mdia", box("minf", box("stbl",
        box("stco", ByteBuffer.allocate(12).putInt(0).putInt(1).putInt(at).array()))))), box("udta", ByteArray(5)))
    private val sound = "the sound".toByteArray()
    private val tags = Mp4Tags.Tags("Söng", "Band", "LP", "1999-01-02", byteArrayOf(1, 2, 3))

    /** The address in stco must still point at the sound, wherever moov is. */
    private fun check(f: File) {
        val b = f.readBytes(); val s = String(b, Charsets.ISO_8859_1)
        val at = ByteBuffer.wrap(b).getInt(s.indexOf("stco") + 12)
        assertArrayEquals(sound, b.copyOfRange(at, at + sound.size))
        assertEquals(1, Regex("udta").findAll(s).count())   // replaced, not doubled
        assertTrue("\u00a9nam" in s && "covr" in s && String("Söng".toByteArray(), Charsets.ISO_8859_1) in s)
        var p = 0; while (p < b.size) p += ByteBuffer.wrap(b).getInt(p); assertEquals(b.size, p)
    }

    @Test fun tagsKeepTheSoundAddresses() {
        val f = File.createTempFile("tags", ".m4a")
        try {
            val ftyp = box("ftyp", ByteArray(8))
            val moov = stco(0)
            f.writeBytes(ftyp + stco(ftyp.size + moov.size + 8) + box("mdat", sound))   // moov first
            Mp4Tags.write(f, tags); check(f); Mp4Tags.write(f, tags); check(f)
            f.writeBytes(ftyp + box("mdat", sound) + stco(ftyp.size + 8))               // moov last
            Mp4Tags.write(f, tags); check(f)
        } finally { f.delete() }
    }

    @Test fun names() {
        assertEquals("Queen" to "Bohemian Rhapsody", SongNames.fromVideo("Queen – Bohemian Rhapsody (Official Video)", "Queen Official"))
        assertEquals("Queen" to "Innuendo", SongNames.fromVideo("Innuendo", "QueenVEVO"))
        assertEquals("A" to "B (Live)", SongNames.fromVideo("A - B (Live)", "x"))
        val d = SongNames.fromDescription("Provided to YouTube by X\n\nSong · Band\n\nThe LP\n\n℗ 2019 X\n\nReleased on: 2019-10-10")
        assertEquals("The LP", d.album); assertEquals("2019-10-10", d.date)
        assertNull(SongNames.fromDescription("My holiday\nA · B\nC").album)
    }
}
