package app.notracktunes.ui

import android.net.Uri
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.notracktunes.data.ApiException
import app.notracktunes.data.Track
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put

/** Full-screen tools that used to live only in the web interface. */
sealed interface Tool {
    data object Downloads : Tool
    data object Import : Tool
    data object Duplicates : Tool
    data class Tags(val track: Track) : Tool
    data class SmartEdit(val id: Int?) : Tool
    data object Insights : Tool
    data object Sound : Tool
    data object Podcasts : Tool
    data object Favourites : Tool
    data object Continue : Tool
}

// ---- tiny JSON helpers (tool screens talk to the API untyped) ----
private fun JsonElement?.o(): JsonObject? = this as? JsonObject
private fun JsonElement?.a(): List<JsonElement> = (this as? JsonArray) ?: emptyList()
private fun JsonObject?.s(k: String): String? = (this?.get(k) as? JsonPrimitive)?.takeIf { it !is JsonNull }?.contentOrNull
private fun JsonObject?.i(k: String): Int? = (this?.get(k) as? JsonPrimitive)?.intOrNull
private fun JsonObject?.d(k: String): Double? = (this?.get(k) as? JsonPrimitive)?.doubleOrNull
private fun JsonObject?.b(k: String): Boolean? = (this?.get(k) as? JsonPrimitive)?.booleanOrNull

@Composable
fun ToolScreen(vm: MainViewModel, tool: Tool, player: PlayerConnection, onClose: () -> Unit) {
    BackHandler { onClose() }
    Surface(Modifier.fillMaxSize()) {
        when (tool) {
            Tool.Downloads -> DownloadsScreen(vm, onClose)
            Tool.Import -> ImportScreen(vm, onClose)
            Tool.Duplicates -> DuplicatesScreen(vm, onClose)
            is Tool.Tags -> TagScreen(vm, tool.track, onClose)
            is Tool.SmartEdit -> SmartEditScreen(vm, tool.id, onClose)
            Tool.Insights -> InsightsScreen(vm, onClose)
            Tool.Sound -> SoundScreen(onClose)
            Tool.Podcasts -> PodcastsScreen(vm, player, onClose)
            Tool.Favourites -> {
                LaunchedEffect(Unit) { vm.loadFavourites() }
                TrackList(vm, vm.favourites, player, header = {
                    Column {
                        BackTitle("❤ Favourites", onBack = onClose)
                        if (vm.favourites.isNotEmpty()) PlayAllRow({ vm.play(player, vm.favourites, 0) }, { vm.shuffle(player, vm.favourites) },
                            { vm.download(vm.favourites) }, { vm.addToQueue(player, vm.favourites) })
                        else Text("No favourites yet: long-press a song → ❤ Add to favourites, or tap ♡ in the player.",
                            Modifier.padding(16.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }) { i -> vm.play(player, vm.favourites, i) }
            }
            Tool.Continue -> {
                LaunchedEffect(Unit) { vm.loadContinue() }
                TrackList(vm, vm.continueList, player, header = {
                    Column {
                        BackTitle("⏯ Continue listening", onBack = onClose)
                        Hint("Files longer than 20 minutes remember where you stopped (on the phone and the server).")
                    }
                }) { i -> vm.play(player, vm.continueList, i) }
            }
        }
    }
}

@Composable
private fun Hint(text: String) = Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)

@Composable
private fun ErrorText(text: String?) { if (text != null) Text(text, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }

// ---------------------------------------------------------------- downloads

@Composable
private fun DownloadsScreen(vm: MainViewModel, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    var providers by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var provider by remember { mutableStateOf<String?>(null) }
    var q by remember { mutableStateOf("") }
    var results by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var jobs by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var busy by remember { mutableStateOf(false) }
    var err by remember { mutableStateOf<String?>(null) }
    var dup by remember { mutableStateOf<Pair<JsonObject, String>?>(null) }
    LaunchedEffect(Unit) {
        try {
            providers = vm.raw("GET", "api/downloads/providers").a().mapNotNull { it.o() }
            provider = providers.firstOrNull { it.b("available") == true }?.s("name") ?: providers.firstOrNull()?.s("name")
        } catch (e: ApiException) { err = e.message }
        while (true) {
            try { jobs = vm.raw("GET", "api/downloads").a().mapNotNull { it.o() } } catch (_: ApiException) {}
            delay(2000)
        }
    }
    fun submit(r: JsonObject, force: Boolean) = scope.launch {
        try {
            vm.raw("POST", "api/downloads", JsonObject(r + ("force" to JsonPrimitive(force)))); err = null; dup = null
        } catch (e: ApiException) {
            if (e.code == 409) dup = r to (e.message ?: "Already in your library") else err = e.message
        }
    }
    fun search() = scope.launch {
        val p = provider ?: return@launch
        busy = true; err = null
        try { results = vm.raw("GET", "api/downloads/search", query = mapOf("provider" to p, "q" to q)).a().mapNotNull { it.o() } }
        catch (e: ApiException) { err = e.message } finally { busy = false }
    }
    Column(Modifier.fillMaxSize()) {
        BackTitle("Download music", onBack = onClose)
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp)) {
            item {
                if (providers.size > 1) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    providers.forEach { p ->
                        FilterChip(selected = provider == p.s("name"), onClick = { provider = p.s("name") },
                            label = { Text(p.s("label") ?: p.s("name") ?: "?") }, enabled = p.b("available") != false)
                    }
                }
                OutlinedTextField(q, { q = it }, singleLine = true, placeholder = { Text("Artist and song, e.g. Radiohead Airbag") },
                    modifier = Modifier.fillMaxWidth().padding(vertical = 8.dp))
                Button(onClick = { search() }, enabled = q.isNotBlank() && !busy && provider != null, modifier = Modifier.fillMaxWidth()) { Text("Search") }
                Hint("Downloads go to your server's music folder and appear in the library when done. " +
                    if (provider == "slskd") "Soulseek is peer-to-peer: other users see your Soulseek name and IP." else "Searches are sent to YouTube.")
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 8.dp))
                ErrorText(err)
                dup?.let { (r, msg) ->
                    Text(msg, Modifier.padding(top = 8.dp), style = MaterialTheme.typography.bodySmall)
                    Row { TextButton(onClick = { submit(r, true) }) { Text("Download anyway") }; TextButton(onClick = { dup = null }) { Text("Skip") } }
                }
            }
            items(results) { r ->
                Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(r.s("title") ?: "?", maxLines = 2, overflow = TextOverflow.Ellipsis)
                        Hint(listOfNotNull(r.s("artist"), r.d("duration")?.let { fmtSec(it) }).joinToString(" · "))
                    }
                    TextButton(onClick = { submit(r, false) }) { Text("⬇") }
                }
                HorizontalDivider()
            }
            if (jobs.isNotEmpty()) item {
                Row(Modifier.fillMaxWidth().padding(top = 20.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("Downloads", style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
                    TextButton(onClick = { scope.launch { runCatching { vm.raw("POST", "api/downloads/clear") } } }) { Text("Clear finished") }
                }
            }
            items(jobs, key = { it.i("id") ?: 0 }) { j ->
                val st = j.s("status") ?: ""
                Column(Modifier.fillMaxWidth().padding(vertical = 6.dp)) {
                    Text(j["result"].o().s("title") ?: "?", maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Hint(when (st) { "done" -> "✓ In your library"; "failed" -> "✗ " + (j.s("error") ?: "failed"); "running" -> "Downloading…"
                                     "queued" -> "Waiting…"; else -> st })
                }
            }
        }
    }
}

