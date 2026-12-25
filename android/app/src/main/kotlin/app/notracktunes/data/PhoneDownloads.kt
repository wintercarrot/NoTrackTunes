package app.notracktunes.data

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.ContentValues
import android.content.Context
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import android.media.MediaMuxer
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import androidx.core.app.NotificationCompat
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ForegroundInfo
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
import androidx.work.WorkInfo
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import app.notracktunes.R
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.RequestBody.Companion.toRequestBody
import org.schabi.newpipe.extractor.NewPipe
import org.schabi.newpipe.extractor.ServiceList
import org.schabi.newpipe.extractor.downloader.Downloader
import org.schabi.newpipe.extractor.downloader.Request
import org.schabi.newpipe.extractor.downloader.Response
import org.schabi.newpipe.extractor.stream.DeliveryMethod
import org.schabi.newpipe.extractor.stream.StreamInfo
import org.schabi.newpipe.extractor.stream.StreamInfoItem
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.io.OutputStream
import java.nio.ByteBuffer
import java.util.UUID
import java.util.concurrent.TimeUnit

/**
 * Search and download music on the phone itself, without a server (off until turned on in the download screen).
 * NewPipeExtractor reads YouTube's public pages: no Google account, no Google services, no cookies kept.
 * Songs are saved as M4A (YouTube's own AAC, not re-encoded) with title, artist, album and cover.
 */
object PhoneDownloads {
    data class Found(val videoId: String, val title: String, val artist: String?, val duration: Long, val cover: String?)
    data class Job(val id: UUID, val title: String, val state: WorkInfo.State, val percent: Int, val error: String?)

    private const val TAG = "phone-download"
    private val VIDEO_ID = Regex("[A-Za-z0-9_-]{11}")
    private const val AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0"

    fun enabled(c: Context) = c.getSharedPreferences("phone_downloads", Context.MODE_PRIVATE).getBoolean("on", false)
    fun setEnabled(c: Context, on: Boolean) =
        c.getSharedPreferences("phone_downloads", Context.MODE_PRIVATE).edit().putBoolean("on", on).apply()

    /** Its own client: nothing about your server (token, certificate) is ever near these requests. */
    val http: OkHttpClient by lazy {
        OkHttpClient.Builder().connectTimeout(15, TimeUnit.SECONDS).readTimeout(30, TimeUnit.SECONDS)
            // YouTube's audio addresses only work from the IP address that asked for them. Phones often have IPv4 and
            // IPv6 at once and would use either one per host: stay on one kind.
            .dns { host -> okhttp3.Dns.SYSTEM.lookup(host).let { all -> all.filterIsInstance<java.net.Inet4Address>().ifEmpty { all } } }
            .addInterceptor { chain ->
                if (!chain.request().url.isHttps) throw IOException("Only https is used for downloads")
                chain.proceed(chain.request())
            }.build()
    }

    private val youtube by lazy {
        NewPipe.init(object : Downloader() {
            override fun execute(request: Request): Response {
                val b = okhttp3.Request.Builder().url(request.url())
                    .method(request.httpMethod(), request.dataToSend()?.toRequestBody()).header("User-Agent", AGENT)
                request.headers().forEach { (k, vs) -> b.removeHeader(k); vs.forEach { b.addHeader(k, it) } }
                http.newCall(b.build()).execute().use {
                    return Response(it.code, it.message, it.headers.toMultimap(), it.body.string(), it.request.url.toString())
                }
            }
        })
        ServiceList.YouTube
    }

    private fun message(e: Exception): String = when (e) {
        is IOException -> "No connection to YouTube. Check your internet connection."
        else -> "YouTube didn't answer as expected. Try again later; if it keeps failing, update the app."
    }

