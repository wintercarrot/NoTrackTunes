package app.notracktunes.ui

import android.net.Uri
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.work.WorkInfo
import app.notracktunes.data.ApiException
import app.notracktunes.data.LocalLibrary
import app.notracktunes.data.PhoneDownloads
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.put

private val DL_FORMATS = linkedMapOf("original" to "Original", "apple" to "For Apple Music", "m4a" to "M4A (AAC)", "mp3" to "MP3")

/** One search result, from the server or found by the phone itself. */
private class Hit(val key: String, val title: String, val artist: String?, val seconds: Double?, val server: JsonObject?, val phone: PhoneDownloads.Found?)

@androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
@Composable
internal fun DownloadsScreen(vm: MainViewModel, onClose: () -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val hasServer = !vm.localOnly
    var toPhone by rememberSaveable { mutableStateOf(!hasServer) }
    val onPhone = toPhone || !hasServer
    var phoneOn by remember { mutableStateOf(PhoneDownloads.enabled(context)) }
    val serverOn = vm.serverFeatures["downloads"] == true
    var providers by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var provider by remember { mutableStateOf<String?>(null) }
    var formats by remember { mutableStateOf<List<String>>(emptyList()) }
    var format by remember { mutableStateOf<String?>(null) }
    var q by rememberSaveable { mutableStateOf("") }
    var results by remember { mutableStateOf<List<Hit>?>(null) }
    var serverJobs by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    val phoneJobs by remember { PhoneDownloads.jobs(context) }.collectAsState(emptyList())
    var busy by remember { mutableStateOf(false) }
    var err by remember { mutableStateOf<String?>(null) }
    var dup by remember { mutableStateOf<Pair<Hit, String>?>(null) }
    var queued by remember { mutableStateOf<Set<String>>(emptySet()) }

    // ---- preview: 30 seconds from about a third into the song ----
    var previewing by remember { mutableStateOf<String?>(null) }
    var previewPlayer by remember { mutableStateOf<ExoPlayer?>(null) }
    var previewJob by remember { mutableStateOf<Job?>(null) }
    fun stopPreview() { previewJob?.cancel(); previewPlayer?.release(); previewPlayer = null; previewing = null }
    DisposableEffect(Unit) { onDispose { stopPreview() } }
    fun preview(h: Hit) {
        if (previewing == h.key) return stopPreview()
        stopPreview()
        previewing = h.key; err = null
        previewJob = scope.launch {
            try {
                val url = if (h.phone != null) PhoneDownloads.previewUrl(h.phone.videoId)
                    else Uri.parse(vm.serverUrl("api/downloads/preview")).buildUpon().appendQueryParameter("provider", h.server.s("provider"))
                        .appendQueryParameter("ref", h.server.s("ref")).build().toString()
                val http = if (h.phone != null) PhoneDownloads.http else vm.http
                val p = ExoPlayer.Builder(context).setMediaSourceFactory(DefaultMediaSourceFactory(OkHttpDataSource.Factory(http)))
                    .setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(), true).build()
                previewPlayer = p
                p.addListener(object : Player.Listener {
                    override fun onPlayerError(error: PlaybackException) { stopPreview(); err = "No preview for this one" }
                })
                p.setMediaItem(MediaItem.fromUri(url), (minOf((h.seconds ?: 0.0) * 0.3, 90.0) * 1000).toLong())
                p.prepare(); p.play()
                delay(33_000)
                stopPreview()
            } catch (e: ApiException) { previewing = null; err = e.message }
        }
    }

    LaunchedEffect(onPhone, serverOn) {
        results = null; err = null; dup = null
        if (onPhone || !serverOn) return@LaunchedEffect
        try {
            providers = vm.raw("GET", "api/downloads/providers").a().mapNotNull { it.o() }
            provider = providers.firstOrNull { it.b("available") == true }?.s("name") ?: providers.firstOrNull()?.s("name")
        } catch (e: ApiException) { err = e.message }
        try {
            val f = vm.raw("GET", "api/downloads/formats").o()
            formats = f?.get("formats").a().mapNotNull { (it as? JsonPrimitive)?.contentOrNull }
            format = f.s("default")
        } catch (_: ApiException) { formats = emptyList() }   // older server
        while (true) {
            try { serverJobs = vm.raw("GET", "api/downloads").a().mapNotNull { it.o() } } catch (_: ApiException) {}
            delay(2000)
        }
    }
    fun search() = scope.launch {
        busy = true; err = null; dup = null; stopPreview()
        try {
            results = if (onPhone) PhoneDownloads.search(q).map { Hit("p" + it.videoId, it.title, it.artist, it.duration.takeIf { d -> d > 0 }?.toDouble(), null, it) }
            else vm.raw("GET", "api/downloads/search", query = mapOf("provider" to (provider ?: return@launch), "q" to q)).a().mapNotNull { it.o() }
                .map { Hit("s" + it.s("ref"), it.s("title") ?: "?", it.s("artist"), it.d("duration"), it, null) }
        } catch (e: ApiException) { err = e.message } finally { busy = false }
    }
    fun submit(h: Hit, force: Boolean) = scope.launch {
        err = null; dup = null
        if (h.phone != null) {
            val same = !force && LocalLibrary.load(context).any {
                it.title.equals(h.title, true) && (h.artist == null || it.artist.equals(h.artist, true))
            }
            if (same) { dup = h to "This song is already on this phone."; return@launch }
            PhoneDownloads.download(context, h.phone); queued = queued + h.key
            return@launch
        }
        try {
            vm.raw("POST", "api/downloads", JsonObject(h.server!! + ("force" to JsonPrimitive(force)) +
                (format?.let { mapOf("format" to JsonPrimitive(it)) } ?: emptyMap())))
            queued = queued + h.key
        } catch (e: ApiException) {
            if (e.code == 409) dup = h to (e.message ?: "Already in your library") else err = e.message
        }
    }

    Column(Modifier.fillMaxSize()) {
        BackTitle("Download music", onBack = onClose)
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp)) {
            if (hasServer) item {
                Hint("Save to")
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilterChip(!onPhone, { toPhone = false }, { Text("Server library") })
                    FilterChip(onPhone, { toPhone = true }, { Text("This phone") })
                }
            }
            if (onPhone && !phoneOn) {
                item {
                    Column(Modifier.padding(vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("Download songs straight to this phone, no server needed. The phone then contacts YouTube: it sees what you search for and your IP address. No account is used. Only download what you have the right to.")
                        Button(onClick = { PhoneDownloads.setEnabled(context, true); phoneOn = true }, Modifier.fillMaxWidth()) { Text("Turn on") }
                    }
                }
                return@LazyColumn
            }
            if (!onPhone && !serverOn) {
                item {
                    Column(Modifier.padding(vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("Downloads are turned off on your server. When on, it sends what you search for (and its IP address) to YouTube. Only download what you have the right to.")
                        Button(enabled = !busy, modifier = Modifier.fillMaxWidth(), onClick = {
                            scope.launch {
                                busy = true; err = null
                                try { vm.setServerFeature("downloads", true) } catch (e: ApiException) { err = e.message } finally { busy = false }
                            }
                        }) { Text("Turn on") }
                        if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                        ErrorText(err)
                    }
                }
                return@LazyColumn
            }
            item {
                if (!onPhone && providers.size > 1) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    providers.forEach { p ->
                        FilterChip(selected = provider == p.s("name"), onClick = { provider = p.s("name"); results = null },
                            label = { Text(p.s("label") ?: p.s("name") ?: "?") }, enabled = p.b("available") != false)
                    }
                }
                OutlinedTextField(q, { q = it }, singleLine = true, placeholder = { Text("Artist and song, e.g. Radiohead Airbag") },
                    keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(imeAction = androidx.compose.ui.text.input.ImeAction.Search),
                    keyboardActions = androidx.compose.foundation.text.KeyboardActions(onSearch = { if (q.isNotBlank() && !busy) search() }),
                    modifier = Modifier.fillMaxWidth().padding(vertical = 8.dp))
                Button(onClick = { search() }, enabled = q.isNotBlank() && !busy && (onPhone || provider != null), modifier = Modifier.fillMaxWidth()) { Text("Search") }
                if (!onPhone && formats.isNotEmpty()) {
                    Hint("File format")
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        formats.forEach { f -> FilterChip(format == f, { format = f }, { Text(DL_FORMATS[f] ?: f) }) }
                    }
                }
                Hint(if (onPhone) "Songs are saved as M4A in Music/NoTrackTunes on this phone, with tags and cover. Searches go from this phone to YouTube."
                    else if (provider == "slskd") "Downloads go to your server's music folder. Soulseek is peer-to-peer: other users see your Soulseek name and IP."
                    else "Downloads go to your server's music folder and appear in the library when done. Searches are sent to YouTube.")
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 8.dp))
                ErrorText(err)
                dup?.let { (h, msg) ->
                    Text(msg, Modifier.padding(top = 8.dp), style = MaterialTheme.typography.bodySmall)
                    Row { TextButton(onClick = { submit(h, true) }) { Text("Download anyway") }; TextButton(onClick = { dup = null }) { Text("Skip") } }
                }
                if (results?.isEmpty() == true) Text("No results.", Modifier.padding(vertical = 12.dp))
            }
            // Running and finished downloads first, so a tap on ⬇ is visibly doing something.
            val count = if (onPhone) phoneJobs.size else serverJobs.size
            if (count > 0) item {
                Row(Modifier.fillMaxWidth().padding(top = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("Downloads", style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
                    TextButton(onClick = {
                        if (onPhone) PhoneDownloads.clearFinished(context)
                        else scope.launch { runCatching { vm.raw("POST", "api/downloads/clear") } }
                    }) { Text("Clear finished") }
                }
            }
            if (onPhone) items(phoneJobs.take(20), key = { it.id.toString() }) { j ->
                JobRow(j.title, when (j.state) {
                    WorkInfo.State.SUCCEEDED -> "✓ On this phone"
                    WorkInfo.State.FAILED -> "✗ " + tr(j.error ?: "failed")
                    WorkInfo.State.CANCELLED -> "Cancelled"
                    WorkInfo.State.RUNNING -> if (j.percent > 0) "${tr("Downloading…")} ${j.percent} %" else "Downloading…"
                    else -> "Waiting…"
                }, null, if (j.state.isFinished) null else ({ PhoneDownloads.cancel(context, j.id) }))
            } else items(serverJobs.take(20), key = { it.i("id") ?: 0 }) { j ->
                val st = j.s("status") ?: ""
                JobRow(j["result"].o().s("title") ?: "?", when (st) {
                    "done" -> "✓ In your library"; "failed" -> "✗ " + (j.s("error") ?: tr("failed"))
                    "running" -> "Downloading…"; "queued" -> "Waiting…"; "cancelled" -> "Cancelled"; else -> st
                }, j.s("note"), if (st != "queued") null else ({
                    scope.launch { try { vm.raw("DELETE", "api/downloads/${j.i("id")}") } catch (e: ApiException) { err = e.message } }
                }))
            }
            if (!results.isNullOrEmpty()) item { Text("Results", Modifier.padding(top = 12.dp), style = MaterialTheme.typography.titleSmall) }
            items(results ?: emptyList(), key = { it.key }) { h ->
                Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    TextButton(onClick = { preview(h) }) { Text(if (previewing == h.key) "⏸" else "▶") }
                    Column(Modifier.weight(1f)) {
                        androidx.compose.material3.Text(h.title, maxLines = 2, overflow = TextOverflow.Ellipsis)   // a song name: never translated
                        Hint(listOfNotNull(h.artist, h.seconds?.let { fmtSec(it) }).joinToString(" · "))
                    }
                    TextButton(onClick = { submit(h, false) }, enabled = h.key !in queued) { Text(if (h.key in queued) "✓" else "⬇") }
                }
                HorizontalDivider()
            }
        }
    }
}

