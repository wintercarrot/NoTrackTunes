package app.notracktunes.playback

import android.content.Context
import android.net.Uri
import android.net.wifi.WifiManager
import android.webkit.MimeTypeMap
import app.notracktunes.NttApp
import app.notracktunes.data.LivePlayer
import app.notracktunes.data.LiveState
import app.notracktunes.data.LiveCommand
import app.notracktunes.data.NetPolicy
import app.notracktunes.data.Track
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import java.io.BufferedReader
import java.io.File
import java.io.FileInputStream
import java.io.IOException
import java.io.InputStream
import java.io.InputStreamReader
import java.io.OutputStream
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketTimeoutException
import java.net.URL
import java.security.SecureRandom
import java.util.concurrent.Executors

/**
 * Sonos speakers controlled by the phone itself, without the NoTrackTunes server (away from the computer,
 * or no server at all). Only on the local network: the speakers are found with SSDP (a multicast question
 * on this Wi-Fi), controlled over UPnP, and fetch the songs from a small HTTP server on the phone that only
 * answers the speakers it found, with a random link per song. Plays songs stored on the phone (phone files
 * and downloaded copies). Nothing leaves your network.
 */
class SonosDirect(private val app: NttApp) {
    data class Speaker(val uuid: String, val name: String, val ip: String)

    private class Session(val speaker: Speaker, var queue: List<Track>, var index: Int) {
        var paused = true
        var position = 0.0
        var duration = 0.0
        var volume: Double? = null
        var error: String? = null
        var seenPlaying = false
        var loadedAt = 0L
    }

    private val io = Executors.newSingleThreadExecutor { Thread(it, "sonos-direct").apply { isDaemon = true } }
    @Volatile private var speakers: List<Speaker> = emptyList()
    @Volatile private var session: Session? = null
    private val _searching = MutableStateFlow(false)
    val searching: StateFlow<Boolean> = _searching
    private val _message = MutableStateFlow<String?>(null)
    val message: StateFlow<String?> = _message

    init {
        app.live.onDirectCommand = { id, cmd -> io.execute { handle(id, cmd) } }
    }

    // ------------------------------------------------------------------ discovery

    fun search() {
        if (_searching.value) return
        _searching.value = true
        _message.value = null
        Thread({
            try {
                val found = discover()
                // Keep the one we're playing on even if it didn't answer this time.
                val keep = session?.speaker?.takeIf { s -> found.none { it.uuid == s.uuid } }
                speakers = found + listOfNotNull(keep)
                _message.value = if (found.isEmpty()) "No Sonos speakers found on this Wi-Fi." else null
                publish()
            } catch (e: Exception) {
                _message.value = "Search failed: ${e.message ?: e.javaClass.simpleName}"
            } finally {
                _searching.value = false
            }
        }, "sonos-search").start()
    }