    /** Songs from YouTube Music first (clean titles), then ordinary videos. */
    suspend fun search(q: String): List<Found> = withContext(Dispatchers.IO) {
        fun find(filter: String, max: Int): List<Found> {
            val e = youtube.getSearchExtractor(q.trim().take(200), listOf(filter), "")
            e.fetchPage()
            return e.initialPage.items.filterIsInstance<StreamInfoItem>().take(max).mapNotNull { i ->
                val id = i.url.substringAfter("v=", "").substringBefore('&').takeIf { VIDEO_ID.matches(it) } ?: return@mapNotNull null
                val (artist, title) = if (filter == "videos") SongNames.fromVideo(i.name, i.uploaderName) else i.uploaderName to i.name
                Found(id, title, artist, i.duration, i.thumbnails.maxByOrNull { it.height }?.url)
            }
        }
        coroutineScope {
            val songs = async { runCatching { find("music_songs", 20) } }
            val videos = async { runCatching { find("videos", 10) } }
            val a = songs.await(); val b = videos.await()
            if (a.isFailure && b.isFailure) throw ApiException(message(a.exceptionOrNull() as? Exception ?: IOException()))
            (a.getOrDefault(emptyList()) + b.getOrDefault(emptyList())).distinctBy { it.videoId }
        }
    }

    private fun info(videoId: String): StreamInfo {
        require(VIDEO_ID.matches(videoId))
        return StreamInfo.getInfo(youtube, "https://www.youtube.com/watch?v=$videoId")
    }

    private fun audioUrl(i: StreamInfo): String? = i.audioStreams
        .filter { it.format == org.schabi.newpipe.extractor.MediaFormat.M4A && it.isUrl && it.deliveryMethod == DeliveryMethod.PROGRESSIVE_HTTP }
        .maxByOrNull { it.averageBitrate }?.content

    /** Address for listening before downloading. */
    suspend fun previewUrl(videoId: String): String = withContext(Dispatchers.IO) {
        try { audioUrl(info(videoId)) } catch (e: Exception) { throw ApiException(message(e)) }
            ?: throw ApiException("No preview for this one")
    }

