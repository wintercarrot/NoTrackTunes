package app.notracktunes.data

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.ContentUris
import android.content.Context
import android.content.pm.ServiceInfo
import android.net.Uri
import android.os.Build
import android.provider.MediaStore
import androidx.core.app.NotificationCompat
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.ForegroundInfo
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import app.notracktunes.NttApp
import app.notracktunes.R
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody
import okio.BufferedSink
import okio.source
import java.io.File
import java.util.concurrent.TimeUnit

/**
 * Two-way sync from the phone: what happens on the phone while the server is unreachable (plays of
 * downloaded songs, playlist edits) is kept here and sent when the server is back. Playlist edits are
 * merged on the server (base → new applied to the current list), so changes made elsewhere survive.
 * Also: uploading songs that only exist on the phone (if the server allows uploads).
 */
class Outbox(private val context: Context) {
    @Serializable data class Play(val trackId: Int, val at: Double)
    @Serializable data class Edit(val playlistId: Int, val base: List<Int>, val new: List<Int>)
    @Serializable data class Append(val playlistId: Int, val ids: List<Int>)
    @Serializable data class State(val plays: List<Play> = emptyList(), val edits: List<Edit> = emptyList(),
                                   val appends: List<Append> = emptyList(), val uploads: List<Long> = emptyList(),
                                   val uploadTotal: Int = 0, val uploaded: Int = 0, val skipped: Int = 0)

    private val file = File(context.filesDir, "outbox.json")
    private val lock = Any()
    private val _state = MutableStateFlow(load())
    val state: StateFlow<State> = _state

    private fun load(): State = runCatching { json.decodeFromString(State.serializer(), file.readText()) }.getOrDefault(State())

    private fun update(f: (State) -> State) = synchronized(lock) {
        val s = f(_state.value)
        val tmp = File(file.path + ".tmp")
        tmp.writeText(json.encodeToString(State.serializer(), s))
        tmp.renameTo(file)
        _state.value = s
    }

    val pending get() = state.value.let { it.plays.size + it.edits.size + it.appends.size }

    fun addPlay(trackId: Int, at: Double) { update { it.copy(plays = (it.plays + Play(trackId, at)).takeLast(5000)) }; schedule() }
    fun addEdit(playlistId: Int, base: List<Int>, new: List<Int>) {
        update { s ->
            // Several offline edits of one playlist collapse into one (oldest base, newest result).
            val prev = s.edits.firstOrNull { it.playlistId == playlistId }
            s.copy(edits = s.edits.filter { it.playlistId != playlistId } + Edit(playlistId, prev?.base ?: base, new))
        }
        schedule()
    }
    fun addAppend(playlistId: Int, ids: List<Int>) { update { it.copy(appends = it.appends + Append(playlistId, ids)) }; schedule() }

    fun upload(mediaStoreIds: List<Long>) {
        update { s ->
            val add = mediaStoreIds.filter { it !in s.uploads }
            val fresh = s.uploads.isEmpty()
            s.copy(uploads = s.uploads + add, uploadTotal = (if (fresh) 0 else s.uploadTotal) + add.size,
                uploaded = if (fresh) 0 else s.uploaded, skipped = if (fresh) 0 else s.skipped)
        }
        schedule(uploads = true)
    }
    fun cancelUploads() = update { it.copy(uploads = emptyList(), uploadTotal = 0, uploaded = 0, skipped = 0) }

    fun schedule(uploads: Boolean = false) {
        val req = OneTimeWorkRequestBuilder<OutboxWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(WORK, if (uploads) ExistingWorkPolicy.APPEND_OR_REPLACE else ExistingWorkPolicy.KEEP, req)
    }