// ---------------------------------------------------------------- tag editing

private val TAG_LABELS = linkedMapOf("title" to "Title", "artist" to "Artist", "album" to "Album", "albumartist" to "Album artist",
    "genre" to "Genre", "date" to "Date", "tracknumber" to "Track #", "discnumber" to "Disc #")

@Composable
private fun TagScreen(vm: MainViewModel, track: Track, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    var current by remember { mutableStateOf<JsonObject?>(null) }
    val edits = remember { mutableStateMapOf<String, String>() }
    var cands by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var picked by remember { mutableStateOf<Int?>(null) }
    val ticked = remember { mutableStateMapOf<String, Boolean>() }
    var busy by remember { mutableStateOf(false) }
    var err by remember { mutableStateOf<String?>(null) }
    var note by remember { mutableStateOf<String?>(null) }
    suspend fun load() {
        current = vm.raw("GET", "api/tagging/tracks/${track.id}").o()
        edits.clear(); current?.get("tags").o()?.forEach { (k, v) -> (v as? JsonPrimitive)?.contentOrNull?.let { edits[k] = it } }
    }
    LaunchedEffect(track.id) { try { load() } catch (e: ApiException) { err = e.message } }
    val writable = current?.get("writable").a().mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.toSet()
    val tags = current?.get("tags").o()
    fun apply(values: Map<String, String?>, source: String) = scope.launch {
        busy = true; err = null
        try {
            val r = vm.raw("POST", "api/tagging/tracks/${track.id}/apply", buildJsonObject {
                put("source", source)
                put("values", JsonObject(values.mapValues { (_, v) -> if (v.isNullOrBlank()) JsonNull else JsonPrimitive(v) }))
            }).o()
            val n = r?.get("changed").o()?.size ?: 0
            note = if (n == 0) "Nothing changed." else "Saved $n field(s). Undo anytime in the web interface → Tools → Tag history."
            cands = emptyList(); picked = null; load(); vm.refreshAll()
        } catch (e: ApiException) { err = e.message } finally { busy = false }
    }
    Column(Modifier.fillMaxSize()) {
        BackTitle("Edit tags", onBack = onClose)
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            item {
                Text(track.title ?: "?", style = MaterialTheme.typography.titleMedium)
                Hint("Changes are written into the file on your server. The old values are saved first, so every change can be undone.")
                ErrorText(err); note?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary) }
            }
            if (current != null) item {
                Text("Look up on MusicBrainz", style = MaterialTheme.typography.titleSmall)
                OutlinedButton(enabled = !busy, modifier = Modifier.fillMaxWidth(), onClick = {
                    scope.launch {
                        busy = true; err = null
                        try {
                            cands = vm.raw("POST", "api/tagging/tracks/${track.id}/lookup", buildJsonObject {}).o()?.get("candidates").a().mapNotNull { it.o() }
                            if (cands.isEmpty()) err = "No matches on MusicBrainz."
                            picked = null
                        } catch (e: ApiException) { err = e.message } finally { busy = false }
                    }
                }) { Text("Search MusicBrainz (incl. genre)") }
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
            }
            itemsIndexed(cands) { i, c ->
                val changes = c["changes"].o() ?: JsonObject(emptyMap())
                Column(Modifier.fillMaxWidth().clickable {
                    picked = i; ticked.clear()
                    changes.forEach { (k, v) -> ticked[k] = (v.a().firstOrNull() as? JsonPrimitive)?.contentOrNull == null }  // fill empty fields; replacing needs a tick
                }.padding(vertical = 6.dp)) {
                    Text(c.s("label") ?: "no release", fontWeight = if (picked == i) FontWeight.Bold else FontWeight.Normal)
                    Hint("match ${c.i("score") ?: "?"}% · ${changes.size} change(s)")
                    if (picked == i) {
                        if (changes.isEmpty()) Hint("Your tags already match.")
                        changes.forEach { (k, v) ->
                            val (old, new) = v.a().map { (it as? JsonPrimitive)?.contentOrNull }.let { it.getOrNull(0) to it.getOrNull(1) }
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Checkbox(ticked[k] == true, { ticked[k] = it })
                                Column {
                                    Text("${TAG_LABELS[k] ?: k}: ${new ?: "—"}", style = MaterialTheme.typography.bodyMedium)
                                    if (old != null) Hint("now: $old")
                                }
                            }
                        }
                        val sel = changes.keys.filter { ticked[it] == true }
                        if (sel.isNotEmpty()) Button(enabled = !busy, onClick = {
                            apply(sel.associateWith { c["tags"].o().s(it) }, "musicbrainz")
                        }) { Text("Apply ${sel.size} change(s)") }
                    }
                }
                HorizontalDivider()
            }
            if (current != null) item {
                Spacer(Modifier.height(12.dp))
                Text("Edit by hand", style = MaterialTheme.typography.titleSmall)
            }
            if (current != null) items(TAG_LABELS.keys.filter { it in writable }.toList()) { k ->
                OutlinedTextField(edits[k] ?: "", { edits[k] = it }, label = { Text(TAG_LABELS[k] ?: k) }, singleLine = true, modifier = Modifier.fillMaxWidth())
            }
            if (current != null) item {
                val changed = TAG_LABELS.keys.filter { it in writable && (edits[it] ?: "") != (tags.s(it) ?: "") }
                Button(enabled = changed.isNotEmpty() && !busy, modifier = Modifier.fillMaxWidth().padding(vertical = 12.dp),
                    onClick = { apply(changed.associateWith { edits[it] }, "manual") }) { Text(if (changed.isEmpty()) "No changes" else "Save ${changed.size} change(s)") }
            }
        }
    }
}