    fun download(c: Context, f: Found) {
        val req = OneTimeWorkRequestBuilder<PhoneDownloadWorker>()
            .setInputData(workDataOf("id" to f.videoId, "title" to f.title, "artist" to f.artist, "cover" to f.cover))
            .addTag(TAG).addTag("title:${f.title}").addTag("at:${System.currentTimeMillis()}")
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.LINEAR, 15, TimeUnit.SECONDS)
            .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)
            .build()
        WorkManager.getInstance(c).enqueue(req)
    }

    fun jobs(c: Context): Flow<List<Job>> = WorkManager.getInstance(c).getWorkInfosByTagFlow(TAG).map { list ->
        fun WorkInfo.tag(p: String) = tags.firstOrNull { it.startsWith(p) }?.removePrefix(p)
        list.sortedByDescending { it.tag("at:")?.toLongOrNull() ?: 0 }.map {
            Job(it.id, it.tag("title:") ?: "?", it.state, it.progress.getInt("percent", 0), it.outputData.getString("error"))
        }
    }
    fun cancel(c: Context, id: UUID) { WorkManager.getInstance(c).cancelWorkById(id) }
    fun clearFinished(c: Context) { WorkManager.getInstance(c).pruneWork() }

    // ---- the work itself (called by the worker) ----

    internal suspend fun fetch(c: Context, videoId: String, title: String, artist: String?, cover: String?, onPercent: suspend (Int) -> Unit) {
        val dir = File(c.cacheDir, "phone-download-$videoId").apply { deleteRecursively(); mkdirs() }
        try {
            val raw = File(dir, "raw"); val out = File(dir, "song.m4a")
            var i = info(videoId)
            fun url() = audioUrl(i) ?: throw ApiException("No M4A version of this song on YouTube")
            try { load(url(), raw, onPercent) } catch (e: Refused) {
                i = info(videoId)   // a fresh address usually helps
                load(url(), raw, onPercent)
            }
            remux(raw, out)
            val about = SongNames.fromDescription(androidx.core.text.HtmlCompat.fromHtml(i.description?.content ?: "", 0).toString())
            Mp4Tags.write(out, Mp4Tags.Tags(title, artist, about.album, about.date, runCatching { cover?.let(::jpeg) }.getOrNull()))
            currentCoroutineContext().ensureActive()
            MusicFolder.save(c, artist, about.album, "${MusicFolder.safe(title, videoId)}.m4a") { o -> out.inputStream().use { it.copyTo(o) } }
                ?: throw ApiException("Couldn't save the song on this phone")
        } finally { dir.deleteRecursively() }
    }

    private class Refused : Exception()

    fun userMessage(e: Exception): String = when (e) {
        is Refused -> "YouTube refused this download. Try again later."
        is ApiException -> e.message ?: message(e)
        else -> message(e)
    }

    /** In pieces: YouTube slows down or refuses one long request. */
    private suspend fun load(url: String, to: File, onPercent: suspend (Int) -> Unit) {
        val piece = 2L * 1024 * 1024
        var at = 0L; var total = -1L
        to.outputStream().use { out ->
            while (total < 0 || at < total) {
                currentCoroutineContext().ensureActive()
                val req = okhttp3.Request.Builder().url(url).header("User-Agent", AGENT).header("Range", "bytes=$at-${at + piece - 1}").build()
                http.newCall(req).execute().use { r ->
                    if (r.code == 403) throw Refused()
                    if (r.code != 206) throw IOException("HTTP ${r.code}")
                    total = r.header("Content-Range")?.substringAfter('/')?.toLongOrNull() ?: throw IOException("No size")
                    if (total > 1024L * 1024 * 1024) throw ApiException("This file is too large")
                    val n = r.body.byteStream().copyTo(out)
                    if (n == 0L) throw IOException("Empty answer")
                    at += n
                }
                onPercent((at * 100 / total).toInt())
            }
        }
    }

    /** YouTube's streaming file → an ordinary .m4a that every player can seek in. The audio isn't changed. */
    private fun remux(from: File, to: File) {
        val ex = MediaExtractor()
        try {
            ex.setDataSource(from.path)
            val track = (0 until ex.trackCount).firstOrNull { ex.getTrackFormat(it).getString(MediaFormat.KEY_MIME)?.startsWith("audio/") == true }
                ?: throw ApiException("The downloaded file has no sound")
            ex.selectTrack(track)
            val mux = MediaMuxer(to.path, MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4)
            try {
                val t = mux.addTrack(ex.getTrackFormat(track))
                mux.start()
                val buf = ByteBuffer.allocate(256 * 1024); val meta = MediaCodec.BufferInfo()
                while (true) {
                    val n = ex.readSampleData(buf, 0)
                    if (n < 0) break
                    meta.set(0, n, ex.sampleTime, MediaCodec.BUFFER_FLAG_KEY_FRAME)
                    mux.writeSampleData(t, buf, meta)
                    ex.advance()
                }
                mux.stop()
            } finally { mux.release() }
        } finally { ex.release() }
    }

    /** Square cover as JPEG. */
    private fun jpeg(url: String): ByteArray? {
        val big = url.replace(Regex("=w\\d+-h\\d+"), "=w600-h600")   // YouTube Music covers come in any size
        val data = http.newCall(okhttp3.Request.Builder().url(big).build()).execute().use { r ->
            if (!r.isSuccessful || r.body.contentLength() > 5_000_000) return null
            r.body.bytes()
        }
        val bmp = BitmapFactory.decodeByteArray(data, 0, data.size) ?: return null
        val side = minOf(bmp.width, bmp.height)
        val square = Bitmap.createBitmap(bmp, (bmp.width - side) / 2, (bmp.height - side) / 2, side, side)
        return ByteArrayOutputStream().also { square.compress(Bitmap.CompressFormat.JPEG, 90, it) }.toByteArray()
    }
}

/** Title, artist and album from what YouTube shows. */
object SongNames {
    class About(val album: String?, val date: String?)

    /** "Queen - Bohemian Rhapsody (Official Video)" by "QueenVEVO" → Queen, Bohemian Rhapsody. */
    fun fromVideo(name: String, uploader: String?): Pair<String?, String> {
        val clean = name.replace(Regex("""\s*[(\[][^)\]]*\b(official|video|audio|lyrics?|visuali[sz]er|hd|hq|4k|mv)\b[^)\]]*[)\]]""", RegexOption.IGNORE_CASE), "").trim().ifEmpty { name }
        val parts = clean.split(Regex("""\s+[-–—]\s+"""), limit = 2)
        if (parts.size == 2 && parts.all { it.isNotBlank() }) return parts[0].trim() to parts[1].trim()
        return uploader?.replace(Regex("""\s*-\s*Topic$|VEVO$"""), "")?.trim()?.ifEmpty { null } to clean
    }