    private fun discover(): List<Speaker> {
        val wifi = app.applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager
        val lock = wifi.createMulticastLock("ntt-sonos").apply { setReferenceCounted(false); acquire() }
        val locations = linkedMapOf<String, String>()   // ip -> description URL
        try {
            DatagramSocket().use { sock ->
                sock.soTimeout = 400
                val msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 1\r\n" +
                    "ST: urn:schemas-upnp-org:device:ZonePlayer:1\r\n\r\n").toByteArray()
                val group = InetAddress.getByName("239.255.255.250")
                repeat(3) { sock.send(DatagramPacket(msg, msg.size, group, 1900)) }
                val buf = ByteArray(2048)
                val end = System.currentTimeMillis() + 3000
                while (System.currentTimeMillis() < end) {
                    val pkt = DatagramPacket(buf, buf.size)
                    try { sock.receive(pkt) } catch (_: SocketTimeoutException) { continue }
                    val from = pkt.address.hostAddress ?: continue
                    if (!NetPolicy.isPrivateHost(from)) continue
                    val text = String(pkt.data, 0, pkt.length)
                    val loc = text.lineSequence().firstOrNull { it.startsWith("LOCATION:", ignoreCase = true) }
                        ?.substringAfter(':')?.trim() ?: continue
                    // Only follow a description link that points back at the speaker that answered.
                    val u = runCatching { URL(loc) }.getOrNull() ?: continue
                    if (u.protocol == "http" && u.host == from) locations.putIfAbsent(from, loc)
                }
            }
        } finally {
            lock.release()
        }
        val out = mutableListOf<Speaker>()
        for ((ip, loc) in locations) {
            val xml = runCatching { httpGet(loc) }.getOrNull() ?: continue
            val name = tag(xml, "roomName") ?: continue
            val uuid = tag(xml, "UDN")?.removePrefix("uuid:") ?: ip
            // Stereo pairs / surrounds answer with the same room name: one entry per room.
            if (out.none { it.name == name }) out += Speaker(uuid, name, ip)
        }
        return out.sortedBy { it.name.lowercase() }
    }

    // ------------------------------------------------------------------ playback

    /** Start [tracks] at [index] on the speaker [id] ("direct:<uuid>"). */
    fun play(id: String, tracks: List<Track>, index: Int, positionSec: Double = 0.0) = io.execute {
        val sp = speakers.firstOrNull { "direct:${it.uuid}" == id } ?: return@execute
        session?.takeIf { it.speaker.uuid != sp.uuid }?.let { old -> runCatching { pause(old) } }
        val s = Session(sp, tracks, index.coerceIn(0, (tracks.size - 1).coerceAtLeast(0)))
        session = s
        load(s, positionSec, true)
        startPolling()
    }

    /** Hand the music back to the phone: what was playing on the speaker (stops it there). */
    fun takeBack(id: String): Triple<List<Track>, Int, Double>? {
        val s = session?.takeIf { "direct:${it.speaker.uuid}" == id } ?: return null
        io.execute { runCatching { pause(s) }; publish() }
        return Triple(s.queue, s.index, s.position)
    }

    fun isPlaying(id: String) = session?.let { "direct:${it.speaker.uuid}" == id && !it.paused } == true

    private fun handle(id: String, c: LiveCommand) {
        val s = session?.takeIf { "direct:${it.speaker.uuid}" == id } ?: return
        try {
            when (c.action) {
                "load" -> { s.index = (c.queueIndex ?: s.index).coerceIn(s.queue.indices); load(s, c.position ?: 0.0, c.autoplay) }
                "play" -> resume(s)
                "pause" -> pause(s)
                "toggle" -> if (s.paused) resume(s) else pause(s)
                "next" -> if (s.index + 1 < s.queue.size) { s.index++; load(s, 0.0, !s.paused) }
                "prev" -> { if (s.position <= 3 && s.index > 0) s.index--; load(s, 0.0, !s.paused) }
                "seek" -> { s.position = c.position ?: 0.0; soap(s.speaker.ip, AV, "Seek", "InstanceID" to "0", "Unit" to "REL_TIME", "Target" to hms(s.position)) }
                "volume" -> {
                    val v = (c.volume ?: 0.5).coerceIn(0.0, 1.0)
                    soap(s.speaker.ip, RC, "SetVolume", "InstanceID" to "0", "Channel" to "Master", "DesiredVolume" to Math.round(v * 100).toString())
                    s.volume = v
                }
            }
            s.error = null
        } catch (e: Exception) {
            s.error = e.message ?: e.javaClass.simpleName
        }
        publish()
    }

    private fun resume(s: Session) {
        if (s.loadedAt == 0L) return load(s, s.position, true)
        playRetrying(s.speaker.ip); s.paused = false
    }

    private fun pause(s: Session) {
        soap(s.speaker.ip, AV, "Pause", "InstanceID" to "0"); s.paused = true
    }

    /** Give the speaker the current song (skipping songs that aren't on this phone). */
    private fun load(s: Session, position: Double, play: Boolean) {
        var i = s.index
        var uri: Uri? = null
        while (i < s.queue.size) {
            uri = uriFor(s.queue[i]); if (uri != null) break
            i++
        }
        if (uri == null) {
            s.paused = true
            s.error = "This song isn't on the phone. Without the server, Sonos can only play phone files and downloaded songs."
            return
        }
        s.index = i
        val t = s.queue[i]
        val url = server.link(s.speaker.ip, uri)
        val mime = mimeFor(uri)
        val didl = "<DIDL-Lite xmlns:dc=\"http://purl.org/dc/elements/1.1/\" xmlns:upnp=\"urn:schemas-upnp-org:metadata-1-0/upnp/\" " +
            "xmlns:r=\"urn:schemas-rinconnetworks-com:metadata-1-0/\" xmlns=\"urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/\">" +
            "<item id=\"ntt${t.id}\" parentID=\"ntt\" restricted=\"true\"><dc:title>${esc(t.title ?: "Song")}</dc:title>" +
            "<dc:creator>${esc(t.artist ?: "")}</dc:creator><upnp:album>${esc(t.album ?: "")}</upnp:album>" +
            "<upnp:class>object.item.audioItem.musicTrack</upnp:class><res protocolInfo=\"http-get:*:$mime:*\">${esc(url)}</res></item></DIDL-Lite>"
        soap(s.speaker.ip, AV, "SetAVTransportURI", "InstanceID" to "0", "CurrentURI" to url, "CurrentURIMetaData" to didl)
        s.loadedAt = System.currentTimeMillis(); s.seenPlaying = false
        s.duration = t.duration ?: 0.0
        val start = maxOf(position, t.startTime ?: 0.0)
        s.position = start
        if (start > 1) runCatching { soap(s.speaker.ip, AV, "Seek", "InstanceID" to "0", "Unit" to "REL_TIME", "Target" to hms(start)) }
        if (play) { playRetrying(s.speaker.ip); s.paused = false } else s.paused = true
    }

    private fun playRetrying(ip: String) {
        // Right after SetAVTransportURI the speaker may still be loading and refuse Play for a moment.
        repeat(4) { attempt ->
            try { soap(ip, AV, "Play", "InstanceID" to "0", "Speed" to "1"); return } catch (e: IOException) {
                if (attempt == 3) throw e
                Thread.sleep(500)
            }
        }
    }

    private fun uriFor(t: Track): Uri? = t.localUri?.let(Uri::parse) ?: t.id.takeIf { it > 0 }?.let { app.downloads.uriFor(it) }

    @Volatile private var polling = false
    private fun startPolling() {
        if (polling) return
        polling = true
        Thread({
            while (session != null) {
                Thread.sleep(2000)
                io.execute { poll() }
            }
            polling = false
        }, "sonos-poll").apply { isDaemon = true }.start()
    }

    private fun poll() {
        val s = session ?: return
        try {
            val info = soap(s.speaker.ip, AV, "GetTransportInfo", "InstanceID" to "0")
            val state = tag(info, "CurrentTransportState")
            val pos = soap(s.speaker.ip, AV, "GetPositionInfo", "InstanceID" to "0")
            tag(pos, "RelTime")?.let(::seconds)?.let { s.position = it }
            tag(pos, "TrackDuration")?.let(::seconds)?.takeIf { it > 0 }?.let { s.duration = it }
            if (s.volume == null) runCatching {
                tag(soap(s.speaker.ip, RC, "GetVolume", "InstanceID" to "0", "Channel" to "Master"), "CurrentVolume")
                    ?.toDoubleOrNull()?.let { s.volume = it / 100 }
            }
            val stop = s.queue.getOrNull(s.index)?.stopTime
            when {
                state == "PLAYING" -> { s.seenPlaying = true; s.paused = false }
                state == "PAUSED_PLAYBACK" -> s.paused = true
            }
            val ended = (state == "STOPPED" && s.seenPlaying && !s.paused) || (stop != null && !s.paused && s.position >= stop)
            if (ended) {
                if (s.index + 1 < s.queue.size) { s.index++; load(s, 0.0, true) } else { s.paused = true; runCatching { pause(s) } }
            }
        } catch (e: Exception) {
            s.error = "Speaker not answering: ${e.message ?: e.javaClass.simpleName}"
        }
        publish()
    }

    private fun publish() {
        val s = session
        val now = System.currentTimeMillis() / 1000.0
        app.live.setDirect(speakers.map { sp ->
            val st = if (s != null && s.speaker.uuid == sp.uuid) {
                val t = s.queue.getOrNull(s.index)
                LiveState(trackId = t?.id?.takeIf { it > 0 && t.localUri == null }, title = t?.title, artist = t?.artist,
                    position = s.position, duration = s.duration, paused = s.paused, updated = now, volume = s.volume, error = s.error)
            } else LiveState(updated = now)
            LivePlayer("direct:${sp.uuid}", sp.name, "sonos", st)
        })
    }

    // ------------------------------------------------------------------ UPnP helpers

    private fun soap(ip: String, service: String, action: String, vararg args: Pair<String, String>): String {
        if (!NetPolicy.isPrivateHost(ip)) throw IOException("Not a local address")
        val path = if (service == RC) "/MediaRenderer/RenderingControl/Control" else "/MediaRenderer/AVTransport/Control"
        val body = "<?xml version=\"1.0\" encoding=\"utf-8\"?><s:Envelope xmlns:s=\"http://schemas.xmlsoap.org/soap/envelope/\" " +
            "s:encodingStyle=\"http://schemas.xmlsoap.org/soap/encoding/\"><s:Body><u:$action xmlns:u=\"urn:schemas-upnp-org:service:$service:1\">" +
            args.joinToString("") { (k, v) -> "<$k>${esc(v)}</$k>" } + "</u:$action></s:Body></s:Envelope>"
        val c = URL("http://$ip:1400$path").openConnection() as HttpURLConnection
        try {
            c.connectTimeout = 3000; c.readTimeout = 8000; c.requestMethod = "POST"; c.doOutput = true
            c.setRequestProperty("Content-Type", "text/xml; charset=\"utf-8\"")
            c.setRequestProperty("SOAPACTION", "\"urn:schemas-upnp-org:service:$service:1#$action\"")
            c.outputStream.use { it.write(body.toByteArray()) }
            val code = c.responseCode
            val text = (if (code < 400) c.inputStream else c.errorStream)?.use { it.readBytes().decodeToString().take(200_000) } ?: ""
            if (code != 200) {
                val err = tag(text, "errorCode")
                throw IOException(when (err) {
                    "714" -> "The speaker can't play this file format"
                    "800" -> "This speaker is grouped: pick the group's main speaker"
                    "701" -> "The speaker is still loading"
                    else -> "Sonos refused $action (${err ?: "HTTP $code"})"
                })
            }
            return text
        } finally { c.disconnect() }
    }

    private fun httpGet(url: String): String {
        val c = URL(url).openConnection() as HttpURLConnection
        try {
            c.connectTimeout = 3000; c.readTimeout = 4000
            return c.inputStream.use { it.readBytes().decodeToString().take(200_000) }
        } finally { c.disconnect() }
    }

    // ------------------------------------------------------------------ file server for the speakers

    private val server by lazy { FileServer(app) { ip -> speakers.any { it.ip == ip } } }

    private class FileServer(private val ctx: Context, private val allowed: (String) -> Boolean) {
        private val links = object : LinkedHashMap<String, Uri>() {
            override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Uri>?) = size > 20
        }
        private val rnd = SecureRandom()
        private val socket = ServerSocket(0, 16).also { ss ->
            Thread({ while (!ss.isClosed) { val s = runCatching { ss.accept() }.getOrNull() ?: continue; Thread { serve(s) }.start() } },
                "sonos-files").apply { isDaemon = true }.start()
        }

        /** A link the speaker at [speakerIp] can use to fetch [uri] from this phone. */
        fun link(speakerIp: String, uri: Uri): String {
            val token = ByteArray(16).also(rnd::nextBytes).joinToString("") { "%02x".format(it) }
            synchronized(links) { links[token] = uri }
            val me = DatagramSocket().use { it.connect(InetAddress.getByName(speakerIp), 1400); it.localAddress.hostAddress }
            val ext = extFor(ctx, uri)
            return "http://$me:${socket.localPort}/t/$token${if (ext != null) ".$ext" else ""}"
        }

        private fun serve(sock: Socket) = sock.use { s ->
            runCatching {
                s.soTimeout = 15_000
                val peer = s.inetAddress.hostAddress ?: return@runCatching
                val reader = BufferedReader(InputStreamReader(s.getInputStream(), Charsets.ISO_8859_1))
                val first = reader.readLine() ?: return@runCatching
                val headers = generateSequence { reader.readLine()?.takeIf { it.isNotEmpty() } }.take(100).toList()
                val out = s.getOutputStream()
                val parts = first.split(" ")
                val method = parts.getOrNull(0)
                val token = parts.getOrNull(1)?.removePrefix("/t/")?.substringBefore('.')
                val uri = token?.let { synchronized(links) { links[it] } }
                if (!allowed(peer) || uri == null || (method != "GET" && method != "HEAD")) return@runCatching status(out, "404 Not Found")
                val (input, length) = open(uri) ?: return@runCatching status(out, "404 Not Found")
                input.use {
                    var start = 0L; var end = length - 1
                    val range = headers.firstOrNull { it.startsWith("Range:", true) }?.substringAfter('=')?.trim()
                    if (range != null && length > 0) {
                        val a = range.substringBefore('-').toLongOrNull(); val b = range.substringAfter('-').toLongOrNull()
                        if (a != null) { start = a; if (b != null) end = minOf(b, length - 1) } else if (b != null) start = length - b
                        if (start !in 0..end) return@runCatching status(out, "416 Range Not Satisfiable")
                    }
                    val n = end - start + 1
                    val head = StringBuilder(if (range != null) "HTTP/1.1 206 Partial Content\r\n" else "HTTP/1.1 200 OK\r\n")
                        .append("Content-Type: ${mimeFor(ctx, uri)}\r\nContent-Length: $n\r\nAccept-Ranges: bytes\r\nConnection: close\r\n")
                    if (range != null) head.append("Content-Range: bytes $start-$end/$length\r\n")
                    out.write(head.append("\r\n").toString().toByteArray())
                    if (method == "GET") {
                        var skip = start; while (skip > 0) { val k = it.skip(skip); if (k <= 0) break; skip -= k }
                        copy(it, out, n)
                    }
                    out.flush()
                }
            }
        }

        private fun open(uri: Uri): Pair<InputStream, Long>? = runCatching {
            if (uri.scheme == "file") File(uri.path!!).let { FileInputStream(it) to it.length() }
            else ctx.contentResolver.openAssetFileDescriptor(uri, "r")!!.let { afd ->
                val len = afd.length.takeIf { it >= 0 } ?: afd.parcelFileDescriptor.statSize
                afd.createInputStream() to len
            }
        }.getOrNull()

        private fun copy(input: InputStream, out: OutputStream, n: Long) {
            val buf = ByteArray(64 * 1024); var left = n
            while (left > 0) { val r = input.read(buf, 0, minOf(buf.size.toLong(), left).toInt()); if (r < 0) break; out.write(buf, 0, r); left -= r }
        }

        private fun status(out: OutputStream, s: String) {
            out.write("HTTP/1.1 $s\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".toByteArray()); out.flush()
        }
    }

    private fun mimeFor(uri: Uri) = mimeFor(app, uri)

    companion object {
        private const val AV = "AVTransport"
        private const val RC = "RenderingControl"

        fun extFor(ctx: Context, uri: Uri): String? =
            (if (uri.scheme == "file") uri.lastPathSegment?.substringAfterLast('.', "")
             else ctx.contentResolver.getType(uri)?.let { MimeTypeMap.getSingleton().getExtensionFromMimeType(it) })
                ?.lowercase()?.takeIf { it.matches(Regex("[a-z0-9]{1,5}")) }

        fun mimeFor(ctx: Context, uri: Uri): String =
            (if (uri.scheme == "file") null else ctx.contentResolver.getType(uri))
                ?: extFor(ctx, uri)?.let { MimeTypeMap.getSingleton().getMimeTypeFromExtension(it) } ?: "audio/mpeg"

        fun esc(s: String) = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;").replace("'", "&apos;")
        fun tag(xml: String, name: String): String? =
            Regex("<(?:\\w+:)?$name>([^<]*)</(?:\\w+:)?$name>").find(xml)?.groupValues?.get(1)
                ?.replace("&lt;", "<")?.replace("&gt;", ">")?.replace("&quot;", "\"")?.replace("&apos;", "'")?.replace("&amp;", "&")
        fun hms(sec: Double): String { val t = sec.toLong(); return "%d:%02d:%02d".format(t / 3600, t / 60 % 60, t % 60) }
        fun seconds(h: String): Double? = h.split(":").takeIf { it.size == 3 }?.let { p ->
            val n = p.map { it.toDoubleOrNull() ?: return null }; n[0] * 3600 + n[1] * 60 + n[2]
        }
    }
}