// ---------------------------------------------------------------- duplicates

@Composable
private fun DuplicatesScreen(vm: MainViewModel, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    var groups by remember { mutableStateOf<List<JsonObject>?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    var note by remember { mutableStateOf<String?>(null) }
    suspend fun load() { groups = vm.raw("GET", "api/duplicates").a().mapNotNull { it.o() } }
    LaunchedEffect(Unit) { try { load() } catch (e: ApiException) { err = e.message } }
    fun act(path: String, ids: List<Int>, done: String) = scope.launch {
        try {
            vm.raw("POST", path, buildJsonObject { put("ids", buildJsonArray { ids.forEach { add(JsonPrimitive(it)) } }) })
            note = done; load(); vm.refreshAll()
        } catch (e: ApiException) { err = e.message }
    }
    Column(Modifier.fillMaxSize()) {
        BackTitle("Duplicates", onBack = onClose)
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp)) {
            item {
                Hint("Same song more than once (by MusicBrainz id, or artist + title + length). The best copy is marked ★. " +
                    "“Trash the others” moves them into a trash folder on the server — restorable from the web interface until you empty it.")
                ErrorText(err); note?.let { Text(it, color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.bodySmall) }
                if (groups == null && err == null) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 8.dp))
                if (groups?.isEmpty() == true) Text("No duplicates found. 🎉", Modifier.padding(vertical = 24.dp))
            }
            items(groups ?: emptyList()) { g ->
                val keep = g.i("keep")
                val tracks = g["tracks"].a().mapNotNull { it.o() }
                Column(Modifier.fillMaxWidth().padding(vertical = 10.dp)) {
                    tracks.forEach { t ->
                        Text((if (t.i("id") == keep) "★ " else "   ") + "${t.s("artist") ?: "?"} – ${t.s("title") ?: "?"}",
                            maxLines = 1, overflow = TextOverflow.Ellipsis, fontWeight = if (t.i("id") == keep) FontWeight.Bold else FontWeight.Normal)
                        Hint(listOfNotNull(t.s("format")?.uppercase(), t.i("bitrate")?.let { "${it / 1000} kbps" }, t.s("path")?.substringAfterLast('/')).joinToString(" · "))
                    }
                    Row {
                        TextButton(onClick = { act("api/trash", tracks.mapNotNull { it.i("id") }.filter { it != keep }, "Moved to trash.") }) { Text("Trash the others") }
                        TextButton(onClick = { act("api/duplicates/ignore", tracks.mapNotNull { it.i("id") }, "Won't show these again.") }) { Text("Not duplicates") }
                    }
                }
                HorizontalDivider()
            }
        }
    }
}

// ---------------------------------------------------------------- playlist import