    /** Official uploads: "Provided to YouTube by …", then "Title · Artist", then the album. */
    fun fromDescription(text: String): About {
        val lines = text.lines().map { it.trim() }.filter { it.isNotEmpty() }
        if (lines.size < 3 || !lines[0].startsWith("Provided to YouTube by") || " · " !in lines[1]) return About(null, null)
        val album = lines[2].takeIf { !it.startsWith("℗") && !it.startsWith("Released on") }
        val date = lines.firstNotNullOfOrNull { Regex("""Released on: (\d{4}-\d{2}-\d{2})""").matchEntire(it)?.groupValues?.get(1) }
        return About(album?.take(200), date)
    }
}

/** Music/NoTrackTunes/<Artist>/<Album>/ on the phone, visible to every music app. */
object MusicFolder {
    fun safe(s: String?, fallback: String) =
        (s ?: fallback).replace(Regex("""[\\/:*?"<>|\u0000-\u001f]"""), "_").trim().trimStart('.').take(80).ifEmpty { fallback }

    /** Saves a new file (never a half one); returns where it is, or null if Android refused. */
    fun save(context: Context, artist: String?, album: String?, name: String, write: (OutputStream) -> Unit): Uri? {
        val folder = "${safe(artist, "Unknown artist")}/${safe(album, "Unknown album")}"
        if (Build.VERSION.SDK_INT >= 29) {
            val resolver = context.contentResolver
            val values = ContentValues().apply {
                put(MediaStore.Audio.Media.DISPLAY_NAME, name)
                put(MediaStore.Audio.Media.RELATIVE_PATH, "${Environment.DIRECTORY_MUSIC}/NoTrackTunes/$folder")
                put(MediaStore.Audio.Media.IS_PENDING, 1)
            }
            val uri = resolver.insert(MediaStore.Audio.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY), values) ?: return null
            try {
                resolver.openOutputStream(uri)!!.use(write)
                resolver.update(uri, ContentValues().apply { put(MediaStore.Audio.Media.IS_PENDING, 0) }, null, null)
            } catch (e: Exception) {
                resolver.delete(uri, null, null); throw e
            }
            return uri
        }
        // Android 8/9: app-specific music folder (no storage permission needed).
        val dir = File(context.getExternalFilesDir(Environment.DIRECTORY_MUSIC), folder).apply { mkdirs() }
        val f = File(dir, name); val part = File(dir, "$name.part")
        try { part.outputStream().use(write); part.renameTo(f) } finally { part.delete() }
        android.media.MediaScannerConnection.scanFile(context, arrayOf(f.path), null, null)
        return Uri.fromFile(f)
    }
}

/** Downloads one song from YouTube to the phone; one at a time, keeps going when the app is closed. */
class PhoneDownloadWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun getForegroundInfo(): ForegroundInfo {
        val nm = applicationContext.getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(DownloadWorker.CHANNEL) == null)
            nm.createNotificationChannel(NotificationChannel(DownloadWorker.CHANNEL, "Downloads", NotificationManager.IMPORTANCE_LOW))
        val n = NotificationCompat.Builder(applicationContext, DownloadWorker.CHANNEL).setSmallIcon(R.drawable.ic_stat_download)
            .setContentTitle("Downloading music").setContentText(inputData.getString("title") ?: "")
            .setProgress(0, 0, true).setOngoing(true).setSilent(true).build()
        return if (Build.VERSION.SDK_INT >= 29) ForegroundInfo(NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
               else ForegroundInfo(NOTIF_ID, n)
    }

    override suspend fun doWork(): Result = oneAtATime.withLock {
        withContext(Dispatchers.IO) {
            runCatching { setForeground(getForegroundInfo()) }
            try {
                PhoneDownloads.fetch(applicationContext, inputData.getString("id")!!, inputData.getString("title")!!,
                    inputData.getString("artist"), inputData.getString("cover")) { setProgress(workDataOf("percent" to it)) }
                Result.success()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                android.util.Log.w("PhoneDownload", e)
                if (e is IOException && runAttemptCount < 3) Result.retry()
                else Result.failure(workDataOf("error" to PhoneDownloads.userMessage(e)))
            }
        }
    }

    companion object {
        private val oneAtATime = Mutex()
        const val NOTIF_ID = 2002
    }
}