@Composable
private fun JobRow(title: String, status: String, note: String?, onCancel: (() -> Unit)?) {
    Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            androidx.compose.material3.Text(title, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Hint(status)
            if (note != null) Hint(note)
        }
        if (onCancel != null) TextButton(onClick = onCancel) { Text("Cancel") }
    }
}

// ---------------------------------------------------------------- server features

/** key, name, what it does, what leaves the server (null = nothing leaves your network) */
private class Feature(val key: String, val name: String, val what: String, val sends: String?)
private val FEATURES = listOf(
    Feature("downloads", "Downloads", "Search and download music (YouTube, or Soulseek with your own slskd).", "Sends your searches to YouTube."),
    Feature("auto_tag", "Tag downloads automatically", "Adds title, artist, album, year, genre and cover to each new download, if there is a certain match.", "Sends title and artist of each download to MusicBrainz, and gets the cover from the Cover Art Archive."),
    Feature("tagging", "Tagging", "Edit tags and look them up on MusicBrainz, with undo.", "Sends title, artist and album to MusicBrainz when you search."),
    Feature("covers_online", "Find missing covers online", "Looks up covers for albums without one, when you ask for it.", "Sends album and artist to MusicBrainz and the Cover Art Archive."),
    Feature("lyrics_online", "Lyrics from LRCLIB", "Fetches missing lyrics once and saves them next to the song.", "Sends artist, title, album and length to lrclib.net."),
    Feature("podcasts", "Podcasts", "Subscribe to podcasts; episodes are saved on the server.", "Contacts the podcast feeds you add."),
    Feature("recommendations", "Recommendations", "Your ListenBrainz “Created for you” playlists. Needs your username in the server settings.", "Sends your ListenBrainz username."),
    Feature("scrobbling", "Scrobbling", "Sends what you listen to to ListenBrainz. Needs your token in the server settings.", "Sends the songs you play to listenbrainz.org."),
    Feature("uploads", "Uploads from this phone", "Copies songs that are only on the phone to the server.", null),
    Feature("sync", "Sync between computers", "Playlists, queue and play counts, through Syncthing.", null),
    Feature("sonos", "Sonos speakers", "Play on Sonos speakers in your network.", null),
    Feature("multiroom", "Multi-room (Snapcast)", "Play in sync on several speakers with a Snapcast server.", null),
    Feature("watch_folders", "Watch music folders", "New and changed songs show up by themselves.", null),
)