@Composable
private fun ImportScreen(vm: MainViewModel, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    var preview by remember { mutableStateOf<JsonObject?>(null) }
    var name by remember { mutableStateOf("") }
    var link by remember { mutableStateOf("") }
    var download by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var err by remember { mutableStateOf<String?>(null) }
    val downloads = vm.serverFeatures["downloads"] == true
    fun read(body: JsonObject) = scope.launch {
        busy = true; err = null
        try { preview = vm.raw("POST", "api/playlists/import/preview", body).o(); name = preview.s("name") ?: "Imported" }
        catch (e: ApiException) { err = e.message } finally { busy = false }
    }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri: Uri? ->
        if (uri == null) return@rememberLauncherForActivityResult
        scope.launch {
            val (fname, text) = withContext(Dispatchers.IO) {
                val n = context.contentResolver.query(uri, arrayOf(android.provider.OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
                    if (c.moveToFirst()) c.getString(0) else null } ?: "playlist.txt"
                val bytes = context.contentResolver.openInputStream(uri)?.use { it.readNBytes(5 * 1024 * 1024 + 1) } ?: ByteArray(0)
                n to bytes
            }
            if (text.size > 5 * 1024 * 1024) { err = "File too large (max 5 MB)"; return@launch }
            read(buildJsonObject { put("filename", fname); put("content", text.toString(Charsets.UTF_8)) })
        }
    }
    Column(Modifier.fillMaxSize()) {
        BackTitle("Import playlist", onBack = onClose)
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            item {
                Hint("CSV (Spotify via exportify.net, TuneMyMusic, Soundiiz, Apple Music or Deezer exports), M3U/M3U8, XSPF, or a text file with “Artist - Title” per line.")
                Button(onClick = { pick.launch(arrayOf("*/*")) }, enabled = !busy, modifier = Modifier.fillMaxWidth()) { Text("Choose a file") }
                if (downloads) {
                    OutlinedTextField(link, { link = it }, singleLine = true, placeholder = { Text("or a YouTube / YouTube Music playlist link") },
                        modifier = Modifier.fillMaxWidth())
                    OutlinedButton(onClick = { read(buildJsonObject { put("url", link.trim()) }) }, enabled = link.isNotBlank() && !busy,
                        modifier = Modifier.fillMaxWidth()) { Text("Read link") }
                }
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                ErrorText(err)
            }
            preview?.let { pv ->
                val items = pv["items"].a().mapNotNull { it.o() }
                val missing = pv.i("missing") ?: 0
                item {
                    Text("${pv.i("found") ?: 0} of ${items.size} songs found in your library", fontWeight = FontWeight.Bold)
                    OutlinedTextField(name, { name = it }, label = { Text("Playlist name") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    if (missing > 0 && downloads) Row(verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(download, { download = it }); Text("Download the $missing missing songs; they're added when done")
                    }
                    Button(enabled = !busy && name.isNotBlank(), modifier = Modifier.fillMaxWidth(), onClick = {
                        scope.launch {
                            busy = true
                            try {
                                vm.raw("POST", "api/playlists/import", buildJsonObject {
                                    put("name", name.trim()); put("download_missing", download); put("items", JsonArray(items))
                                })
                                vm.reloadLists(); onClose()
                            } catch (e: ApiException) { err = e.message } finally { busy = false }
                        }
                    }) { Text("Create playlist") }
                }
                items(items) { it2 ->
                    val ok = it2.i("track_id") != null
                    Text((if (ok) "✓ " else "✗ ") + listOfNotNull(it2.s("artist"), it2.s("title")).joinToString(" – "),
                        color = if (ok) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant,
                        style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
    }
}

// ---------------------------------------------------------------- smart playlist editor

private val SMART_FIELDS = linkedMapOf("artist" to "Artist", "album" to "Album", "title" to "Title", "genre" to "Genre", "format" to "Format",
    "year" to "Year", "duration" to "Length (s)", "plays" to "Plays", "added_days" to "Added (days)", "played_days" to "Last played (days)")
private fun kindOf(f: String) = when (f) { "year", "duration", "plays" -> "number"; "added_days", "played_days" -> "age"; else -> "text" }
private val SMART_OPS = mapOf(
    "text" to linkedMapOf("is" to "is", "is_not" to "is not", "contains" to "contains", "not_contains" to "doesn't contain"),
    "number" to linkedMapOf("eq" to "=", "gte" to "≥", "lte" to "≤", "between" to "between"),
    "age" to linkedMapOf("within" to "within the last", "older" to "more than … ago", "never" to "never"))
private val SMART_SORTS = linkedMapOf("artist" to "Artist", "title" to "Title", "year" to "Year (newest)", "random" to "Random",
    "most_played" to "Most played", "least_played" to "Least played", "recently_added" to "Recently added", "recently_played" to "Recently played")

private class RuleState(field: String = "genre", op: String = "is", value: String = "", value2: String = "") {
    var field by mutableStateOf(field); var op by mutableStateOf(op); var value by mutableStateOf(value); var value2 by mutableStateOf(value2)
}

@Composable
private fun <T> Picker(label: String, options: Map<T, String>, onPick: (T) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Column {
        OutlinedButton(onClick = { open = true }) { Text(label, maxLines = 1) }
        DropdownMenu(open, { open = false }) {
            options.forEach { (k, v) -> DropdownMenuItem({ Text(v) }, { open = false; onPick(k) }) }
        }
    }
}

@Composable
private fun SmartEditScreen(vm: MainViewModel, id: Int?, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    var name by remember { mutableStateOf("") }
    var match by remember { mutableStateOf("all") }
    var sort by remember { mutableStateOf("artist") }
    var limit by remember { mutableStateOf("") }
    val rules = remember { mutableStateListOf(RuleState()) }
    var count by remember { mutableStateOf<Int?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    var loaded by remember { mutableStateOf(id == null) }
    LaunchedEffect(id) {
        if (id == null) return@LaunchedEffect
        try {
            val sp = vm.raw("GET", "api/smart/$id").o()
            name = sp.s("name") ?: ""
            val r = sp?.get("rules").o()
            match = r.s("match") ?: "all"; sort = r.s("sort") ?: "artist"; limit = r.i("limit")?.toString() ?: ""
            rules.clear(); r?.get("rules").a().mapNotNull { it.o() }.forEach {
                rules.add(RuleState(it.s("field") ?: "genre", it.s("op") ?: "is", it.s("value") ?: "", it.s("value2") ?: ""))
            }
        } catch (e: ApiException) { err = e.message }
        loaded = true
    }
    fun rulesJson() = buildJsonObject {
        put("match", match); put("sort", sort); limit.toIntOrNull()?.let { put("limit", it) } ?: put("limit", JsonNull)
        put("rules", JsonArray(rules.map { r ->
            buildJsonObject {
                put("field", r.field); put("op", r.op)
                val k = kindOf(r.field)
                if (r.op != "never") { if (k == "text") put("value", r.value) else r.value.toDoubleOrNull()?.let { put("value", it) } }
                if (r.op == "between") r.value2.toDoubleOrNull()?.let { put("value2", it) }
            }
        }))
    }
    val sig = rules.joinToString { "${it.field}${it.op}${it.value}${it.value2}" } + match + sort + limit
    LaunchedEffect(sig, loaded) {
        if (!loaded) return@LaunchedEffect
        delay(400)
        count = try { vm.raw("POST", "api/smart/preview", rulesJson()).o().i("count") } catch (e: ApiException) { null }
    }
    Column(Modifier.fillMaxSize()) {
        BackTitle(if (id == null) "New smart playlist" else "Edit smart playlist", onBack = onClose)
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            item {
                OutlinedTextField(name, { name = it }, label = { Text("Name") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Songs matching "); Picker(if (match == "all") "all rules" else "any rule", linkedMapOf("all" to "all rules", "any" to "any rule")) { match = it }
                }
            }
            itemsIndexed(rules) { i, r ->
                val k = kindOf(r.field)
                Surface(tonalElevation = 1.dp, shape = MaterialTheme.shapes.small, modifier = Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(8.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            Picker(SMART_FIELDS[r.field] ?: r.field, SMART_FIELDS) { f ->
                                if (kindOf(f) != kindOf(r.field)) { r.op = SMART_OPS.getValue(kindOf(f)).keys.first(); r.value = "" }
                                r.field = f
                            }
                            Picker(SMART_OPS.getValue(k)[r.op] ?: r.op, SMART_OPS.getValue(k)) { r.op = it }
                            Spacer(Modifier.weight(1f))
                            if (rules.size > 1) TextButton(onClick = { rules.removeAt(i) }) { Text("✕") }
                        }
                        if (r.op != "never") Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            OutlinedTextField(r.value, { r.value = it }, singleLine = true, modifier = Modifier.weight(1f),
                                placeholder = { Text(if (k == "age") "days" else if (k == "number") "number" else "text") })
                            if (r.op == "between") OutlinedTextField(r.value2, { r.value2 = it }, singleLine = true, modifier = Modifier.weight(1f), placeholder = { Text("and") })
                        }
                    }
                }
            }
            item {
                if (rules.size < 20) TextButton(onClick = { rules.add(RuleState()) }) { Text("+ Add rule") }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("Sort by"); Picker(SMART_SORTS[sort] ?: sort, SMART_SORTS) { sort = it }
                }
                OutlinedTextField(limit, { limit = it.filter(Char::isDigit).take(4) }, label = { Text("At most … songs (optional)") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                Text(count?.let { "$it songs match right now" } ?: "…", style = MaterialTheme.typography.bodyMedium)
                ErrorText(err)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(vertical = 12.dp)) {
                    Button(enabled = name.isNotBlank(), onClick = {
                        scope.launch {
                            try {
                                val body = buildJsonObject { put("name", name.trim()); put("rules", rulesJson()) }
                                if (id == null) vm.raw("POST", "api/smart", body) else vm.raw("PUT", "api/smart/$id", body)
                                vm.reloadLists(); if (id != null) vm.openSmart(id); onClose()
                            } catch (e: ApiException) { err = e.message }
                        }
                    }) { Text("Save") }
                    if (id != null) OutlinedButton(onClick = {
                        scope.launch {
                            try { vm.raw("DELETE", "api/smart/$id"); vm.reloadLists(); onClose() } catch (e: ApiException) { err = e.message }
                        }
                    }) { Text("Delete") }
                }
            }
        }
    }
}

// ---------------------------------------------------------------- insights

private fun hours(sec: Double?) = (sec ?: 0.0).let { if (it >= 3600) "%.1f h".format(it / 3600) else "${(it / 60).toInt()} min" }

@Composable
private fun StatBox(value: String, label: String, modifier: Modifier = Modifier) {
    Surface(tonalElevation = 2.dp, shape = MaterialTheme.shapes.medium, modifier = modifier) {
        Column(Modifier.padding(12.dp)) {
            Text(value, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold, maxLines = 1)
            Hint(label)
        }
    }
}

@Composable
private fun BarRow(label: String, value: Int, max: Int, onClick: (() -> Unit)? = null) {
    Column(Modifier.fillMaxWidth().then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier).padding(vertical = 4.dp)) {
        Row { Text(label, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium); Hint("$value") }
        androidx.compose.material3.LinearProgressIndicator(progress = { if (max > 0) value.toFloat() / max else 0f },
            modifier = Modifier.fillMaxWidth().padding(top = 2.dp), drawStopIndicator = {})
    }
}

@Composable
private fun Columns(values: List<Int>, labels: List<String>) {
    val max = (values.maxOrNull() ?: 0).coerceAtLeast(1)
    Row(Modifier.fillMaxWidth().height(90.dp), verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(2.dp)) {
        values.forEachIndexed { i, v ->
            Column(Modifier.weight(1f).fillMaxSize(), verticalArrangement = Arrangement.Bottom, horizontalAlignment = Alignment.CenterHorizontally) {
                Surface(color = MaterialTheme.colorScheme.primary, shape = MaterialTheme.shapes.extraSmall,
                    modifier = Modifier.fillMaxWidth().height((70f * v / max).dp.coerceAtLeast(1.dp))) {}
                Text(labels.getOrElse(i) { "" }, style = MaterialTheme.typography.labelSmall, maxLines = 1)
            }
        }
    }
}

@Composable
private fun InsightsScreen(vm: MainViewModel, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    var tab by remember { mutableStateOf("listening") }
    var period by remember { mutableStateOf("month") }
    var data by remember { mutableStateOf<JsonObject?>(null) }
    var lib by remember { mutableStateOf<JsonObject?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(tab, period) {
        err = null
        try {
            if (tab == "listening") data = vm.raw("GET", "api/stats", query = mapOf("period" to period)).o()
            else lib = vm.raw("GET", "api/stats/library").o()
        } catch (e: ApiException) { err = e.message }
    }
    Column(Modifier.fillMaxSize()) {
        BackTitle("Insights", onBack = onClose)
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            item {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilterChip(tab == "listening", { tab = "listening" }, label = { Text("Your listening") })
                    FilterChip(tab == "library", { tab = "library" }, label = { Text("Your library") })
                }
                ErrorText(err)
                Hint("Calculated on your server from what you play. Nothing is sent anywhere.")
            }
            if (tab == "listening") {
                item {
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        listOf("week" to "7 days", "month" to "30 days", "year" to "Year", "all" to "All").forEach { (k, l) ->
                            FilterChip(period == k, { period = k }, label = { Text(l) })
                        }
                    }
                }
                val r = data
                if (r == null) item { LinearProgressIndicator(Modifier.fillMaxWidth()) } else {
                    item {
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            StatBox("${r.i("plays") ?: 0}", "plays", Modifier.weight(1f))
                            StatBox(hours(r.d("seconds")), "listened", Modifier.weight(1f))
                            StatBox("${r.i("streak") ?: 0} 🔥", "day streak · best ${r.i("longest_streak") ?: 0}", Modifier.weight(1f))
                        }
                        Spacer(Modifier.height(8.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            StatBox("${r.i("songs") ?: 0}", "songs", Modifier.weight(1f))
                            StatBox("${r.i("artists") ?: 0}", "artists", Modifier.weight(1f))
                            StatBox("${r.i("days_listened") ?: 0}", "days with music", Modifier.weight(1f))
                        }
                    }
                    listOf(Triple("Top artists", "top_artists", { o: JsonObject -> o.s("name") ?: "?" }),
                           Triple("Top songs", "top_tracks", { o: JsonObject -> "${o.s("title") ?: "?"} — ${o.s("artist") ?: ""}" }),
                           Triple("Top albums", "top_albums", { o: JsonObject -> "${o.s("album") ?: "?"} — ${o.s("artist") ?: ""}" }),
                           Triple("Top genres", "top_genres", { o: JsonObject -> o.s("name") ?: "?" })).forEach { (title, key, label) ->
                        val rows = r[key].a().mapNotNull { it.o() }
                        if (rows.isNotEmpty()) item {
                            Text(title, style = MaterialTheme.typography.titleSmall)
                            val max = rows.maxOf { it.i("plays") ?: 0 }
                            rows.forEach { BarRow(label(it), it.i("plays") ?: 0, max) }
                        }
                    }
                    item {
                        Text("When you listen", style = MaterialTheme.typography.titleSmall)
                        Columns(r["by_hour"].a().map { (it as? JsonPrimitive)?.intOrNull ?: 0 }, (0..23).map { if (it % 6 == 0) "$it" else "" })
                        Spacer(Modifier.height(8.dp))
                        Columns(r["by_weekday"].a().map { (it as? JsonPrimitive)?.intOrNull ?: 0 }, listOf("M", "T", "W", "T", "F", "S", "S"))
                    }
                    val red = r["rediscover"].a().mapNotNull { it.o() }
                    if (red.isNotEmpty()) item {
                        Text("Rediscover", style = MaterialTheme.typography.titleSmall)
                        Hint("Played a lot before, but not in the last 3 months.")
                        red.forEach { Text("${it.s("title") ?: "?"} — ${it.s("artist") ?: ""} (${it.i("plays") ?: 0}×)", style = MaterialTheme.typography.bodyMedium) }
                    }
                }
            } else {
                val r = lib
                if (r == null) item { LinearProgressIndicator(Modifier.fillMaxWidth()) } else {
                    item {
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            StatBox("${r.i("tracks") ?: 0}", "songs", Modifier.weight(1f))
                            StatBox("${r.i("albums") ?: 0}", "albums", Modifier.weight(1f))
                            StatBox(hours(r.d("seconds")), "of music", Modifier.weight(1f))
                        }
                        Spacer(Modifier.height(8.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            StatBox("${r.i("artists") ?: 0}", "artists", Modifier.weight(1f))
                            StatBox("%.1f GB".format((r.d("bytes") ?: 0.0) / 1e9), "on disk", Modifier.weight(1f))
                            StatBox("${r.i("never_played") ?: 0}", "never played", Modifier.weight(1f))
                        }
                    }
                    listOf("Quality" to "quality", "Formats" to "formats", "Genres" to "top_genres").forEach { (title, key) ->
                        val rows = r[key].a().mapNotNull { it.o() }
                        if (rows.isNotEmpty()) item {
                            Text(title, style = MaterialTheme.typography.titleSmall)
                            val max = rows.maxOf { it.i("tracks") ?: 0 }
                            rows.forEach { BarRow((it.s("name") ?: "?").let { n -> if (key == "formats") n.uppercase() else n }, it.i("tracks") ?: 0, max) }
                        }
                    }
                    item {
                        Text("Library health", style = MaterialTheme.typography.titleSmall)
                        val m = r["missing"].o()
                        listOf("artist", "album", "genre", "year").forEach { Text("Missing $it: ${m.i(it) ?: 0}", style = MaterialTheme.typography.bodyMedium) }
                        Text("Albums without a cover: ${r["no_cover"].a().size}", style = MaterialTheme.typography.bodyMedium)
                        Text("Low-bitrate songs: ${r["low_bitrate"].a().size}", style = MaterialTheme.typography.bodyMedium)
                        val sp = r["spellings"].a()
                        if (sp.isNotEmpty()) {
                            val canFix = vm.serverFeatures["tagging"] == true
                            Hint(if (canFix) "Same artist, different spelling — tap the one to keep:" else "Same artist, different spelling (turn on Tagging on the server to fix them here):")
                            sp.forEach { g ->
                                val names = g.a().mapNotNull { (it as? JsonPrimitive)?.contentOrNull }
                                if (canFix) Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                    names.forEach { n ->
                                        OutlinedButton(onClick = {
                                            scope.launch {
                                                err = try {
                                                    val res = vm.raw("POST", "api/library/fix/spelling", buildJsonObject {
                                                        put("names", JsonArray(names.map { JsonPrimitive(it) })); put("use", n) }).o()
                                                    lib = vm.raw("GET", "api/stats/library").o()
                                                    vm.message = "${res.i("changed") ?: 0} songs now say “$n”"; null
                                                } catch (e: Exception) { e.message }
                                            }
                                        }) { Text(n, maxLines = 1) }
                                    }
                                } else Text(names.joinToString("  ·  "), style = MaterialTheme.typography.bodySmall)
                            }
                        }
                        Spacer(Modifier.height(24.dp))
                    }
                }
            }
        }
    }
}