    /** Send everything; returns false if the server couldn't be reached (try again later). */
    suspend fun flush(api: Api, progress: (String, Int, Int) -> Unit = { _, _, _ -> }): Boolean = withContext(Dispatchers.IO) {
        try {
            for (p in state.value.plays.toList()) {
                try { api.recordPlay(p.trackId, p.at) } catch (e: ApiException) { if (e.code == 0) throw e }
                update { s -> s.copy(plays = s.plays - p) }
            }
            for (e in state.value.edits.toList()) {
                try { api.mergePlaylist(e.playlistId, e.base, e.new) } catch (x: ApiException) { if (x.code == 0) throw x }
                update { s -> s.copy(edits = s.edits - e) }
            }
            for (a in state.value.appends.toList()) {
                try { api.addToPlaylist(a.playlistId, a.ids) } catch (x: ApiException) { if (x.code == 0) throw x }
                update { s -> s.copy(appends = s.appends - a) }
            }
            for (id in state.value.uploads.toList()) {
                val s0 = state.value
                progress("Uploading", s0.uploaded + s0.skipped, s0.uploadTotal)
                val dup = try { uploadOne(api, id) } catch (x: ApiException) {
                    if (x.code == 0) throw x
                    if (x.code == 404) { cancelUploads(); break }  // uploads turned off on the server
                    true
                }
                update { s -> s.copy(uploads = s.uploads - id, uploaded = s.uploaded + if (dup) 0 else 1, skipped = s.skipped + if (dup) 1 else 0) }
            }
            true
        } catch (e: ApiException) {
            false
        }
    }

    /** Returns true if skipped (already on the server, or not uploadable). */
    private suspend fun uploadOne(api: Api, id: Long): Boolean {
        val uri = ContentUris.withAppendedId(MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, id)
        val proj = buildList { add(MediaStore.Audio.Media.DISPLAY_NAME); add(MediaStore.Audio.Media.SIZE)
            if (Build.VERSION.SDK_INT >= 29) add(MediaStore.Audio.Media.RELATIVE_PATH) }.toTypedArray()
        val (name, size, rel) = context.contentResolver.query(uri, proj, null, null, null)?.use { c ->
            if (!c.moveToFirst()) null else Triple(c.getString(0), c.getLong(1), if (proj.size > 2) c.getString(2) else null)
        } ?: return true
        if (rel?.startsWith("Music/NoTrackTunes") == true) return true  // copies downloaded from the server
        val body = object : RequestBody() {
            override fun contentType() = "application/octet-stream".toMediaType()
            override fun contentLength() = size
            override fun writeTo(sink: BufferedSink) {
                context.contentResolver.openInputStream(uri)?.use { sink.writeAll(it.source()) } ?: throw java.io.IOException("File is gone")
            }
        }
        return api.upload(name ?: "song", body).duplicate
    }

    companion object { const val WORK = "outbox" }
}

class OutboxWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    private fun info(done: Int, total: Int): ForegroundInfo {
        val nm = applicationContext.getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 26 && nm.getNotificationChannel(CHANNEL) == null)
            nm.createNotificationChannel(NotificationChannel(CHANNEL, "Uploads", NotificationManager.IMPORTANCE_LOW))
        val n = NotificationCompat.Builder(applicationContext, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_download)
            .setContentTitle(if (total > 0) "Uploading ${done + 1} of $total to your library" else "Syncing with your server")
            .setProgress(total, done, total == 0).setOngoing(true).setSilent(true).build()
        return if (Build.VERSION.SDK_INT >= 29) ForegroundInfo(NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
               else ForegroundInfo(NOTIF_ID, n)
    }

    override suspend fun getForegroundInfo() = info(0, 0)

    override suspend fun doWork(): Result {
        val app = applicationContext as NttApp
        val api = app.awaitApi() ?: return Result.failure()
        if (app.outbox.state.value.uploads.isNotEmpty()) runCatching { setForeground(info(0, 0)) }
        val ok = app.outbox.flush(api) { _, done, total -> runCatching { setForegroundAsync(info(done, total)) } }
        return if (ok) Result.success() else Result.retry()
    }

    companion object { const val CHANNEL = "uploads"; const val NOTIF_ID = 2002 }
}