@Composable
internal fun ServerFeaturesScreen(vm: MainViewModel, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf<String?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    Column(Modifier.fillMaxSize()) {
        BackTitle("Server features", onBack = onClose)
        if (busy != null) LinearProgressIndicator(Modifier.fillMaxWidth())
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp)) {
            item { Hint("Everything that uses the internet is off until you turn it on. The server restarts for a few seconds after each change."); ErrorText(err) }
            items(FEATURES.filter { it.key in vm.serverFeatures }, key = { it.key }) { f ->
                Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f).padding(end = 12.dp)) {
                        Text(f.name)
                        Hint(f.what)
                        Hint(f.sends ?: "Stays on your network.")
                    }
                    Switch(vm.serverFeatures[f.key] == true, enabled = busy == null, onCheckedChange = { on ->
                        scope.launch {
                            busy = f.key; err = null
                            try { vm.setServerFeature(f.key, on) } catch (e: ApiException) { err = e.message } finally { busy = null }
                        }
                    })
                }
                HorizontalDivider()
            }
        }
    }
}

// ---------------------------------------------------------------- tag history

@Composable
internal fun TagHistoryScreen(vm: MainViewModel, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    var list by remember { mutableStateOf<List<JsonObject>?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    var force by remember { mutableStateOf<Int?>(null) }
    suspend fun load() { try { list = vm.raw("GET", "api/tagging/history").a().mapNotNull { it.o() } } catch (e: ApiException) { err = e.message } }
    LaunchedEffect(Unit) { load() }
    Column(Modifier.fillMaxSize()) {
        BackTitle("Tag history", onBack = onClose)
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp)) {
            item {
                ErrorText(err)
                if (list?.isEmpty() == true) Text("No tag changes yet.", Modifier.padding(vertical = 24.dp))
            }
            items(list ?: emptyList(), key = { it.i("id") ?: 0 }) { h ->
                val id = h.i("id") ?: 0
                Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        androidx.compose.material3.Text(listOfNotNull(h.s("track_artist"), h.s("track_title")).joinToString(" – "), maxLines = 1, overflow = TextOverflow.Ellipsis)
                        val old = h["old_values"].o()
                        h["new_values"].o()?.keys?.filter { !it.startsWith("musicbrainz_") }?.forEach { k ->
                            Hint("$k: ${old.s(k) ?: "—"} → ${h["new_values"].o().s(k) ?: "—"}")
                        }
                    }
                    if (h.d("reverted_at") != null) Hint("Undone")
                    else TextButton(onClick = {
                        scope.launch {
                            err = null
                            try {
                                vm.raw("POST", "api/tagging/history/$id/revert", buildJsonObject { put("force", force == id) })
                                force = null; load(); vm.refreshAll()
                            } catch (e: ApiException) { err = e.message; if (e.code == 409) force = id }
                        }
                    }) { Text(if (force == id) "Undo anyway" else "Undo") }
                }
                HorizontalDivider()
            }
        }
    }
}

@Composable
internal fun WebTool(vm: MainViewModel, tool: Tool.Web, player: PlayerConnection, onClose: () -> Unit) {
    val settings = vm.serverSettings ?: return
    Column(Modifier.fillMaxSize()) {
        BackTitle(tool.title, onBack = { onClose(); vm.refreshAll() })
        ServerWebPage(vm, settings, player, tool.view, Modifier.fillMaxSize())
    }
}