// ---------------------------------------------------------------- podcasts

@Composable
private fun PodcastsScreen(vm: MainViewModel, player: PlayerConnection, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    var pods by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var eps by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var open by remember { mutableStateOf<Int?>(null) }
    var url by remember { mutableStateOf("") }
    var err by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    suspend fun load() {
        err = try {
            pods = vm.raw("GET", "api/podcasts").a().mapNotNull { it.o() }
            eps = vm.raw("GET", "api/podcasts/episodes", query = buildMap { put("limit", "150"); open?.let { put("podcast_id", it.toString()) } })
                .a().mapNotNull { it.o() }
            null
        } catch (e: Exception) { e.message }
    }
    LaunchedEffect(open) { load() }
    // downloads run on the server: refresh while one is going
    LaunchedEffect(eps) { if (eps.any { it.s("status") == "downloading" }) { kotlinx.coroutines.delay(3000); load() } }
    val pod = pods.firstOrNull { it.i("id") == open }
    if (open != null) BackHandler { open = null }
    Column(Modifier.fillMaxSize()) {
        BackTitle(pod?.s("title") ?: "🎙 Podcasts", onBack = { if (open != null) open = null else onClose() })
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (open == null) item {
                OutlinedTextField(url, { url = it }, Modifier.fillMaxWidth(), singleLine = true, label = { Text("Feed (RSS) link") },
                    placeholder = { Text("https://…/feed.xml") })
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Button(enabled = url.isNotBlank() && !busy, onClick = {
                        busy = true
                        scope.launch {
                            err = try { vm.raw("POST", "api/podcasts", buildJsonObject { put("url", url.trim()) }); url = ""; null }
                                  catch (e: Exception) { e.message }
                            load(); busy = false
                        }
                    }) { Text(if (busy) "Fetching…" else "Subscribe") }
                    Hint("Checked every 6 hours by your server.")
                }
                ErrorText(err)
                if (pods.isNotEmpty()) Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    pods.forEach { p ->
                        androidx.compose.material3.AssistChip(onClick = { open = p.i("id") },
                            label = { Text("${p.s("title") ?: "?"} (${p.i("unplayed") ?: 0})", maxLines = 1) })
                    }
                }
                if (pods.isEmpty()) Hint("No podcasts yet. Paste the feed link of a podcast (on its website, usually “RSS”). OPML import from other apps is in the web interface.")
            } else item {
                pod?.let { p ->
                    p.s("error")?.let { ErrorText("⚠ $it") }
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        androidx.compose.material3.Checkbox(p.i("auto_download") == 1, { on ->
                            scope.launch { runCatching { vm.raw("PUT", "api/podcasts/${p.i("id")}/auto", buildJsonObject { put("auto_download", on) }) }; load() }
                        })
                        Text("Download new episodes automatically", style = MaterialTheme.typography.bodyMedium)
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedButton(onClick = { scope.launch { err = runCatching { vm.raw("POST", "api/podcasts/${p.i("id")}/refresh"); null }.getOrElse { it.message }; load() } }) { Text("↻ Check now") }
                        TextButton(onClick = { scope.launch { runCatching { vm.raw("DELETE", "api/podcasts/${p.i("id")}") }; open = null; load() } }) { Text("Unsubscribe") }
                    }
                    ErrorText(err)
                }
            }
            items(eps.size) { k ->
                val e = eps[k]
                val id = e.i("id") ?: return@items
                val played = e.i("played") == 1
                val pos = e.d("position") ?: 0.0
                Column(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                    Text(e.s("title") ?: "Episode", fontWeight = if (played) FontWeight.Normal else FontWeight.SemiBold,
                        color = if (played) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface, maxLines = 2)
                    Hint(listOfNotNull(if (open == null) e.s("podcast") else null,
                        e.d("published")?.let { java.text.DateFormat.getDateInstance().format(java.util.Date((it * 1000).toLong())) },
                        e.d("duration")?.let { fmtSec(it) }, if (pos > 0 && !played) "⏯ ${fmtSec(pos)}" else null,
                        if (played) "✓ played" else null).joinToString(" · "))
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                        when {
                            e.i("downloaded") == 1 -> Button(onClick = { vm.playEpisode(player, id, e.s("title"), e.s("podcast"), e.d("duration"), pos) }) { Text("▶ Play") }
                            e.s("status") == "downloading" -> Hint("Downloading on the server…")
                            else -> OutlinedButton(onClick = { scope.launch { runCatching { vm.raw("POST", "api/podcasts/episodes/$id/download") }; load() } }) { Text("⬇ Get episode") }
                        }
                        TextButton(onClick = { scope.launch {
                            runCatching { vm.raw("PUT", "api/podcasts/episodes/$id/position", buildJsonObject { put("position", 0); put("played", !played) }) }; load() } }) {
                            Text(if (played) "Mark unplayed" else "Mark played")
                        }
                    }
                    e.s("status")?.takeIf { it.startsWith("failed") }?.let { ErrorText(it) }
                    HorizontalDivider()
                }
            }
        }
    }
}

// ---------------------------------------------------------------- equalizer & sound

@Composable
private fun SoundScreen(onClose: () -> Unit) {
    val context = LocalContext.current
    val S = app.notracktunes.playback.Sound
    val current = remember { S.currentOutput(context) }
    var output by remember { mutableStateOf(current) }
    var p by remember(output) { mutableStateOf(S.get(context, output)) }
    fun save(n: app.notracktunes.playback.SoundProfile) { p = n; S.put(context, output, n) }
    Column(Modifier.fillMaxSize()) {
        BackTitle("Equalizer & sound", onBack = onClose)
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            item {
                Hint("Each output has its own settings, so headphones and speaker can sound different. Changes apply right away (mono from the next song).")
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    S.OUTPUTS.forEach { (k, l) ->
                        FilterChip(output == k, { output = k }, label = { Text(if (k == current) "$l •" else l, maxLines = 1) })
                    }
                }
                Hint("• = playing there now")
            }
            item {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Equalizer", style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
                    androidx.compose.material3.Switch(p.eq, { save(p.copy(eq = it)) })
                }
            }
            if (p.eq) {
                item {
                    androidx.compose.foundation.lazy.LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        items(app.notracktunes.playback.PRESETS.keys.toList()) { name ->
                            FilterChip(p.preset == name, { save(p.copy(preset = name, gains = app.notracktunes.playback.PRESETS.getValue(name))) }, label = { Text(name) })
                        }
                    }
                }
                itemsIndexed(app.notracktunes.playback.BANDS) { i, hz ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(if (hz >= 1000) "${hz / 1000}k" else "$hz", Modifier.width(44.dp), style = MaterialTheme.typography.labelMedium)
                        androidx.compose.material3.Slider(p.gains.getOrElse(i) { 0f }, { v ->
                            save(p.copy(preset = "Custom", gains = p.gains.toMutableList().also { it[i] = Math.round(v * 2) / 2f }))
                        }, valueRange = -12f..12f, modifier = Modifier.weight(1f))
                        Text("%+.1f".format(p.gains.getOrElse(i) { 0f }), Modifier.width(48.dp), style = MaterialTheme.typography.labelMedium)
                    }
                }
            }
            item {
                HorizontalDivider()
                Text("Bass boost", style = MaterialTheme.typography.titleSmall)
                androidx.compose.material3.Slider(p.bass.toFloat(), { save(p.copy(bass = it.toInt())) }, valueRange = 0f..1000f)
                Text("Volume boost", style = MaterialTheme.typography.titleSmall)
                androidx.compose.material3.Slider(p.boost.toFloat(), { save(p.copy(boost = it.toInt())) }, valueRange = 0f..1000f)
                Hint("Makes quiet recordings louder (up to +10 dB). Careful with headphones.")
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Playback speed ${"%.2f".format(p.speed)}×", style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
                    if (p.speed != 1f) TextButton(onClick = { save(p.copy(speed = 1f)) }) { Text("Reset") }
                }
                androidx.compose.material3.Slider(p.speed, { save(p.copy(speed = Math.round(it * 20) / 20f)) }, valueRange = 0.5f..2f)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) { Text("Mono", style = MaterialTheme.typography.titleSmall); Hint("Both ears hear everything (e.g. one earbud).") }
                    androidx.compose.material3.Switch(p.mono, { save(p.copy(mono = it)) })
                }
                Spacer(Modifier.height(24.dp))
            }
        }
    }
}
